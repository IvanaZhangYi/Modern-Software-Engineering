"""云端大模型理解模糊的乘客请求（OpenAI 兼容接口），失败时退回本地规则。

环境变量：
- LLM_BASE_URL：默认 https://api.deepseek.com/v1（通义千问可用 https://dashscope.aliyuncs.com/compatible-mode/v1）
- LLM_MODEL：默认 deepseek-chat（通义千问可用 qwen-plus）
- LLM_API_KEY：没有配置时直接走本地规则
- LLM_TIMEOUT：默认 5 秒

大模型只能返回 protocol.DEVICES 里的设备动作；返回内容先校验、截断取值，不合法的动作直接丢弃。
"""

import json
import os
import re
import time

from . import protocol as P
from .arbiter import validate_value

SYSTEM_PROMPT = """你是智能座舱的乘客需求理解模块。根据乘客的一句话和车内当前状态，决定要执行的设备操作。
只能使用下列设备设置项（键名为 "设备.动作"）：
{devices}
只输出一个 JSON 对象，不要输出其他文字，格式：
{{"actions": [{{"device": "hvac", "action": "air_mode", "value": "fresh"}}], "reply": "给乘客的一句简短中文回复"}}
没有合适的操作时 actions 为空数组。数值不要超出范围，最多 3 个操作。"""


def config() -> dict:
    return {
        "base_url": os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/"),
        "model": os.environ.get("LLM_MODEL", "deepseek-chat"),
        "api_key": os.environ.get("LLM_API_KEY", ""),
        "timeout": float(os.environ.get("LLM_TIMEOUT", 5)),
    }


def sanitize_actions(actions) -> list[dict]:
    """只保留合法设备动作，取值截断到合法范围，同一设置项只保留第一个。"""
    out, seen = [], set()
    if not isinstance(actions, list):
        return out
    for a in actions:
        if not isinstance(a, dict):
            continue
        device, action = a.get("device"), a.get("action")
        if device not in P.DEVICES or action not in P.DEVICES[device]:
            continue
        value, _ = validate_value(P.DEVICES[device][action], a.get("value"))
        key = P.setting_key(device, action)
        if value is None or key in seen:
            continue
        seen.add(key)
        out.append({"device": device, "action": action, "value": value})
    return out[:3]


def fallback(text: str, state: dict, emotion: str | None = None) -> dict:
    """断网或没有 key 时的本地兜底规则：覆盖常见的模糊表达。"""
    t = text.replace(" ", "")
    fan = state.get("hvac.fan", 3)
    vol = state.get("media.volume", 12)
    light = state.get("cabin_light.brightness", 20)
    actions, replies = [], []
    if re.search(r"闷|透不过气|憋|空气不好", t):
        actions += [{"device": "hvac", "action": "air_mode", "value": "fresh"},
                    {"device": "hvac", "action": "fan", "value": min(7, fan + 2)}]
        replies.append("已为您切换外循环并加大风量")
    if re.search(r"安静|吵|太响|小声|头疼", t):
        actions.append({"device": "media", "action": "volume", "value": max(0, vol - 8)})
        replies.append("已调低媒体音量")
    if re.search(r"轻音乐|放松|舒缓|心烦|烦躁|郁闷|累了", t):
        actions.append({"device": "media", "action": "playlist", "value": "light"})
        replies.append("为您播放轻音乐")
    if re.search(r"困|犯困|提神|没精神", t):
        actions.append({"device": "media", "action": "playlist", "value": "energetic"})
        actions.append({"device": "cabin_light", "action": "brightness", "value": max(light, 70)})
        replies.append("为您播放动感音乐并调亮灯光")
    if re.search(r"睡一会|休息一下|眯一会", t):
        actions.append({"device": "cabin_light", "action": "brightness", "value": 10})
        actions.append({"device": "media", "action": "playlist", "value": "light"})
        replies.append("已调暗灯光并播放轻音乐，祝您休息好")
    actions = sanitize_actions(actions)
    return {"actions": actions, "reply": "；".join(replies) if actions else "抱歉，没有理解您的需求"}


def _parse_json(content: str) -> dict:
    """兼容模型把 JSON 包在 ```json 代码块里的情况。"""
    m = re.search(r"\{.*\}", content, re.S)
    if not m:
        raise ValueError("模型没有返回 JSON")
    return json.loads(m.group(0))


def call_llm(text: str, state: dict, emotion: str | None, cfg: dict) -> dict:
    import httpx

    devices = "\n".join(f"- {k}：{v}" for k, v in P.DEVICE_DOC.items())
    current = {k: v for k, v in state.items() if k in P.DEVICE_DOC}
    user = f"乘客说：「{text}」\n车内当前状态：{json.dumps(current, ensure_ascii=False)}"
    if emotion:
        user += f"\n乘客表情：{emotion}"
    resp = httpx.post(
        f"{cfg['base_url']}/chat/completions",
        headers={"Authorization": f"Bearer {cfg['api_key']}"},
        json={
            "model": cfg["model"],
            "messages": [{"role": "system", "content": SYSTEM_PROMPT.format(devices=devices)},
                         {"role": "user", "content": user}],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        },
        timeout=cfg["timeout"],
    )
    resp.raise_for_status()
    data = _parse_json(resp.json()["choices"][0]["message"]["content"])
    return {"actions": sanitize_actions(data.get("actions")), "reply": str(data.get("reply", ""))[:100]}


def understand(text: str, state: dict, emotion: str | None = None, cfg: dict | None = None) -> dict:
    """返回 {actions, reply, source: cloud/fallback, latency_ms, model, error}。"""
    cfg = cfg or config()
    t0 = time.perf_counter()
    error = None
    if cfg["api_key"]:
        try:
            result = call_llm(text, state, emotion, cfg)
            return {**result, "source": "cloud", "model": cfg["model"],
                    "latency_ms": round((time.perf_counter() - t0) * 1000), "error": None}
        except Exception as e:  # 超时、断网、返回格式不对都退回本地规则
            error = f"{type(e).__name__}: {e}"[:200]
    else:
        error = "未配置 LLM_API_KEY"
    result = fallback(text, state, emotion)
    return {**result, "source": "fallback", "model": None,
            "latency_ms": round((time.perf_counter() - t0) * 1000), "error": error}


if __name__ == "__main__":
    import sys
    print(json.dumps(understand(" ".join(sys.argv[1:]) or "有点闷，想安静一会儿", dict(P.DEFAULT_DEVICE_STATE)),
                     ensure_ascii=False, indent=2))
