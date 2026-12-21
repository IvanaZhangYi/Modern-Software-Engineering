"""智能助手：ReAct 式多轮工具调用（模型判断 → 调用工具 → 执行 → 观察结果 → 再判断）。

和"一次生成 JSON 动作列表"的区别：每一轮模型都能看到上一轮工具的真实执行结果，尤其是仲裁器的裁决
（已执行 / 被谁占用而拒绝 / 需要乘客确认），再决定继续调用工具、改用推荐卡片，还是给出最终回复。

工具白名单（OpenAI tools 格式，见 TOOLS）：
- get_cabin_state：读取设备状态、传感器、驾驶员 / 乘客状态、当前占用
- request_action(device, action, value)：发操作请求给仲裁器，等待裁决（最多 2 秒）作为观察结果
- recommend(actions, reason)：发推荐卡片，乘客确认后才执行
护栏：涉及乘客偏好的设置项（温度、音乐，protocol.PREFERENCE_SETTINGS）只有在乘客话里明确提到时才能直接
request_action，否则返回 needs_confirmation，让模型改用 recommend。所有参数按 protocol.DEVICES 校验。

模型：
- OpenAICompatLLM：cloud_llm.config() 的 OpenAI 兼容接口（DeepSeek / 通义千问等），tool calling
- LocalRuleLLM：没有 key 或云端出错时的本地规则，模拟同样的多轮工具调用链路，便于演示

每一步都通过 on_trace 回调发布（assistant 智能体转发到 cabin/agent/trace），只包含工具名、参数、观察结果
和最终回复，不包含模型的隐藏推理。
"""

import json
import re
import time
import uuid

from . import cloud_llm
from . import protocol as P
from .arbiter import validate_value

MAX_ROUNDS = 4

TOOLS = [
    {"type": "function", "function": {
        "name": "get_cabin_state",
        "description": "读取座舱当前状态：设备设定值、传感器（温度分主驾/副驾、CO2、光照）、驾驶员状态、乘客情绪、设置项占用情况",
        "parameters": {"type": "object", "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "request_action",
        "description": "请求执行一个设备操作。请求会交给仲裁器按优先级裁决，返回 executed / merged / unchanged / rejected / failed / timeout 及原因。"
                       "温度、音乐等涉及乘客偏好的设置，只有乘客明确要求时才能直接执行，否则请用 recommend。",
        "parameters": {"type": "object", "properties": {
            "device": {"type": "string", "enum": sorted(P.DEVICES)},
            "action": {"type": "string", "description": "动作名，如 set_temp、set_temp_passenger、fan、air_mode、brightness、playlist、volume"},
            "value": {"description": "目标值：数值、枚举字符串或布尔值"},
        }, "required": ["device", "action", "value"]},
    }},
    {"type": "function", "function": {
        "name": "recommend",
        "description": "向乘客发推荐卡片，乘客确认后才执行。用于乘客没有明确要求、但可能需要的偏好类调整。",
        "parameters": {"type": "object", "properties": {
            "actions": {"type": "array", "items": {"type": "object", "properties": {
                "device": {"type": "string"}, "action": {"type": "string"}, "value": {}},
                "required": ["device", "action", "value"]}},
            "reason": {"type": "string"},
        }, "required": ["actions", "reason"]},
    }},
]

SYSTEM_PROMPT = """你是智能座舱的车机助手，通过工具帮乘客调节座舱。规则：
1. 先用 get_cabin_state 了解当前状态，再决定操作；不要编造状态。
2. 乘客明确要求的操作用 request_action；温度、音乐这类偏好设置如果乘客没有明确说，用 recommend 发推荐。
3. request_action 会经过仲裁器：如果被拒绝（例如被安全或驾驶员状态占用），不要重复请求同一设置，向乘客说明原因或换一种方式。
4. 可用设备：
{devices}
5. 说话人座位：{seat}。没有指明温区时，温度调整用说话人所在的温区（主驾 set_temp，副驾 set_temp_passenger）。
6. 完成后用一两句简短中文回复乘客，说明做了什么、哪些没做成以及原因。"""


# ================= 护栏：乘客明确提到了哪些设置项 =================

CLAUSE_SPLIT = r"[，,。；;！!？?]|然后|再|并且|同时|顺便|还有"


def explicit_actions(text: str, state: dict, seat: str) -> list[tuple]:
    """把一句话按分句交给本地解析器，返回乘客明确要求的 (device, action, value)。"""
    from .agents.passenger import parse
    out = []
    for clause in re.split(CLAUSE_SPLIT, text):
        if clause.strip():
            out += parse(clause, state, seat)["actions"]
    return out


def explicit_keys(text: str, state: dict, seat: str) -> set[str]:
    return {P.setting_key(d, a) for d, a, _ in explicit_actions(text, state, seat)}


# ================= 工具执行 =================

class Toolbox:
    """校验参数、应用护栏，再交给 executor（MQTT 版在 passenger 智能体里，测试里用假的）。

    executor 需要提供：get_state() -> dict；request(device, action, value) -> dict；recommend(actions, reason) -> dict
    """

    def __init__(self, executor, allowed_preference: set[str]):
        self.executor = executor
        self.allowed_preference = allowed_preference
        self.requested: set[str] = set()

    @staticmethod
    def _check(device, action, value):
        if device not in P.DEVICES or action not in P.DEVICES.get(device, {}):
            return None, f"未知设备或动作 {device}.{action}"
        v, note = validate_value(P.DEVICES[device][action], value)
        return (v, note) if v is not None else (None, f"取值不合法：{note}")

    def call(self, name: str, args: dict) -> dict:
        if name == "get_cabin_state":
            return self.executor.get_state()
        if name == "request_action":
            device, action = args.get("device"), args.get("action")
            value, note = self._check(device, action, args.get("value"))
            if value is None:
                return {"outcome": "invalid", "note": note}
            key = P.setting_key(device, action)
            if key in P.PREFERENCE_SETTINGS and key not in self.allowed_preference:
                return {"outcome": "needs_confirmation", "setting": key,
                        "note": "该设置涉及乘客偏好，乘客没有明确要求，请改用 recommend 发推荐卡片"}
            if key in self.requested:
                # 同一轮对话里同一设置项只请求一次，避免模型被拒绝后反复重试
                return {"outcome": "skipped", "setting": key, "note": "本次对话已经请求过这个设置项"}
            self.requested.add(key)
            return self.executor.request(device, action, value)
        if name == "recommend":
            actions = cloud_llm.sanitize_actions(args.get("actions"))
            if not actions:
                return {"outcome": "invalid", "note": "推荐里没有合法的设备动作"}
            return self.executor.recommend(actions, str(args.get("reason", ""))[:60])
        return {"outcome": "invalid", "note": f"没有这个工具：{name}"}


# ================= 模型 =================

class OpenAICompatLLM:
    """OpenAI 兼容的 tool calling 接口。step() 返回 {"content", "tool_calls": [{"id", "name", "arguments"}]}。"""
    source = "cloud"

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or cloud_llm.config()
        self.model = self.cfg["model"]

    def step(self, messages: list[dict]) -> dict:
        import httpx
        resp = httpx.post(
            f"{self.cfg['base_url']}/chat/completions",
            headers={"Authorization": f"Bearer {self.cfg['api_key']}"},
            json={"model": self.cfg["model"], "messages": messages, "tools": TOOLS, "tool_choice": "auto",
                  "temperature": 0.2},
            timeout=self.cfg["timeout"],
        )
        resp.raise_for_status()
        msg = resp.json()["choices"][0]["message"]
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": c["id"], "name": c["function"]["name"], "arguments": args})
        return {"content": msg.get("content") or "", "tool_calls": calls, "raw": msg}


class LocalRuleLLM:
    """本地规则模拟多轮工具调用：
    第 1 轮读状态；第 2 轮把明确指令 request_action、模糊需求按兜底规则拆成直接执行 / 推荐；
    第 3 轮对被护栏退回的偏好设置改发推荐；最后根据观察结果总结回复。"""
    source = "local"
    model = "local-rules"

    def __init__(self, text: str, seat: str):
        self.text = text
        self.seat = seat
        self.round = 0
        self.state = {}
        self.results: list[tuple[str, dict, dict]] = []  # (工具名, 参数, 观察结果)

    def observe(self, name: str, args: dict, obs: dict):
        if name == "get_cabin_state":
            self.state = obs.get("device", {})
        self.results.append((name, args, obs))

    def step(self, messages: list[dict]) -> dict:
        self.round += 1
        call = lambda name, args: {"id": uuid.uuid4().hex[:8], "name": name, "arguments": args}
        if self.round == 1:
            return {"content": "", "tool_calls": [call("get_cabin_state", {})]}
        if self.round == 2:
            explicit = explicit_actions(self.text, self.state, self.seat)
            if explicit:
                return {"content": "", "tool_calls": [
                    call("request_action", {"device": d, "action": a, "value": v}) for d, a, v in explicit]}
            fb = cloud_llm.fallback(self.text, self.state)
            direct = [a for a in fb["actions"] if P.setting_key(a["device"], a["action"]) not in P.PREFERENCE_SETTINGS]
            pref = [a for a in fb["actions"] if a not in direct]
            calls = [call("request_action", a) for a in direct]
            if pref:
                calls.append(call("recommend", {"actions": pref, "reason": f"「{self.text}」"}))
            if calls:
                return {"content": "", "tool_calls": calls}
            return {"content": "抱歉，我没有理解您的需求，可以换个说法吗？", "tool_calls": []}
        # 被护栏退回的偏好设置改为推荐（只做一次）
        bounced = [a for n, a, o in self.results if n == "request_action" and o.get("outcome") == "needs_confirmation"]
        if self.round == 3 and bounced:
            return {"content": "", "tool_calls": [call("recommend", {"actions": bounced, "reason": "需要您确认"})]}
        return {"content": summarize(self.results), "tool_calls": []}


def summarize(results: list[tuple[str, dict, dict]]) -> str:
    """根据工具观察结果写给乘客的回复。"""
    from .agents.passenger import describe
    done, kept, blocked, recs = [], [], [], []
    for name, args, obs in results:
        if name == "request_action":
            value = obs.get("value") if obs.get("value") is not None else args.get("value")  # 被拒绝时裁决里没有值
            a = [{"device": args.get("device"), "action": args.get("action"), "value": value}]
            if obs.get("outcome") in ("executed", "merged"):
                done.append(describe(a))
            elif obs.get("outcome") == "unchanged":
                kept.append(describe(a, verb=False))
            elif obs.get("outcome") in ("failed", "timeout"):
                blocked.append(f"{describe(a)}（{obs.get('note') or '未确认执行'}）")
            elif obs.get("outcome") == "rejected":
                who = (obs.get("blocked_by") or {}).get("priority")
                blocked.append(f"{describe(a)}（{P_LABEL.get(who, '仲裁器')}优先，暂不能调整）")
        elif name == "recommend" and obs.get("outcome") == "recommended":
            recs.append(describe(args.get("actions", [])))
    parts = []
    if done:
        parts.append("已为您" + "、".join(done))
    if kept:
        parts.append("当前已经是" + "、".join(kept))
    if blocked:
        parts.append("；".join(blocked))
    if recs:
        parts.append("建议" + "、".join(recs) + "，请在推荐卡片上确认")
    return "。".join(parts) + "。" if parts else "没有需要调整的设置。"


P_LABEL = {"safety": "安全预警", "driver_state": "驾驶员状态", "passenger_explicit": "其他乘客指令", "comfort_auto": "舒适调节"}


# ================= 主循环 =================

def run(text: str, executor, seat: str = "front_passenger", llm=None, on_trace=None, cancel=None,
        max_rounds: int = MAX_ROUNDS, deadline_s: float = 30.0) -> dict:
    """执行一次多轮对话。返回 {"reply", "rounds", "source", "model", "trace"}。

    llm 为 None 时：配置了 LLM_API_KEY 用云端，否则用本地规则；云端出错时切换到本地规则继续。
    cancel 是 threading.Event，置位后在下一轮开始前停止。
    """
    session = uuid.uuid4().hex[:8]
    trace: list[dict] = []
    t0 = time.monotonic()

    def emit(kind: str, **kw):
        ev = {"session_id": session, "type": kind, "source": llm.source, "model": llm.model,
              "elapsed_ms": round((time.monotonic() - t0) * 1000), **kw}
        trace.append(ev)
        if on_trace:
            on_trace(ev)

    if llm is None:
        cfg = cloud_llm.config()
        llm = OpenAICompatLLM(cfg) if cfg["api_key"] else LocalRuleLLM(text, seat)
    toolbox = Toolbox(executor, explicit_keys(text, executor.get_state().get("device", {}), seat))
    devices = "\n".join(f"- {k}：{v}" for k, v in P.DEVICE_DOC.items())
    seat_label = {"driver": "主驾", "front_passenger": "副驾"}.get(seat, "后排")
    messages = [{"role": "system", "content": SYSTEM_PROMPT.format(devices=devices, seat=seat_label)},
                {"role": "user", "content": text}]
    emit("user", text=text, seat=seat)

    reply, rnd = None, 0
    while rnd < max_rounds:
        if cancel is not None and cancel.is_set():
            reply = "已取消。"
            emit("cancelled")
            break
        if time.monotonic() - t0 > deadline_s:
            reply = summarize([(e["tool"], e["args"], e["observation"]) for e in trace if e["type"] == "observation"])
            emit("timeout", note="超过总时限")
            break
        rnd += 1
        try:
            out = llm.step(messages)
        except Exception as e:  # 云端超时 / 出错：换本地规则从头规划（已执行的操作不会重复，护栏会跳过）
            if isinstance(llm, LocalRuleLLM):
                raise
            emit("fallback", round=rnd, note=f"云端模型不可用（{type(e).__name__}），改用本地规则")
            llm = LocalRuleLLM(text, seat)
            rnd -= 1
            continue
        if not out["tool_calls"]:
            reply = out["content"] or summarize([(e["tool"], e["args"], e["observation"])
                                                 for e in trace if e["type"] == "observation"])
            break
        messages.append(out.get("raw") or {
            "role": "assistant", "content": out["content"] or None,
            "tool_calls": [{"id": c["id"], "type": "function",
                            "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}}
                           for c in out["tool_calls"]]})
        for c in out["tool_calls"]:
            emit("tool_call", round=rnd, tool=c["name"], args=c["arguments"])
            obs = toolbox.call(c["name"], c["arguments"])
            if isinstance(llm, LocalRuleLLM):
                llm.observe(c["name"], c["arguments"], obs)
            emit("observation", round=rnd, tool=c["name"], args=c["arguments"], observation=obs)
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(obs, ensure_ascii=False)})
    if reply is None:
        reply = summarize([(e["tool"], e["args"], e["observation"]) for e in trace if e["type"] == "observation"])
        emit("max_rounds", note=f"达到最大轮数 {max_rounds}")
    emit("final", round=rnd, text=reply)
    return {"reply": reply, "rounds": rnd, "source": llm.source, "model": llm.model, "trace": trace,
            "session_id": session}
