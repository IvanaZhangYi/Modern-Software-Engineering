"""非阻塞提案收集、加权优化与最终仲裁入口。"""
import math
import time
import uuid
from collections import defaultdict

from . import protocol as P
from .bus import now_ms

WINDOW = 0.100
BUDGET = 0.300
MAX_BATCH = 64
MAX_ATTEMPTS = 3
RETRY_RESERVE_MS = 50
# 驾驶状态、乘客需求、环境、历史偏好
WEIGHTS = {
    "normal": (.20, .35, .25, .20),
    "fatigue": (.55, .15, .20, .10),
    "air": (.20, .15, .55, .10),
    "rest": (.20, .45, .20, .15),
}


def number(x):
    return type(x) in (int, float) and -math.inf < x < math.inf


def interval(req, spec, field):
    v = req["value"]
    bounds = req.get(field, req.get("acceptable"))
    if (isinstance(bounds, (tuple, list)) and len(bounds) == 2 and all(map(number, bounds))
            and spec[0] <= bounds[0] <= v <= bounds[1] <= spec[1]):
        return bounds
    return v, v


def target_role(r):
    if r["priority"] == "driver_state":
        return 0
    return 1 if r["priority"] == "passenger_explicit" or r["source"] == "passenger" else 2


def negotiate(group, weights, preference, current):
    """先求交集，再尝试预授权让步。离散设置保留精确值，平局优先减少调整。"""
    first = group[0]
    spec = P.DEVICES[first["device"]][first["action"]]
    ideal = first["value"]
    if all(r["value"] == ideal for r in group):
        return ideal, "一致"
    if not isinstance(spec, tuple):
        return ideal, "固定优先级"
    for field, stage in (("acceptable", "范围协商"), ("concession", "让步协商")):
        ranges = [interval(r, spec, field) for r in group]
        lo, hi = max(a for a, _ in ranges), min(b for _, b in ranges)
        if lo > hi:
            continue
        # 最小化各目标的加权平方偏差。每类目标共享一份权重。
        targets = defaultdict(list)
        for r in group:
            targets[target_role(r)].append(r["value"])
        if number(preference) and spec[0] <= preference <= spec[1]:
            targets[3].append(preference)
        center = sum(weights[k] * sum(v) / len(v) for k, v in targets.items()) / sum(
            weights[k] for k in targets)
        center = min(hi, max(lo, center))
        if isinstance(spec[0], int):
            candidates = [v for v in (math.floor(center), math.ceil(center)) if lo <= v <= hi]
            if not candidates:
                continue
            center = min(candidates, key=lambda v: (abs(v - center), abs(v - current)))
        elif lo != hi:
            center = min(hi, max(lo, round(center, 1)))
        return center, stage
    return ideal, "固定优先级"


class Coordinator:
    def __init__(self, node, arb, dispatch, finish, distributed=False):
        self.node, self.arb = node, arb
        self.dispatch, self.finish, self.clock = dispatch, finish, time.monotonic
        self.queue = {}
        self.distributed = distributed
        self.retry_enabled = True
        self.fan_confirmed = lambda: True
        self.sessions = {}
        self.critical = False
        if distributed:
            node.on(P.NEG_RESULT)(self.result)
            node.on(P.SAFETY_ALERT)(self.alert)
        self.context = {}
        self.preferences = {}
        node.on(P.DRIVER_STATE)(self.observe)
        node.on(P.PASSENGER_STATE)(self.observe)
        node.on(P.SENSOR.format(name="co2"))(self.observe)
        node.on(P.PREFERENCE)(self.observe)
        node.every(WINDOW / 4, self.tick)

    def observe(self, topic, msg):
        if topic == P.PREFERENCE:
            prefs = msg.get("preferences")
            self.preferences = prefs if isinstance(prefs, dict) else {}
            return
        if topic == P.DRIVER_STATE:
            key, active = "fatigue", msg.get("level") in P.FATIGUE_LEVELS
        elif topic == P.PASSENGER_STATE:
            if "resting" not in msg:
                return
            key, active = "rest", msg.get("resting") is True
        else:
            key, active = "air", number(msg.get("value")) and msg["value"] > 1000
        self.context[key] = self.clock() + (60 if key == "rest" else 6) if active else 0

    def reset(self):
        for sid in list(self.sessions):
            self.cancel(sid, "场景重置")
        self.critical = False
        self.context.clear()
        for r in self.queue.values():
            self.finish(self.arb.prepare(r), "rejected", "场景已重置")
        self.queue.clear()

    def receive(self, topic, req):
        if req.get("priority") == "safety":
            self.dispatch(req)
            if self.distributed and req.get("source") == "safety" and req.get("value") is not False:
                self.interrupt()
            return
        d = self.arb.prepare(req)
        if d["outcome"] == "rejected":
            return self.finish(d, "rejected")
        if self.critical:
            return self.finish(d, "rejected", "紧急安全抢占")
        if any(req["request_id"] == r["request_id"] for s in self.sessions.values() for r in s["requests"]):
            return
        self.tick()
        if not self.queue:
            self.start = self.clock()
        self.queue.setdefault(req["request_id"], req)
        if len(self.queue) >= MAX_BATCH:
            self.flush(force=True)

    def alert(self, topic, msg):
        self.critical = msg.get("level") == "critical" or bool(msg.get("last_critical"))
        if self.critical:
            self.interrupt()

    def interrupt(self):
        for req in self.queue.values():
            self.finish(self.arb.prepare(req), "rejected", "紧急安全抢占")
        self.queue.clear()
        for sid in list(self.sessions):
            self.cancel(sid, "紧急安全抢占")

    def cancel(self, sid, reason):
        from .negotiation import trace
        session = self.sessions.pop(sid)
        self.node.publish(P.NEG_CANCEL, dict(negotiation_id=sid, reason=reason), qos=1)
        trace(self.node, session, "arbiter", "CANCEL", 3, reason)
        for req in session["requests"]:
            self.finish(self.arb.prepare(req), "rejected", reason)

    def tick(self):
        for sid, session in list(self.sessions.items()):
            if self.clock() >= session["deadline"]:
                self.result(None, dict(negotiation_id=sid, reason="超时回退"))
        if self.queue and self.clock() - self.start >= WINDOW:
            self.flush()

    def flush(self, force=False):
        groups = defaultdict(list)
        for r in self.queue.values():
            # 收集期间可能发生安全抢占、占用变化或请求过期。
            d = self.arb.prepare(r)
            if d["outcome"] == "rejected":
                self.finish(d, "rejected")
                continue
            key = P.setting_key(r["device"], r["action"])
            groups[key].append(dict(r, value=d["value"], original=r["value"]))
        self.queue.clear()
        if not groups:
            return
        now = self.clock()
        scene = next((k for k in ("fatigue", "air", "rest") if self.context.get(k, 0) > now), "normal")
        weights = WEIGHTS[scene]
        plan = uuid.uuid4().hex[:12]
        actions = []
        for key, group in groups.items():
            # 优先级、发送时间相同时后收到的请求优先。
            group.reverse()
            group.sort(key=lambda r: (P.PRIORITY[r["priority"]], r.get("ts", 0)), reverse=True)
            pref_key = {"hvac.set_temp": "target_temp", "hvac.set_temp_passenger": "target_temp_passenger"}
            pref = self.preferences.get(pref_key.get(key))
            for sid, previous in list(self.sessions.items()):
                if previous["setting"] == key:
                    if P.PRIORITY[group[0]["priority"]] < P.PRIORITY[previous["requests"][0]["priority"]]:
                        for r in group:
                            self.finish(self.arb.prepare(r), "rejected", "更高优先级请求正在协商")
                        break
                    self.cancel(sid, "由新请求替代")
            else:
                value, stage = group[0]["value"], "单项"
                if len(group) > 1:
                    if force or self.clock() - self.start >= BUDGET:
                        stage = "容量回退" if force else "超时回退"
                    elif self.distributed and len({r["source"] for r in group}) > 1:
                        self.begin(plan, key, scene, group, pref)
                        continue
                    else:
                        value, stage = negotiate(group, weights, pref, self.arb.state[key])
                actions.append(self.apply(plan, key, group, value, stage))
        if actions:
            self.publish(plan, scene, actions, self.start)

    def publish(self, plan, scene, actions, start):
        self.node.publish(P.JOINT_PLAN, dict(plan_id=plan, scene=scene, weights=WEIGHTS[scene],
                                             actions=actions, elapsed_ms=round((self.clock() - start)*1000)))

    def begin(self, plan, key, scene, group, pref, *, previous=None, full_range=False):
        from .negotiation import trace
        sid = uuid.uuid4().hex[:16]
        start = previous["start"] if previous else self.start
        deadline = start + P.NEGOTIATION_BUDGET_MS / 1000
        session = dict(attempt=previous["attempt"] + 1 if previous else 1,
                       progressive=self.retry_enabled, full_range=full_range,
                       negotiation_id=sid, plan_id=plan, setting=key, scene=scene,
                       requests=group, preference=pref, current=self.arb.state[key],
                       expires_ms=now_ms()+int((deadline-self.clock())*1000))
        if previous:
            session["retry_of"] = previous["negotiation_id"]
            session["expires_ms"] = min(session["expires_ms"], previous["expires_ms"])
        self.sessions[sid] = dict(session, deadline=deadline, start=start)
        for r in group:
            trace(self.node, session, r["source"], "PROPOSE", 1, r.get("reason", ""),
                  value=r["value"], request_id=r["request_id"], scene=scene, weights=WEIGHTS[scene])
        self.node.publish(P.NEG_START, session, qos=1)

    def result(self, topic, msg):
        from .negotiation import trace, within
        sid = msg.get("negotiation_id")
        s = self.sessions.pop(sid, None)
        if not s:
            return
        group = s["requests"]
        value = msg.get("value")
        reason = None
        if self.clock() >= s["deadline"]:
            reason = "超过协商总时限"
        elif msg.get("approved") is not True:
            reason = msg.get("reason") or "未获得各方确认"
        elif not all(within(r, value) for r in group):
            reason = "候选值超出原提案授权范围"
        rejected = next((d for d in map(self.arb.prepare, group) if d["outcome"] == "rejected"), None)
        valid = rejected is None
        # 仅接受参与方明确拒绝或尚有让步空间的无交集结果。旧版无来源刷新最多一次。
        from .negotiation import participant
        who = msg.get("rejected_by")
        refusal = (who in [participant(r) for r in group] and all(within(r, value) for r in group))
        legacy = (who is None and s["attempt"] == 1 and s["setting"] == "cabin_light.brightness"
                  and group[0]["source"] == "driver_monitor" and number(value) and value < 70
                  and all(within(r, 70) for r in group))
        if (self.retry_enabled and valid and not self.critical and s["attempt"] < MAX_ATTEMPTS
                and msg.get("approved") is False and msg.get("refresh") is True
                and (refusal or legacy or msg.get("expand") is True)
                and self.clock() < s["deadline"] - RETRY_RESERVE_MS / 1000
                and now_ms() < s["expires_ms"] - RETRY_RESERVE_MS):
            trace(self.node, s, "arbiter", "RETRY", 3, reason + "，重新征询各方")
            # 仅亮度首轮无交集、最大授权仍相交时提前放宽。保留末轮复核状态变化。
            full_range = (s["setting"] == "cabin_light.brightness" and s["attempt"] == 1
                          and msg.get("expand") is True and who is None)
            return self.begin(s["plan_id"], s["setting"], s["scene"], group, s["preference"],
                              previous=s, full_range=full_range)
        if not valid:
            reason = "仲裁复核未通过 · " + (rejected.get("note") or "原请求已失效")
        if (not reason and s["setting"] == "cabin_light.brightness"
                and group[0]["source"] == "driver_monitor" and number(value) and value < 70):
            if any(x["setting"] == "hvac.fan" for x in self.sessions.values()):
                reason = "风量仍在协商，暂不采用低于 70% 的亮度"
            elif not self.fan_confirmed():
                reason = "风量尚未确认，暂不采用低于 70% 的亮度"
            elif self.arb.state["hvac.fan"] < 4:
                reason = "已确认风量不足 4 档，亮度下限为 70%"
        approved = reason is None
        stage = "实时协商" if approved else "固定优先级回退"
        if not approved:
            value = group[0]["value"]
            self.node.publish(P.NEG_CANCEL, dict(negotiation_id=sid), qos=1)
        action = self.apply(s["plan_id"], s["setting"], group, value, stage)
        action["negotiation_id"] = sid
        if reason:
            action["fallback_reason"] = reason
        self.publish(s["plan_id"], s["scene"], [action], s["start"])
        trace(self.node, s, "arbiter", "SUBMIT" if approved else "FALLBACK", 3,
              stage, value=value, fallback_reason=reason, elapsed_ms=round((self.clock()-s["start"])*1000))

    def apply(self, plan, key, group, value, stage):
        head = group[0]
        # 精确用户指令已满足驾驶员约束时，无需借用驾驶员权限。
        combined = stage in ("实时协商", "范围协商", "让步协商", "一致")
        if combined and head["priority"] == "driver_state":
            head = next((r for r in group if r["priority"] == "passenger_explicit"
                         and r["value"] == value), head)
        merged = []
        for r in group:
            if r is head:
                continue
            d = self.arb.prepare(r)
            d.update(plan_id=plan, requested_value=r["original"])
            if combined:
                merged.append(d)
            else:
                d["blocked_by"] = {k: head[k] for k in ("source", "priority", "request_id")}
                self.finish(d, "rejected", stage + "，同一设置项由更高优先级或更新请求控制")
        self.dispatch(dict(head, value=value), plan, stage, merged)
        return dict(setting=key, priority=head["priority"], source=head["source"],
                    value=value, stage=stage, request_ids=[r["request_id"] for r in group])
