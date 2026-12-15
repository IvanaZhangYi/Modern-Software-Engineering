"""仲裁器：所有智能体的设备操作请求都经过这里，按优先级裁决后再下发执行。

裁决规则：
1. 请求格式不合法（未知设备/动作/优先级）或已过期 -> 拒绝。
2. 某设备设置项被其他智能体更高优先级的请求"占用"中 -> 拒绝，并记录是被谁占用。
3. 否则执行（同级冲突按时间新者优先）；数值超出范围时截断到合法范围。
4. 执行后按该请求的优先级设置占用时长（见 protocol.HOLD_SECONDS）；请求可带 hold_s 缩短占用（不能延长），
   例如"有点冷"这类体感指令只占用 30 秒，让环境智能体能更快纠正过冲。
5. 目标值与当前值相同 -> 记为 unchanged，不重复下发。
每次裁决都发布到 cabin/decision，由 recorder 写入 SQLite，便于追溯。
"""

import time
import uuid
from dataclasses import dataclass

from . import protocol as P
from .bus import AgentNode, now_ms, setup_logging


@dataclass
class Hold:
    priority: str
    source: str
    request_id: str
    until_ms: int


def _validate_value(spec, value):
    """返回 (合法值, 备注)；不合法时合法值为 None。"""
    if spec is bool:
        if isinstance(value, bool):
            return value, ""
        return None, "需要布尔值"
    if isinstance(spec, set):
        return (value, "") if value in spec else (None, f"取值必须是 {sorted(spec)}")
    lo, hi = spec
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "需要数值"
    clamped = min(max(value, lo), hi)
    if isinstance(lo, int) and isinstance(hi, int):
        clamped = int(round(clamped))
    return clamped, ("" if clamped == value else f"已截断到 {clamped}")


validate_value = _validate_value  # 供云端大模型结果校验复用


def effective_hold(priority: str, hold_s=None) -> float:
    """实际占用秒数 = min(请求的 hold_s, 该优先级默认值)；hold_s 缺省或不合法时用默认值。"""
    default = P.HOLD_SECONDS[priority]
    if isinstance(hold_s, bool) or not isinstance(hold_s, (int, float)) or hold_s < 0:
        return default
    return min(hold_s, default)


class Arbiter:
    """纯逻辑，不依赖 MQTT，方便单元测试。"""

    def __init__(self, request_ttl_ms: int = 5000):
        self.state = dict(P.DEFAULT_DEVICE_STATE)
        self.holds: dict[str, Hold] = {}
        self.request_ttl_ms = request_ttl_ms

    def decide(self, req: dict, now: int | None = None) -> dict:
        now = now if now is not None else now_ms()
        device, action, priority = req.get("device"), req.get("action"), req.get("priority")
        decision = {
            "decision_id": uuid.uuid4().hex[:12],
            "request_id": req.get("request_id"),
            "source": req.get("source"),
            "priority": priority,
            "device": device,
            "action": action,
            "requested_value": req.get("value"),
            "value": None,
            "reason": req.get("reason", ""),
            "request_ts": req.get("ts"),
            "ts": now,
            "outcome": "rejected",
            "note": "",
            "blocked_by": None,
            "overrides": None,
            "hold_s": 0,
        }

        if device not in P.DEVICES or action not in P.DEVICES[device]:
            decision["note"] = f"未知设备或动作 {device}.{action}"
            return decision
        if priority not in P.PRIORITY:
            decision["note"] = f"未知优先级 {priority}"
            return decision
        if req.get("ts") and now - req["ts"] > self.request_ttl_ms:
            decision["note"] = "请求已过期"
            return decision

        value, note = _validate_value(P.DEVICES[device][action], req.get("value"))
        if value is None:
            decision["note"] = note
            return decision

        key = P.setting_key(device, action)
        hold = self.holds.get(key)
        if hold and hold.until_ms <= now:
            del self.holds[key]
            hold = None
        # 智能体可以更新自己占用的设置项（例如疲劳解除后环境智能体恢复舒适温度）
        if hold and hold.source != req.get("source") and P.PRIORITY[priority] < P.PRIORITY[hold.priority]:
            decision["blocked_by"] = {"source": hold.source, "priority": hold.priority, "request_id": hold.request_id}
            decision["note"] = f"被 {hold.source}（{hold.priority}）占用，剩余 {(hold.until_ms - now) / 1000:.0f} 秒"
            return decision

        if hold and hold.source != req.get("source"):
            decision["overrides"] = {"source": hold.source, "priority": hold.priority, "request_id": hold.request_id}
        hold_s = effective_hold(priority, req.get("hold_s"))
        decision["hold_s"] = hold_s
        if hold_s == 0:
            self.holds.pop(key, None)  # 走到这里说明没有被拦截，旧占用要么已过期、要么属于自己
        else:
            self.holds[key] = Hold(priority, req.get("source"), req.get("request_id"), now + int(hold_s * 1000))

        decision["value"] = value
        decision["note"] = note
        if self.state.get(key) == value:
            decision["outcome"] = "unchanged"
        else:
            decision["previous_value"] = self.state.get(key)
            self.state[key] = value
            decision["outcome"] = "executed"
        return decision

    def active_holds(self, now: int | None = None) -> dict:
        now = now if now is not None else now_ms()
        return {
            k: {"priority": h.priority, "source": h.source, "remaining_s": round((h.until_ms - now) / 1000)}
            for k, h in self.holds.items() if h.until_ms > now
        }


def make_request(source: str, priority: str, device: str, action: str, value, reason: str,
                 hold_s: float | None = None) -> dict:
    """智能体构造操作请求的统一入口。hold_s 可选，用来缩短占用时长。"""
    req = {
        "request_id": uuid.uuid4().hex[:12],
        "source": source,
        "priority": priority,
        "device": device,
        "action": action,
        "value": value,
        "reason": reason,
        "ts": now_ms(),
    }
    if hold_s is not None:
        req["hold_s"] = hold_s
    return req


def main():
    setup_logging()
    node = AgentNode("arbiter")
    arb = Arbiter()

    def publish_state():
        node.publish(P.DEVICE_STATE, {"state": arb.state, "holds": arb.active_holds(), "ts": now_ms()}, retain=True)

    @node.on(P.CMD_REQUEST_ALL)
    def on_request(topic, req):
        decision = arb.decide(req)
        node.publish(P.DECISION, decision)
        if decision["outcome"] == "executed":
            node.publish(P.CMD_EXEC.format(device=decision["device"]), {
                "device": decision["device"],
                "action": decision["action"],
                "value": decision["value"],
                "source": decision["source"],
                "decision_id": decision["decision_id"],
            }, qos=1)
        publish_state()

    @node.on(P.SIM_RESET)
    def on_sim_reset(topic, payload):
        arb.holds.clear()
        publish_state()

    node.every(1.0, publish_state)
    publish_state()
    node.run()


if __name__ == "__main__":
    main()
