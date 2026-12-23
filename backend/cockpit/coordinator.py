"""独立的协商进程。仲裁器持有原始请求与总时限，本进程只返回各方同意的候选值。"""
from . import protocol as P
from .bus import AgentNode, now_ms, setup_logging
from .coordination import WEIGHTS, interval, negotiate, number, target_role
from .negotiation import participant, trace, within

ROUND_MS = 150


def compare_candidates(group, scene, preference, current, lo, hi, *, protect=True):
    """以同一反提案交集比较两套权重，保护情境目标的平均绝对偏差。"""
    def solve(context):
        value, _ = negotiate(group, WEIGHTS[context], preference, current)
        return max(lo, min(hi, value)) if number(value) else value

    dynamic = solve(scene)
    if not protect or not number(dynamic):
        return dynamic, None
    fixed = dynamic if scene == "normal" else solve("normal")
    role = {"fatigue": 0, "rest": 1, "air": 2}.get(scene)
    targets = [r["value"] for r in group if target_role(r) == role]

    def error(x):
        return sum(abs(x - t) for t in targets) / len(targets) if targets else None

    before, after = error(fixed), error(dynamic)
    if role is None:
        policy = "normal"
    elif not targets:
        policy = "absent"
    elif after > before + 1e-9:
        policy = "protected"
    else:
        policy = "dynamic"
    value = dynamic if policy == "dynamic" else fixed
    return value, dict(fixed=fixed, dynamic=dynamic, role=role, policy=policy,
                       fixed_error=before, dynamic_error=after, weights=WEIGHTS[
                           scene if policy == "dynamic" else "normal"])


def register_handlers(node, *, protect=True):
    active = {}

    def end(s, reason, approved=False, *, rejected_by=None, expand=False):
        sid = s["negotiation_id"]
        active.pop(sid, None)
        node.publish(P.NEG_RESULT, dict(negotiation_id=sid, approved=approved,
                                        value=s.get("value"), reason=reason, rejected_by=rejected_by,
                                        expand=expand, refresh=bool(rejected_by or expand)), qos=1)
        trace(node, s, "coordinator", "INFORM", s["round"], reason)

    def expired(s):
        if now_ms() >= min(s["expires_ms"], s["due"]):
            end(s, "协商超时")
            return True
        return False

    def tick():
        for s in list(active.values()):
            expired(s)

    @node.on(P.NEG_START)
    def start(topic, msg):
        sid = msg["negotiation_id"]
        if sid in active or not now_ms() < msg["expires_ms"] <= now_ms() + P.NEGOTIATION_BUDGET_MS:
            return
        members = {participant(r) for r in msg["requests"]}
        s = dict(msg, members=members, counters={}, voters=set(), round=2, due=now_ms()+ROUND_MS)
        active[sid] = s
        trace(node, s, "coordinator", "CFP", 2, "征集各方可接受范围")
        node.publish(P.NEG_CFP, dict(msg, round=2), qos=1)

    @node.on(P.NEG_COUNTER)
    def counter(topic, msg):
        s = active.get(msg.get("negotiation_id"))
        who = msg.get("sender")
        if not s or s["round"] != 2 or msg.get("round") != 2 or expired(s):
            return
        if who not in s["members"] or who in s["counters"]:
            return
        bounds = msg.get("bounds", {})
        for r in s["requests"]:
            if participant(r) != who:
                continue
            pair = bounds.get(r["request_id"])
            if (not isinstance(pair, list) or len(pair) != 2 or not all(within(r, x) for x in pair)
                    or pair[0] > pair[1]):
                return end(s, "反提案超出授权范围")
        s["counters"][who] = bounds
        trace(node, s, who, "COUNTER_PROPOSE", 2, msg.get("reason", ""), bounds=bounds)
        if s["counters"].keys() != s["members"]:
            return
        group = s["requests"]
        limits = [s["counters"][participant(r)][r["request_id"]] for r in group]
        lo, hi = max(a for a, _ in limits), min(b for _, b in limits)
        if lo > hi:
            # 只有原授权范围存在交集时才值得继续让步。
            full = [interval(r, P.DEVICES[r["device"]][r["action"]], "concession") for r in group]
            expand = (any("concession" in r for r in group)
                      and max(a for a, _ in full) <= min(b for _, b in full))
            return end(s, "各方没有共同范围", expand=expand)
        value, comparison = compare_candidates(
            group, s["scene"], s["preference"], s["current"], lo, hi, protect=protect)
        if not all(within(r, value) for r in group):
            return end(s, "候选值不符合原提案")
        s.update(round=3, value=value, due=now_ms()+ROUND_MS)
        trace(node, s, "coordinator", "CANDIDATE", 3, "请求确认候选值", value=value, comparison=comparison)
        node.publish(P.NEG_CANDIDATE, dict(negotiation_id=s["negotiation_id"], round=3, value=value), qos=1)

    @node.on(P.NEG_VOTE)
    def vote(topic, msg):
        s = active.get(msg.get("negotiation_id"))
        who = msg.get("sender")
        if not s or s["round"] != 3 or msg.get("round") != 3 or expired(s):
            return
        if who not in s["members"] or who in s["voters"] or msg.get("value") != s["value"]:
            return
        if type(msg.get("accept")) is not bool:
            return
        yes = msg["accept"]
        trace(node, s, who, "ACCEPT" if yes else "REJECT", 3, "同意" if yes else msg.get("reason") or "当前约束已变化")
        if not yes:
            return end(s, "参与方拒绝候选值", rejected_by=who)
        s["voters"].add(who)
        if s["voters"] == s["members"]:
            end(s, "全部参与方确认", True)

    @node.on(P.NEG_CANCEL)
    def cancel(topic, msg):
        active.pop(msg.get("negotiation_id"), None)

    @node.on(P.SIM_RESET)
    def reset(topic, msg):
        active.clear()

    node.every(.05, tick)


def main():
    setup_logging()
    node = AgentNode("coordinator")
    register_handlers(node)
    node.run()


if __name__ == "__main__":
    main()
