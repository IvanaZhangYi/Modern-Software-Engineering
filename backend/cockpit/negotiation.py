"""每轮三个阶段：提案、参与方反提案、候选值确认。只交换数据，不传递设备执行权限。"""
import math

from . import protocol as P
from .bus import now_ms
from .coordination import MAX_ATTEMPTS, interval, number


def within(req, value, field="concession"):
    spec = P.DEVICES[req["device"]][req["action"]]
    if not isinstance(spec, tuple):
        return type(value) is type(req["value"]) and value == req["value"]
    lo, hi = interval(req, spec, field)
    return number(value) and lo <= value <= hi and (not isinstance(spec[0], int) or type(value) is int)


def trace(node, session, sender, kind, step, detail, **extra):
    node.publish(P.NEG_TRACE, dict(negotiation_id=session["negotiation_id"],
                                  plan_id=session["plan_id"], setting=session["setting"],
                                  attempt=session.get("attempt", 1), retry_of=session.get("retry_of"),
                                  sender=sender, type=kind, round=step, detail=detail, **extra))


def participant(req):
    # 中控屏直接指定数值，由乘客进程代为核验，原始请求仍归属于 hmi。
    return "passenger" if req["source"] == "hmi" else req["source"]


def participate(node, name):
    """每个进程只为自己的请求回复。下一轮根据最新传感器与设备状态再次核验。"""
    state = {}
    offers = {}

    @node.on(P.DEVICE_STATE)
    def devices(topic, msg):
        state["fan"] = (None if "hvac.fan" in msg.get("uncertain", [])
                        else msg.get("state", {}).get("hvac.fan"))

    @node.on(P.SENSOR.format(name="co2"))
    def air(topic, msg):
        state["co2"] = msg.get("value")

    @node.on(P.DRIVER_STATE)
    def driver(topic, msg):
        state["level"] = msg.get("level")

    @node.on(P.SIM_RESET)
    def reset(topic, msg):
        offers.clear()
        state.clear()

    def limits(r, attempt, voting=False):
        spec = P.DEVICES[r["device"]][r["action"]]
        if not isinstance(spec, tuple):
            return [r["value"], r["value"]], "保留明确操作"
        lo, hi = interval(r, spec, "concession")
        # 按轮释放预授权让步空间，硬约束始终在让步之后复核。
        if "concession" in r and attempt < MAX_ATTEMPTS:
            if (name == "passenger" and r["action"] == "brightness" and r.get("simulate_revision")
                    and attempt == 1 and not voting):
                return [lo, hi], "仿真初始意愿，投票前乘客将收紧要求"
            a, b = interval(r, spec, "acceptable")
            fraction = (attempt - 1) / (MAX_ATTEMPTS - 1)
            lo, hi = max(lo, a - (a-lo)*fraction), min(hi, b + (hi-b)*fraction)
            if isinstance(spec[0], int):
                lo, hi = math.ceil(lo), math.floor(hi)
        if name == "driver_monitor" and r["action"] == "brightness":
            if (state.get("fan") or 0) < 4 or state.get("level") == "asleep":
                lo = max(lo, 70)
                return [lo, hi], "送风不足或闭眼，保留较高亮度下限"
            return [lo, hi], "已确认风量至少 4 档，可接受较低亮度"
        if name == "environment" and r["action"] == "fan" and (state.get("co2") or 0) > 1000:
            lo = max(lo, 4)
            return [lo, hi], "空气质量较差，要求至少 4 档"
        return [lo, hi], "保留明确设定" if lo == hi else "按当前需求提供可让步范围"

    @node.on(P.NEG_CFP)
    def counter(topic, msg):
        sid = msg["negotiation_id"]
        now = now_ms()
        for old, (deadline, _, _, _) in list(offers.items()):
            if deadline <= now:
                offers.pop(old)
        if sid in offers or msg["round"] != 2 or not now < msg["expires_ms"] <= now + P.NEGOTIATION_BUDGET_MS:
            return
        mine = [r for r in msg["requests"] if participant(r) == name]
        if not mine:
            return
        # 仅改变本轮放宽幅度，真实会话轮次、截止时间和硬约束不变。
        gradual = msg.get("progressive") and msg.get("full_range") is not True
        attempt = msg.get("attempt", 1) if gradual else MAX_ATTEMPTS
        bounds, reasons = {}, []
        for r in mine:
            bound, reason = limits(r, attempt)
            bounds[r["request_id"]] = bound
            reasons.append(reason)
        offers[sid] = (msg["expires_ms"], mine, bounds, attempt)
        node.publish(P.NEG_COUNTER, dict(negotiation_id=sid, sender=name, round=2,
                                         bounds=bounds, reason="，".join(dict.fromkeys(reasons))), qos=1)

    @node.on(P.NEG_CANDIDATE)
    def vote(topic, msg):
        sid = msg["negotiation_id"]
        if sid not in offers or msg["round"] != 3:
            return
        deadline, mine, bounds, attempt = offers.pop(sid)
        if now_ms() >= deadline:
            return
        v = msg["value"]
        accept, reason = True, ""
        for r in mine:
            lo, hi = bounds[r["request_id"]]
            (new_lo, new_hi), detail = limits(r, attempt, voting=True)
            if not within(r, v) or not lo <= v <= hi or not new_lo <= v <= new_hi:
                accept = False
                reason = f"乘客更新亮度上限为 {new_hi}%（仿真）" if r.get("simulate_revision") else detail
        node.publish(P.NEG_VOTE, dict(negotiation_id=sid, sender=name, round=3,
                                      value=v, accept=accept, reason=reason), qos=1)

    @node.on(P.NEG_CANCEL)
    @node.on(P.NEG_RESULT)
    def forget(topic, msg):
        offers.pop(msg.get("negotiation_id"), None)
