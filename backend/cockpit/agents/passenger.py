"""乘客需求理解智能体：本地规则 + 云端大模型 + 表情触发的主动服务。

输入：
- cabin/input/utterance：乘客说的话（HMI 输入框，或边缘推理服务 /asr 的语音转写）
- cabin/state/passenger_emotion：边缘推理服务 /emotion/face 的表情识别结果
- cabin/state/passenger_speech_emotion：边缘推理服务 /emotion/speech 的语音情绪结果，与表情按 fuse_emotion 融合
- cabin/hmi/feedback：乘客对推荐卡片的确认 / 拒绝，或对自动执行操作的撤销

处理：
1. 明确的短指令在本地解析，直接以 passenger_explicit 请求执行。
2. 解析不了的模糊请求（needs_cloud），以及 HMI 智能助手页的提问（cabin/agent/ask），交给智能助手
   （agent_react：多轮工具调用，云端大模型或本地规则），每一轮发布到 cabin/agent/trace。
   助手的操作请求以 source=assistant 发给仲裁器，并把裁决结果作为观察结果交回模型。
3. 表情 / 语音融合后持续为负面情绪时主动服务：低风险操作（灯光）直接执行，**仲裁器确认已执行后**才在 HMI
   提示（可撤销）；被拒绝或无变化时不提示；涉及偏好的操作（音乐、温度）发推荐卡片。
"""

import logging
import math
import re
import threading
import time
import uuid
from collections import deque

from .. import agent_react
from .. import protocol as P
from ..arbiter import make_request
from ..bus import AgentNode, setup_logging

NAME = "passenger"
log = logging.getLogger(__name__)

CN_NUM = {"一": 1, "二": 2, "两": 2, "俩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _num(s: str) -> float | None:
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    if s.startswith("十"):  # 十五 -> 15
        return 10 + CN_NUM.get(s[1:], 0) if len(s) > 1 else 10
    if "十" in s:           # 二十六 -> 26
        a, _, b = s.partition("十")
        return CN_NUM.get(a, 0) * 10 + CN_NUM.get(b, 0)
    return CN_NUM.get(s)


NUM = r"(\d+(?:\.\d+)?|[一二两俩三四五六七八九十]+)"

# "有点冷 / 有点热"这类体感指令：每次只调 1℃，占用 30 秒（明确数值的指令用默认 120 秒），
# 避免一次调太多造成过冲后，环境智能体在长时间占用里无法纠正
FEEL_STEP = 1.0
FEEL_HOLD_S = 30
FEEL_INTENTS = {"feel_cold", "feel_hot"}


def temp_zones(text: str, seat: str) -> list[str]:
    """温度指令作用的温区：话里说了主驾 / 副驾 / 两边时按话里的，否则按说话人的座位。"""
    if re.search(r"两边|双区|全车|所有|都", text):
        return list(P.TEMP_ZONES)
    if "主驾" in text:
        return ["set_temp"]
    if "副驾" in text:
        return ["set_temp_passenger"]
    return [P.temp_action(seat)]


def parse(text: str, state: dict, seat: str = "driver") -> dict:
    """返回 {"intent", "actions": [(device, action, value)], "reply"}。state 是设备当前状态，seat 是说话人座位。"""
    t = text.strip().replace(" ", "")
    zones = temp_zones(t, seat)
    temps = {z: state.get(f"hvac.{z}", 24.0) for z in zones}
    fan = state.get("hvac.fan", 3)
    actions = []

    if m := re.search(r"(?:空调|温度)?(?:调到|设到|设为|设置为|开到)" + NUM + r"度", t):
        v = _num(m.group(1))
        actions += [("hvac", z, v) for z in zones]
        intent = "set_temperature"
    elif m := re.search(r"(?:温度|空调)?(调高|升高|高|调低|降低|低)" + NUM + r"度", t):
        d = _num(m.group(2)) or 1
        actions += [("hvac", z, temps[z] + (d if "高" in m.group(1) else -d)) for z in zones]
        intent = "adjust_temperature"
    # 设备名里含"热"（座椅加热），要先于"冷/热"的体感判断
    elif re.search(r"(打开|开)(一下)?座椅加热", t):
        actions.append(("seat_heater", "level", 2))
        intent = "seat_heater_on"
    elif re.search(r"(关闭|关)(一下)?座椅加热", t):
        actions.append(("seat_heater", "level", 0))
        intent = "seat_heater_off"
    elif re.search(r"(好|有点|有些|太|很)?冷", t) and not re.search(r"(不冷|冷气)", t):
        actions += [("hvac", z, temps[z] + FEEL_STEP) for z in zones] + [("hvac", "fan", max(1, fan - 1))]
        intent = "feel_cold"
    elif re.search(r"(好|有点|有些|太|很)?热", t) and "不热" not in t:
        actions += [("hvac", z, temps[z] - FEEL_STEP) for z in zones] + [("hvac", "fan", min(7, fan + 1))]
        intent = "feel_hot"
    elif re.search(r"风(太)?大|风小一?点|小点风", t):
        actions.append(("hvac", "fan", max(0, fan - 2)))
        intent = "fan_down"
    elif re.search(r"风(太)?小|风大一?点|大点风", t):
        actions.append(("hvac", "fan", min(7, fan + 2)))
        intent = "fan_up"
    elif re.search(r"(打开|开)(一下)?(车内)?灯|灯(打开|开一下)|太暗", t):
        actions.append(("cabin_light", "brightness", 70))
        intent = "light_on"
    elif re.search(r"(关闭|关)(一下)?(车内)?灯|灯(关掉|关上|关一下)|太亮|刺眼", t):
        actions.append(("cabin_light", "brightness", 10))
        intent = "light_off"
    elif re.search(r"外循环|换气|透透气", t):
        actions.append(("hvac", "air_mode", "fresh"))
        intent = "fresh_air"
    elif "内循环" in t:
        actions.append(("hvac", "air_mode", "recirc"))
        intent = "recirc"
    elif re.search(r"(关闭|关掉|关|停止|暂停)(一下)?(音乐|歌)", t):
        actions.append(("media", "playlist", "off"))
        intent = "media_off"
    elif re.search(r"(放|播放|来点|来首|听)(一下|一点|一首|点)?(轻音乐|舒缓的?(音乐|歌))", t):
        actions.append(("media", "playlist", "light"))
        intent = "media_light"
    elif re.search(r"(放|播放|来点|来首|听)(一下|一点|一首|点)?(动感|嗨|劲爆)的?(音乐|歌)", t):
        actions.append(("media", "playlist", "energetic"))
        intent = "media_energetic"
    elif m := re.search(r"音量(调到|设到|开到)" + NUM, t):
        actions.append(("media", "volume", _num(m.group(2))))
        intent = "set_volume"
    elif re.search(r"(音量|声音)(调|开)?(大|高)一?点|大声一?点", t):
        actions.append(("media", "volume", state.get("media.volume", 12) + 4))
        intent = "volume_up"
    elif re.search(r"(音量|声音)(调|开)?(小|低)一?点|小声一?点", t):
        actions.append(("media", "volume", state.get("media.volume", 12) - 4))
        intent = "volume_down"
    else:
        return {"intent": "unknown", "actions": [], "needs_cloud": True,
                "reply": "这句话含义较模糊，交给云端大模型理解"}

    hold_s = FEEL_HOLD_S if intent in FEEL_INTENTS else None
    return {"intent": intent, "actions": actions, "needs_cloud": False, "reply": "", "hold_s": hold_s}


# ================= 主动服务（纯逻辑，便于单元测试） =================

NEGATIVE = {"anger", "contempt", "disgust"}
EMOTION_LABEL = {"anger": "生气", "contempt": "不耐烦", "disgust": "烦躁", "fear": "紧张",
                 "happiness": "开心", "neutral": "平静", "sadness": "低落", "surprise": "惊讶"}


def split_by_risk(actions: list[dict]) -> tuple[list[dict], list[dict]]:
    """拆成（可直接执行的低风险操作，需要乘客确认的操作）。"""
    low = [a for a in actions if P.setting_key(a["device"], a["action"]) in P.LOW_RISK_SETTINGS]
    rest = [a for a in actions if a not in low]
    return low, rest


def emotion_actions(emotion: str, state: dict) -> tuple[str, list[dict]]:
    """负面情绪 → 调暗灯光 + 推荐轻音乐；低落 → 推荐轻音乐。已经在放轻音乐时不再推荐音乐。"""
    actions = []
    if emotion in NEGATIVE:
        if state.get("cabin_light.brightness", 20) > 30:
            actions.append({"device": "cabin_light", "action": "brightness", "value": 30})
        title = f"乘客看起来有些{EMOTION_LABEL[emotion]}"
    elif emotion == "sadness":
        title = "乘客看起来情绪低落"
    else:
        return "", []
    if state.get("media.playlist") != "light":
        actions.append({"device": "media", "action": "playlist", "value": "light"})
        actions.append({"device": "media", "action": "volume", "value": min(state.get("media.volume", 12), 10)})
    return title, actions


class EmotionTrigger:
    """常规模式按持续时间；演示模式允许负面表情抖动，使用短窗口投票与统一冷却。"""

    def __init__(self, min_s: float = 6.0, cooldown_s: float = 300.0):
        self.min_s = min_s
        self.cooldown_s = cooldown_s
        self.mode = "normal"
        self.revision = 0
        self.reset()

    def reset(self):
        self.revision += 1
        self.current = None
        self.since = 0.0
        self.next_allowed: dict[str, float] = {}
        self.samples = deque(maxlen=3)

    def set_mode(self, mode: str):
        if mode not in {"normal", "demo"}:
            return
        if mode != self.mode:
            self.mode = mode
            self.reset()

    def _key(self, emotion: str | None) -> str | None:
        return "negative" if self.mode == "demo" else emotion

    def status(self, t: float) -> dict:
        remaining = max(0, self.next_allowed.get(self._key(self.current), 0) - t)
        return {"mode": self.mode, "cooldown_remaining_s": math.ceil(remaining),
                "recent_hits": sum(e in NEGATIVE | {"sadness"} for ts, e in self.samples if t - ts <= 8)}

    def feed(self, t: float, emotion: str | None) -> str | None:
        if self.mode == "demo":
            # 最多取 8 秒内最近 3 次识别；无脸 / 中性也占一次，不能累积陈旧结果。
            self.samples.append((t, emotion))
            self.current = emotion
            if emotion not in NEGATIVE | {"sadness"} or self.status(t)["recent_hits"] < 2:
                return None
            if t < self.next_allowed.get("negative", 0):
                return None
            self.next_allowed["negative"] = t + 10
            self.samples.clear()
            return emotion
        if emotion != self.current:
            self.current, self.since = emotion, t
            return None
        if emotion is None or t - self.since < self.min_s or t < self.next_allowed.get(emotion, 0.0):
            return None
        self.next_allowed[emotion] = t + self.cooldown_s
        return emotion

    def rejected(self, emotion: str, t: float):
        self.next_allowed[self._key(emotion)] = t + (20 if self.mode == "demo" else self.cooldown_s * 2)


# ---- 语音情绪与表情融合 ----
SPEECH_TTL_S = 10.0        # 语音情绪结果的有效期：超过后不再参与融合
SPEECH_MIN_CONF = 0.5      # 低于此置信度的语音结果忽略
SPEECH_STRONG_CONF = 0.7   # 语音结果足以推翻 / 补充表情结果所需的置信度
NEGATIVE_ANY = NEGATIVE | {"sadness"}
MILD_SPEECH = {"neutral", "calm", "happiness"}


def fuse_emotion(face: str | None, speech: str | None, speech_conf: float = 0.0) -> str | None:
    """把表情标签与（仍在有效期内的）语音情绪标签融合成一个标签，规则如下：
    1. 没有语音结果或语音置信度低 → 只用表情；
    2. 没检测到人脸 → 用语音（calm 视为 neutral）；
    3. 表情为负面（生气 / 烦躁 / 不耐烦 / 低落），语音高置信度判为平静 / 中性 / 开心 → 视为 neutral
       （FER2013 模型对 disgust 召回率仅约 10%，需要第二个模态交叉验证）；
    4. 表情为 neutral，语音高置信度判为负面 → 采用语音标签；
    5. 其余情况以表情为准（包括两者一致的负面）。"""
    if speech is None or speech_conf < SPEECH_MIN_CONF:
        return face
    speech = "neutral" if speech == "calm" else speech
    strong = speech_conf >= SPEECH_STRONG_CONF
    if face is None:
        return speech
    if face in NEGATIVE_ANY and strong and speech in MILD_SPEECH:
        return "neutral"
    if face == "neutral" and strong and speech in NEGATIVE_ANY:
        return speech
    return face


# ---- 自动执行：等仲裁结果再提示 ----
EXECUTED = "executed"      # 仲裁器 cabin/decision 里 outcome 表示"已执行"的取值（与 arbiter.py 保持一致）


class AutoExecutionTracker:
    """跟踪自动执行请求的仲裁结果。一组请求（同一个提示）全部有裁决，或超时后，才给出结果：
    只有仲裁器确认 executed 的动作才会进入提示和撤销列表；被拒绝 / 无变化 / 超时的动作不提示。"""

    def __init__(self, timeout_s: float = 3.0):
        self.timeout_s = timeout_s
        self.groups: dict[str, dict] = {}
        self.index: dict[str, str] = {}   # request_id -> group id

    def start(self, gid: str, kind: str, title: str, actions: list[dict], previous: list[dict],
              request_ids: list[str], now: float):
        self.groups[gid] = {"gid": gid, "kind": kind, "title": title, "actions": actions, "previous": previous,
                            "ids": list(request_ids), "decisions": {}, "deadline": now + self.timeout_s}
        for rid in request_ids:
            self.index[rid] = gid

    def on_decision(self, decision: dict, now=None) -> dict | None:
        gid = self.index.get(decision.get("request_id"))
        group = self.groups.get(gid) if gid else None
        if group is None or decision["request_id"] in group["decisions"]:
            return None
        if now is not None and now >= group["deadline"]:
            self._finish(gid)
            return None
        group["decisions"][decision["request_id"]] = decision
        if len(group["decisions"]) < len(group["ids"]):
            return None
        return self._finish(gid)

    def clear(self):
        self.groups.clear()
        self.index.clear()

    def discard(self, kind: str):
        """丢弃某类还在等仲裁结果的自动执行（例如演示复位后，旧一轮的裁决不能再弹提示）。"""
        for gid in [g for g, v in self.groups.items() if v["kind"] == kind]:
            for rid in self.groups.pop(gid)["ids"]:
                self.index.pop(rid, None)

    def expire(self, now: float) -> list[dict]:
        return [self._finish(gid) for gid in [g for g, v in self.groups.items() if v["deadline"] <= now]]

    def _finish(self, gid: str) -> dict:
        group = self.groups.pop(gid)
        executed, skipped = [], []
        for i, rid in enumerate(group["ids"]):
            self.index.pop(rid, None)
            d = group["decisions"].get(rid)
            if d and d.get("outcome") == EXECUTED:
                action, before = group["actions"][i], group["previous"][i]
                executed.append(({**action, "value": d.get("value", action.get("value"))},
                                 {**before, "value": d.get("previous_value", before.get("value"))}))
            else:
                skipped.append({"action": group["actions"][i], "outcome": (d or {}).get("outcome", "timeout"),
                                "note": (d or {}).get("note")})
        return {"gid": gid, "kind": group["kind"], "title": group["title"],
                "actions": [a for a, _ in executed], "previous": [p for _, p in executed], "skipped": skipped}


def agent_react_hold(device: str, action: str) -> float | None:
    """智能助手调温度按体感类处理（30 秒占用），其余用默认值。"""
    return FEEL_HOLD_S if device == "hvac" and action in P.TEMP_ZONES else None


def confirmed_actions(rec: dict) -> list[dict]:
    """乘客确认推荐后要执行的动作：云端 / 兜底规则给出的温度调整按体感类处理，只占用 30 秒。"""
    out = []
    for a in rec["actions"]:
        if rec.get("kind") == "cloud" and a["device"] == "hvac" and a["action"] in P.TEMP_ZONES:
            a = {**a, "hold_s": FEEL_HOLD_S}
        out.append(a)
    return out


def describe(actions: list[dict], verb: bool = True) -> str:
    """把动作列表写成给乘客看的一句话。verb=True：「切换外循环、风量调到 5 档」；verb=False：「外循环、风量 5 档」。"""
    playlist = {"light": "轻音乐", "energetic": "动感音乐", "off": "音乐关闭"}
    to = "调到 " if verb else " "
    n = lambda v: f"{v:g}" if isinstance(v, float) else v  # 22.0 -> 22
    fmt = {
        "hvac.set_temp": lambda v: f"主驾温区{to}{n(v)}℃",
        "hvac.set_temp_passenger": lambda v: f"副驾温区{to}{n(v)}℃",
        "hvac.fan": lambda v: f"风量{to}{v} 档",
        "hvac.air_mode": lambda v: ("切换" if verb else "") + ("外循环" if v == "fresh" else "内循环"),
        "seat_heater.level": lambda v: f"座椅加热{to}{v} 档" if v else "关闭座椅加热",
        "cabin_light.brightness": lambda v: f"车内灯光{to}{v}%",
        "media.playlist": lambda v: (("播放" if verb else "") + playlist[v]) if v != "off" else "关闭音乐",
        "media.volume": lambda v: f"音量{to}{v}",
    }
    parts = []
    for a in actions:
        key = P.setting_key(a["device"], a["action"])
        parts.append(fmt[key](a["value"]) if key in fmt else f"{key} → {a['value']}")
    return "、".join(parts)


def main():
    setup_logging()
    node = AgentNode(NAME)
    device_state: dict = dict(P.DEFAULT_DEVICE_STATE)
    pending: dict[str, dict] = {}   # 推荐 id -> 推荐内容（等待乘客确认）
    notices: dict[str, dict] = {}   # 自动执行 id -> {actions, previous}（可撤销）
    trigger = EmotionTrigger()
    auto = AutoExecutionTracker()
    demo_reset = {"targets": {}, "started": 0.0, "error": ""}
    last_emotion = {"label": None, "face": None}   # label：融合后；face：仅表情
    last_speech = {"label": None, "conf": 0.0, "t": 0.0}
    voices, faces = {}, {}

    def clear_emotion():
        voices.clear()
        faces.clear()
        last_speech.update(label=None, conf=0, t=0)
        last_emotion.update(face=None, label=None)

    t0 = time.monotonic()

    def emotion_service_status():
        if demo_reset["targets"] and time.monotonic() - demo_reset["started"] > 5:
            demo_reset["targets"] = {}
            demo_reset["error"] = "设备未完成复位，请检查仲裁器连接或稍后重试"
        node.publish(P.EMOTION_SERVICE_STATUS, {
            **trigger.status(time.monotonic() - t0),
            "pending": any(r.get("kind") == "emotion" for r in pending.values()),
            "recommendation_ids": [rid for rid, r in pending.items() if r.get("kind") == "emotion"],
            "notice_ids": [nid for nid, n in notices.items() if n.get("kind") == "emotion"],
            "resetting": bool(demo_reset["targets"]), "reset_error": demo_reset["error"],
            "fusion": {"face": last_emotion["face"], "speech": last_speech["label"],
                       "speech_conf": last_speech["conf"], "fused": last_emotion["label"]},
        }, retain=True)

    @node.on(P.EMOTION_SERVICE_CONTROL)
    def on_emotion_service_control(topic, payload):
        if "mode" in payload:
            trigger.set_mode(payload["mode"])
            if trigger.mode == "normal":
                demo_reset.update(targets={}, error="")
        if payload.get("reset") is True:
            trigger.reset()
            clear_emotion()
            if trigger.mode == "demo":
                # 一次按钮恢复下一轮演示所需的完整状态，旧反馈不能影响新一轮。
                for store in (pending, notices):
                    for rid in [rid for rid, r in store.items() if r.get("kind") == "emotion"]:
                        del store[rid]
                auto.discard("emotion")
                demo_reset.update(targets={"media.playlist": "off", "cabin_light.brightness": 70},
                                  started=time.monotonic(), error="")
                request([{"device": "media", "action": "playlist", "value": "off"},
                         {"device": "cabin_light", "action": "brightness", "value": 70}],
                        "乘客重置主动服务演示：关闭音乐、灯光恢复 70%")
        emotion_service_status()

    def request(actions, reason, priority="passenger_explicit"):
        """发出操作请求，返回与 actions 顺序对应的 request_id 列表。"""
        ids = []
        for a in actions:
            req = make_request(NAME, priority, a["device"], a["action"], a["value"], reason, a.get("hold_s"))
            node.publish(P.CMD_REQUEST.format(device=a["device"]), req)
            ids.append(req["request_id"])
        return ids

    def recommend(kind, title, actions, reply="", source="rules", extra=None):
        rid = uuid.uuid4().hex[:10]
        rec = {"recommendation_id": rid, "kind": kind, "title": title, "text": describe(actions),
               "actions": actions, "reply": reply, "source": source, "expires_s": 60, **(extra or {})}
        pending[rid] = {**rec, "expires": time.monotonic() + 60}
        node.publish(P.HMI_RECOMMEND, rec)
        return rid

    def auto_execute(kind, title, actions):
        """低风险操作：先发请求，等仲裁器裁决为 executed 后才发提示（见 on_decision / expire）。"""
        nid = uuid.uuid4().hex[:10]
        previous = [{**a, "value": device_state.get(P.setting_key(a["device"], a["action"]))} for a in actions]
        requests = [make_request(NAME, "passenger_explicit", a["device"], a["action"], a["value"],
                                 f"主动服务：{title}（低风险，自动执行）", a.get("hold_s")) for a in actions]
        auto.start(nid, kind, title, actions, previous, [r["request_id"] for r in requests], time.monotonic())
        for req in requests:
            node.publish(P.CMD_REQUEST.format(device=req["device"]), req)

    @node.on(P.SIM_RESET)
    def reset_inflight(topic, payload):
        auto.clear()
        clear_emotion()
        notices.clear()
        pending.clear()
        trigger.reset()
        emotion_service_status()

    def publish_notice(result):
        if not result["actions"]:
            log.info("主动服务「%s」没有执行，不提示：%s", result["title"], result["skipped"])
            return
        nid = result["gid"]
        notices[nid] = {"kind": result["kind"], "actions": result["actions"], "previous": result["previous"],
                        "expires": time.monotonic() + 120}
        node.publish(P.HMI_NOTICE, {"notice_id": nid, "kind": result["kind"], "title": result["title"],
                                    "text": f"已为您{describe(result['actions'])}", "actions": result["actions"],
                                    "undo_s": 120})
        emotion_service_status()

    @node.on(P.DEVICE_STATE)
    def on_device(topic, payload):
        device_state.update(payload.get("state", {}))
        if demo_reset["targets"] and all(device_state.get(k) == v for k, v in demo_reset["targets"].items()):
            demo_reset["targets"] = {}
            trigger.reset()  # 从设备复位完成后开始采集新一轮证据
            emotion_service_status()

    # ---- 智能助手：MQTT 版工具执行器 ----
    waiting: dict[str, dict] = {}   # request_id -> {"event", "decision"}
    sensors: dict = {}
    driver = {"state": {}}
    current = {"cancel": None}

    @node.on(P.SENSOR_ALL)
    def on_sensor(topic, payload):
        sensors[topic.rsplit("/", 1)[-1]] = payload

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        driver["state"] = payload

    @node.on(P.DECISION)
    def on_decision(topic, d):
        if (result := auto.on_decision(d, time.monotonic())) is not None:
            publish_notice(result)
        w = waiting.get(d.get("request_id"))
        if w:
            w["decision"] = d
            w["event"].set()

    class MqttExecutor:
        def __init__(self, text):
            self.text = text

        def get_state(self):
            with node.lock:
                return {
                    "device": dict(device_state),
                    "sensors": {k: {kk: vv for kk, vv in v.items() if kk != "ts"} for k, v in sensors.items()
                                if k in ("cabin_temp", "co2", "humidity", "ambient_light", "seat_occupancy")},
                    "driver": {k: driver["state"].get(k) for k in ("level", "fatigue_label", "score")},
                    "passenger_emotion": last_emotion["label"],
                }

        def request(self, device, action, value):
            hold_s = agent_react_hold(device, action)
            req = make_request("assistant", "passenger_explicit", device, action, value,
                               f"智能助手：「{self.text}」", hold_s)
            w = {"event": threading.Event(), "decision": None}
            waiting[req["request_id"]] = w
            node.publish(P.CMD_REQUEST.format(device=device), req)
            ok = w["event"].wait(2.0)   # 等仲裁器的裁决，最多 2 秒
            waiting.pop(req["request_id"], None)
            if not ok:
                return {"outcome": "timeout", "note": "2 秒内没有收到仲裁结果"}
            d = w["decision"]
            return {k: d.get(k) for k in ("outcome", "value", "note", "blocked_by", "hold_s")}

        def recommend(self, actions, reason):
            with node.lock:
                rid = recommend("cloud", reason or f"「{self.text}」", actions, source="assistant")
            return {"outcome": "recommended", "recommendation_id": rid, "note": "已发推荐卡片，等待乘客确认"}

    def run_assistant(text, seat, emotion=None):
        cancel = threading.Event()
        if current["cancel"]:
            current["cancel"].set()  # 新的提问会取消正在进行的对话
        current["cancel"] = cancel
        result = agent_react.run(text, MqttExecutor(text), seat=seat, cancel=cancel,
                                 on_trace=lambda ev: node.publish(P.AGENT_TRACE, ev))
        node.publish(P.PASSENGER_STATE, {
            "text": text, "intent": "assistant", "actions": [], "needs_cloud": False,
            "parser": result["source"], "reply": result["reply"], "rounds": result["rounds"],
            "emotion": emotion,
        })

    def start_assistant(text, seat, emotion=None):
        # 多轮调用可能要好几秒，放到后台线程，避免阻塞 MQTT 回调
        threading.Thread(target=run_assistant, args=(text, seat, emotion), daemon=True).start()

    @node.on(P.AGENT_ASK)
    def on_ask(topic, payload):
        if payload.get("text", "").strip():
            start_assistant(payload["text"].strip(), payload.get("seat", "front_passenger"), last_emotion["label"])

    @node.on(P.AGENT_CANCEL)
    def on_cancel(topic, payload):
        if current["cancel"]:
            current["cancel"].set()

    @node.on(P.UTTERANCE)
    def on_utterance(topic, payload):
        text = payload.get("text", "")
        result = parse(text, device_state, payload.get("seat", "front_passenger"))
        emotion = payload.get("emotion") or last_emotion["label"]
        node.publish(P.PASSENGER_STATE, {
            "text": text,
            "seat": payload.get("seat", "front_passenger"),
            "intent": result["intent"],
            "actions": [{"device": d, "action": a, "value": v} for d, a, v in result["actions"]],
            "needs_cloud": result["needs_cloud"],
            "parser": "local_rules",
            "reply": result["reply"],
            "emotion": emotion,
            "source": payload.get("source", "text"),
            "simulated": payload.get("simulated", False),
        })
        for device, action, value in result["actions"]:
            node.publish(P.CMD_REQUEST.format(device=device), make_request(
                NAME, "passenger_explicit", device, action, value, f"乘客：「{text}」", result["hold_s"]))
        if result["needs_cloud"]:
            start_assistant(text, payload.get("seat", "front_passenger"), emotion)

    def process_emotion(seat):
        """表情 / 语音融合后的标签送入触发器；表情和语音任一路来新结果时都会调用。"""
        last_emotion["face"] = faces.get(seat)
        last_speech.update(voices.get(seat, dict(label=None, conf=0, t=0)))
        sp = last_speech
        speech = sp["label"] if sp["label"] and time.monotonic() - sp["t"] <= SPEECH_TTL_S else None
        label = fuse_emotion(last_emotion["face"], speech, sp["conf"])
        last_emotion["label"] = label   # 智能助手看到的是融合后的情绪
        if demo_reset["targets"] or demo_reset["error"]:
            return
        # 短冷却的演示模式也只保留一张待确认的情绪推荐。
        if any(r.get("kind") == "emotion" for r in pending.values()):
            return
        fired = trigger.feed(time.monotonic() - t0, label)
        if not fired:
            return
        title, actions = emotion_actions(fired, device_state)
        low, rest = split_by_risk(actions)
        if low:
            auto_execute("emotion", title, low)
        if rest:
            recommend("emotion", title, rest, extra={"emotion": fired, "trigger_revision": trigger.revision})
        emotion_service_status()

    @node.on(P.PASSENGER_EMOTION)
    def on_emotion(topic, payload):
        seat = payload.get("seat", "front_passenger")
        if seat not in ("front_passenger", "rear_left", "rear_right"):
            return
        faces[seat] = payload.get("emotion") if payload.get("face", True) else None
        process_emotion(seat)

    @node.on(P.PASSENGER_SPEECH_EMOTION)
    def on_speech_emotion(topic, payload):
        seat = payload.get("seat", "front_passenger")
        conf = payload.get("confidence", 0)
        if seat not in ("front_passenger", "rear_left", "rear_right"):
            return
        if not isinstance(conf, (int, float)) or not 0 <= conf <= 1:
            return
        voices[seat] = dict(label=payload.get("emotion"), conf=conf, t=time.monotonic())
        process_emotion(seat)

    @node.on(P.HMI_FEEDBACK)
    def on_feedback(topic, fb):
        if nid := fb.get("notice_id"):
            notice = notices.pop(nid, None)
            if notice and fb.get("undo"):
                request(notice["previous"], "乘客撤销了自动执行的操作")
            emotion_service_status()
            return
        rec = pending.pop(fb.get("recommendation_id"), None)
        if rec is None:
            return
        if fb.get("accepted"):
            request(confirmed_actions(rec), f"乘客确认推荐：{rec['title']}")
        elif rec.get("emotion") and rec.get("trigger_revision") == trigger.revision:
            trigger.rejected(rec["emotion"], time.monotonic() - t0)
        emotion_service_status()

    def expire_auto():
        for result in auto.expire(time.monotonic()):
            publish_notice(result)

    def expire():
        now = time.monotonic()
        for store in (pending, notices):
            for k in [k for k, v in store.items() if v["expires"] < now]:
                del store[k]

    node.every(5.0, expire)
    node.every(0.5, expire_auto)
    node.every(1.0, emotion_service_status)
    node.run()


if __name__ == "__main__":
    main()
