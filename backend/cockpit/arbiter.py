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

import math
import os
import uuid
from dataclasses import dataclass

from . import protocol as P
from .coordination import Coordinator, number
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
        return (value, "") if isinstance(value, str) and value in spec else (None, f"取值必须是 {sorted(spec)}")
    lo, hi = spec
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "需要数值"
    if isinstance(value, float) and not math.isfinite(value):
        return None, "需要有限数值"
    clamped = min(max(value, lo), hi)
    if isinstance(lo, int) and isinstance(hi, int):
        clamped = int(round(clamped))
    return clamped, ("" if clamped == value else f"已截断到 {clamped}")


validate_value = _validate_value  # 供云端大模型结果校验复用


def effective_hold(priority: str, hold_s=None) -> float:
    """实际占用秒数 = min(请求的 hold_s, 该优先级默认值)；hold_s 缺省或不合法时用默认值。"""
    default = P.HOLD_SECONDS[priority]
    if isinstance(hold_s, bool) or not isinstance(hold_s, (int, float)) or not 0 <= hold_s < math.inf:
        return default
    return min(hold_s, default)


class Arbiter:
    """纯逻辑，不依赖 MQTT，方便单元测试。"""

    def __init__(self, request_ttl_ms: int = 5000):
        self.fatigue_active = False
        self.state = dict(P.DEFAULT_DEVICE_STATE)
        self.holds: dict[str, Hold] = {}
        self.request_ttl_ms = request_ttl_ms

    def decide(self, req: dict, now: int | None = None) -> dict:
        """仅供离线仿真实验使用，假定执行同步成功。"""
        d = self.prepare(req, now)
        if d["outcome"] == "pending":
            d["outcome"] = "executed"
        if d["outcome"] in ("executed", "unchanged"):
            self.commit(d)
        return d

    def prepare(self, req: dict, now: int | None = None, force=False) -> dict:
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

        if (not isinstance(device, str) or not isinstance(action, str)
                or device not in P.DEVICES or action not in P.DEVICES[device]):
            decision["note"] = f"未知设备或动作 {device}.{action}"
            return decision
        if not isinstance(priority, str) or priority not in P.PRIORITY:
            decision["note"] = f"未知优先级 {priority}"
            return decision
        if (priority == "safety" and req.get("source") != "safety") or (
                device == "seatbelt" and priority != "safety"):
            decision["note"] = "安全通道仅供安全智能体使用"
            return decision
        if not isinstance(req.get("source"), str) or not req["source"]:
            decision["note"] = "缺少请求来源"
            return decision
        if not number(req.get("ts", now)) or now - req.get("ts", now) > self.request_ttl_ms:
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
        release = (not self.fatigue_active and hold and hold.source in ("environment", "driver_monitor")
                   and req.get("source") == "environment"
                   and hold.priority == "driver_state" and priority == "comfort_auto")
        if hold and not release and P.PRIORITY[priority] < P.PRIORITY[hold.priority]:
            decision["blocked_by"] = {"source": hold.source, "priority": hold.priority, "request_id": hold.request_id}
            decision["note"] = f"被 {hold.source}（{hold.priority}）占用，剩余 {(hold.until_ms - now) / 1000:.0f} 秒"
            return decision

        if hold and hold.source != req.get("source"):
            decision["overrides"] = {"source": hold.source, "priority": hold.priority, "request_id": hold.request_id}
        hold_s = effective_hold(priority, req.get("hold_s"))
        decision["hold_s"] = hold_s
        decision["value"] = value
        decision["note"] = note
        if not force and self.state.get(key) == value:
            decision["outcome"] = "unchanged"
        else:
            decision["previous_value"] = self.state.get(key)
            decision["outcome"] = "pending"
        return decision

    def commit(self, d):
        key = P.setting_key(d["device"], d["action"])
        self.state[key] = d["value"]
        if d["hold_s"] == 0:
            self.holds.pop(key, None)
        else:
            self.holds[key] = Hold(d["priority"], d["source"], d["request_id"],
                                   d["ts"] + int(d["hold_s"] * 1000))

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


ACK_TIMEOUT_MS = 1000


def register_handlers(node, *, joint=True, distributed=False):
    arb = Arbiter()
    pending = {}  # 每个设置项只接受最新下发指令的回执
    uncertain = set()
    last_update = {}
    followers = {}

    def publish_state():
        node.publish(P.DEVICE_STATE, {"state": arb.state.copy(), "holds": arb.active_holds(),
                                      "uncertain": sorted(uncertain)}, retain=True)

    def finish(d, outcome, note=""):
        d.update(outcome=outcome, ts=now_ms())
        if outcome != "rejected":
            last_update[P.setting_key(d["device"], d["action"])] = d["ts"]
        if note:
            d["note"] = note
        if outcome in ("executed", "unchanged"):
            arb.commit(d)
        node.publish(P.DECISION, d, qos=1)
        # 合并请求共享实际回执，但不重复占用、学习偏好或计作设备动作。
        for other in followers.pop(d["decision_id"], []):
            success = outcome in ("executed", "unchanged")
            other.update(outcome="merged" if success else outcome, ts=d["ts"], hold_s=0,
                         value=d["value"] if success else None, parent_decision_id=d["decision_id"],
                         note="联合方案已确认" if success else d["note"])
            node.publish(P.DECISION, other, qos=1)
        publish_state()

    def dispatch(req, plan=None, stage=None, merged=None):
        key = P.setting_key(req.get("device"), req.get("action"))
        old = pending.get(key)
        d = arb.prepare(req, force=old is not None or key in uncertain)
        if plan:
            d.update(plan_id=plan, requested_value=req["original"], stage=stage)
            if stage == "单项" and req["original"] != req["value"]:
                d["note"] = f"已截断到 {d['value']}"
            if stage != "单项" and d["outcome"] != "rejected":
                d["note"] = f"{stage}，方案值 {d['value']}"
            if merged:
                followers[d["decision_id"]] = merged
        if d["outcome"] != "pending":
            return finish(d, d["outcome"])
        if old:
            if P.PRIORITY[d["priority"]] < P.PRIORITY[old["priority"]]:
                d["blocked_by"] = {k: old[k] for k in ("source", "priority", "request_id")}
                return finish(d, "rejected", "高优先级指令等待执行确认")
            if old["request_id"] == d["request_id"]:
                return
            uncertain.add(key)
            finish(old, "failed", "已被新指令替代，未确认执行")
        d["expires_ms"] = now_ms() + ACK_TIMEOUT_MS
        pending[key] = d
        cmd = {k: d[k] for k in ("device", "action", "value", "source", "decision_id", "expires_ms")}
        if plan:
            cmd["plan_id"] = plan
        node.publish(P.CMD_EXEC.format(device=d["device"]), cmd, qos=1)

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, msg):
        arb.fatigue_active = msg.get("level") in P.FATIGUE_LEVELS

    coordinator = Coordinator(node, arb, dispatch, finish, distributed) if joint else None

    if coordinator:
        coordinator.fan_confirmed = lambda: "hvac.fan" not in uncertain and "hvac.fan" not in pending

    @node.on(P.CMD_REQUEST_ALL)
    def on_request(topic, req):
        if not isinstance(req, dict):
            return
        if not isinstance(req.get("request_id"), str) or not req["request_id"]:
            req = dict(req, request_id=uuid.uuid4().hex[:12])
        if "ts" not in req:
            req = dict(req, ts=now_ms())
        if any(d["request_id"] == req["request_id"] for d in pending.values()):
            return
        if coordinator:
            coordinator.receive(topic, req)
        else:
            dispatch(req)

    def timeout(key):
        uncertain.add(key)
        finish(pending.pop(key), "timeout", "执行器未按时回报，状态待核实")

    @node.on(P.EXEC_ACK)
    def on_ack(topic, ack):
        key = P.setting_key(ack.get("device"), ack.get("action"))
        d = pending.get(key)
        if not d or d["decision_id"] != ack.get("decision_id"):
            return
        if now_ms() >= d["expires_ms"]:
            return timeout(key)
        del pending[key]
        value = ack.get("value")
        if (ack.get("ok") is not True or value != d["value"]
                or isinstance(value, bool) != isinstance(d["value"], bool)):
            uncertain.add(key)
            return finish(d, "failed", "执行器报告失败或实际值不符")
        uncertain.discard(key)
        finish(d, "executed")

    def expire():
        for key, d in list(pending.items()):
            if now_ms() >= d["expires_ms"]:
                timeout(key)

    @node.on(P.EXEC_STATE)
    def on_readback(topic, payload):
        # 回读只能校准状态，不能代替指令回执或触发偏好学习。
        ts = payload.get("ts")
        if type(ts) not in (float, int) or not 0 <= now_ms() - ts <= 2000:
            return
        for key, value in payload.get("state", {}).items():
            if key in pending or key not in arb.state or ts <= last_update.get(key, 0):
                continue
            device, action = key.split(".")
            checked, note = validate_value(P.DEVICES[device][action], value)
            if checked is not None and not note:
                last_update[key] = ts
                arb.state[key] = checked
                uncertain.discard(key)

    @node.on(P.SIM_RESET)
    def on_sim_reset(topic, payload):
        if coordinator:
            coordinator.reset()
        arb.fatigue_active = False
        arb.holds.clear()
        publish_state()

    node.every(0.05, expire)
    node.every(1.0, publish_state)
    return arb


def main():
    setup_logging()
    node = AgentNode("arbiter")
    mode = os.environ.get("COCKPIT_ARBITRATION", "distributed")
    register_handlers(node, joint=mode != "fixed", distributed=mode == "distributed")
    node.run()


if __name__ == "__main__":
    main()
