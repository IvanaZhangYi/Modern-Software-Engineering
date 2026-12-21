"""使用隔离的本机 MQTT 代理和五个真实智能体进程验证协商及助手。"""
import json

from e2e_notice_local import P, isolated, until


def run():
    events = []

    def messages(topic):
        return [d for t, d in events if t == topic]

    with isolated(events) as client:
        client.publish(P.AGENT_ASK, json.dumps({"text": "音量调到八"}), qos=1)
        until(lambda: any(d["source"] == "assistant" and d["outcome"] == "executed"
                          and d["value"] == 8 for d in messages(P.DECISION)))
        until(lambda: any(d["type"] == "final" for d in messages(P.AGENT_TRACE)))
        print("PASS 独立智能助手执行与回执")
        client.publish(P.SIM_CONTROL, json.dumps({"scenario": "negotiation"}), qos=1)

        def light():
            return [d for d in messages(P.NEG_TRACE) if d["setting"] == "cabin_light.brightness"]

        until(lambda: any(d["type"] == "SUBMIT" for d in light()))
        submit = next(d for d in light() if d["type"] == "SUBMIT")
        session = [d for d in light() if d["negotiation_id"] == submit["negotiation_id"]]
        for step in ("PROPOSE", "COUNTER_PROPOSE", "ACCEPT"):
            assert {d["sender"] for d in session if d["type"] == step} == {
                "driver_monitor", "environment", "passenger"}
        assert 60 <= submit["value"] <= 70
        until(lambda: any(d.get("plan_id") == submit["plan_id"] and d["device"] == "cabin_light"
                          and d["outcome"] == "executed" and d["value"] == submit["value"]
                          for d in messages(P.DECISION)))
        print("PASS 三方协商与执行", submit["value"], submit["elapsed_ms"], "ms")

        for scenario, setting, scene, outcome in [
            ("neg_retry", "cabin_light.brightness", "fatigue", "SUBMIT"),
            ("neg_rest", "cabin_light.brightness", "rest", "SUBMIT"),
            ("neg_air", "hvac.fan", "air", "SUBMIT"),
            ("neg_conflict", "cabin_light.brightness", "fatigue", "FALLBACK"),
        ]:
            offset = len(messages(P.NEG_TRACE))
            client.publish(P.SIM_CONTROL, json.dumps({"scenario": scenario, "light_target": 75}), qos=1)

            def result():
                rows = messages(P.NEG_TRACE)[offset:]
                ids = {m["negotiation_id"] for m in rows if m["type"] == "PROPOSE"
                       and m["sender"] == "passenger" and m["setting"] == setting and m["scene"] == scene}
                return next((m for m in rows if m["negotiation_id"] in ids and m["type"] == outcome), None)

            until(result)
            final = result()
            if scenario == "neg_retry":
                chain = [m for m in light() if m["plan_id"] == final["plan_id"]]
                assert [m["attempt"] for m in chain if m["type"] == "RETRY"] == [1, 2], chain
                assert any(m["type"] == "REJECT" and m["sender"] == "passenger" for m in chain)
                assert [next(iter(m["bounds"].values()))[1] for m in chain
                        if m["type"] == "COUNTER_PROPOSE" and m["sender"] == "passenger"] == [70, 55, 70]
                assert final["attempt"] == 3 and final["elapsed_ms"] <= 500
            if outcome == "FALLBACK":
                assert final["value"] == 75
                assert final["fallback_reason"] == "各方没有共同范围"
            until(lambda: any(d.get("plan_id") == final["plan_id"] and d.get("stage")
                              and d["device"] + "." + d["action"] == setting
                              and d["outcome"] in ("executed", "unchanged") and d["value"] == final["value"]
                              for d in messages(P.DECISION)))
            print("PASS", scenario, final["value"], final.get("fallback_reason"))


if __name__ == "__main__":
    run()
