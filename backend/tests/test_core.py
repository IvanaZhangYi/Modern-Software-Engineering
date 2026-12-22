from cockpit.agents.environment import EnvironmentPolicy
from cockpit.agents.passenger import parse
from cockpit.agents.safety import risk_level, ttc
from cockpit.arbiter import Arbiter


def req(source, priority, device, action, value, ts=1_000_000):
    return {"request_id": f"{source}-{value}", "source": source, "priority": priority,
            "device": device, "action": action, "value": value, "reason": "", "ts": ts}


def test_passenger_blocks_comfort_until_hold_expires():
    arb = Arbiter()
    t = 1_000_000
    d = arb.decide(req("passenger", "passenger_explicit", "hvac", "set_temp", 26), now=t)
    assert d["outcome"] == "executed" and arb.state["hvac.set_temp"] == 26

    d = arb.decide(req("environment", "comfort_auto", "hvac", "set_temp", 22, ts=t + 10_000), now=t + 10_000)
    assert d["outcome"] == "rejected" and d["blocked_by"]["source"] == "passenger"
    assert arb.state["hvac.set_temp"] == 26

    later = t + 121_000
    d = arb.decide(req("environment", "comfort_auto", "hvac", "set_temp", 22, ts=later), now=later)
    assert d["outcome"] == "executed"


def test_higher_priority_overrides_and_records_it():
    arb = Arbiter()
    t = 1_000_000
    arb.decide(req("passenger", "passenger_explicit", "hvac", "set_temp", 27), now=t)
    d = arb.decide(req("environment", "driver_state", "hvac", "set_temp", 22, ts=t + 1000), now=t + 1000)
    assert d["outcome"] == "executed" and d["overrides"]["source"] == "passenger"


def test_agent_can_release_its_own_hold():
    arb = Arbiter()
    t = 1_000_000
    arb.decide(req("environment", "driver_state", "hvac", "set_temp", 22), now=t)
    d = arb.decide(req("environment", "comfort_auto", "hvac", "set_temp", 24, ts=t + 5000), now=t + 5000)
    assert d["outcome"] == "executed"
    d = arb.decide(req("passenger", "passenger_explicit", "hvac", "set_temp", 26, ts=t + 6000), now=t + 6000)
    assert d["outcome"] == "executed"


def test_holds_are_per_setting():
    arb = Arbiter()
    t = 1_000_000
    arb.decide(req("passenger", "passenger_explicit", "hvac", "set_temp", 26), now=t)
    d = arb.decide(req("environment", "comfort_auto", "hvac", "air_mode", "fresh", ts=t), now=t)
    assert d["outcome"] == "executed"


def test_invalid_stale_clamped_unchanged():
    arb = Arbiter()
    t = 1_000_000
    assert arb.decide(req("x", "comfort_auto", "radio", "volume", 3), now=t)["outcome"] == "rejected"
    assert arb.decide(req("x", "urgent", "hvac", "fan", 3), now=t)["outcome"] == "rejected"
    assert arb.decide(req("x", "comfort_auto", "hvac", "fan", 3, ts=t - 60_000), now=t)["note"] == "请求已过期"
    d = arb.decide(req("x", "comfort_auto", "hvac", "set_temp", 40), now=t)
    assert d["outcome"] == "executed" and d["value"] == 30.0
    assert arb.decide(req("x", "comfort_auto", "hvac", "set_temp", 30.0), now=t)["outcome"] == "unchanged"
    assert arb.decide(req("x", "safety", "seatbelt", "pretension", 1), now=t)["outcome"] == "rejected"


def test_passenger_parser():
    state = {"hvac.set_temp": 24.0, "hvac.fan": 3}
    assert parse("空调调高两度", state)["actions"] == [("hvac", "set_temp", 26.0)]
    assert parse("温度调到二十二度", state)["actions"] == [("hvac", "set_temp", 22)]
    assert parse("调低1度", state)["actions"] == [("hvac", "set_temp", 23.0)]
    assert parse("有点冷", state)["intent"] == "feel_cold"
    assert parse("好热啊", state)["intent"] == "feel_hot"
    assert parse("风太大了", state)["actions"] == [("hvac", "fan", 1)]
    assert parse("打开座椅加热", state)["actions"] == [("seat_heater", "level", 2)]
    r = parse("有点闷，想安静一会儿", state)
    assert r["intent"] == "unknown" and r["needs_cloud"]


def test_ttc_and_inattentive_threshold():
    assert ttc(40, 10) == 4.0
    assert ttc(40, 0) == float("inf")
    for state, warn, critical in [("normal", 4.0, 3.0), ("distracted", 4.8, 3.6),
                                  ("tired", 4.8, 3.6), ("asleep", 4.8, 3.6)]:
        assert risk_level(warn + 0.01, state) == "none"
        assert risk_level(warn, state) == "warning"
        assert risk_level(critical + 0.01, state) == "warning"
        assert risk_level(critical, state) == "critical"


def test_environment_policy():
    p = EnvironmentPolicy(24.0)
    p.sensors = {"cabin_temp": {"value": 27.5}, "co2": {"value": 1200}, "ambient_light": {"value": 300},
                 "seat_occupancy": {"count": 2}}
    want = {(d, a): (v, pr) for d, a, v, pr, _ in p.desired()}
    assert want[("hvac", "set_temp")] == (21.0, "comfort_auto")
    assert want[("hvac", "air_mode")] == ("fresh", "comfort_auto")
    assert want[("hvac", "fan")] == (6, "comfort_auto")   # 空气质量优先于温度调节的风量

    p.sensors["cabin_temp"] = {"value": 24.2}
    p.sensors["co2"] = {"value": 600}
    want = {(d, a): (v, pr) for d, a, v, pr, _ in p.desired()}
    assert want[("hvac", "fan")] == (3, "comfort_auto")   # 回到舒适区间后风量恢复常规

    p.driver_level = "tired"
    want = {(d, a): (v, pr) for d, a, v, pr, _ in p.desired()}
    assert want[("hvac", "set_temp")] == (22.0, "driver_state")
    assert want[("hvac", "fan")] == (5, "driver_state")
    assert want[("cabin_light", "brightness")] == (80, "driver_state")


def test_environment_temperature_hysteresis():
    p = EnvironmentPolicy(24.0)
    p.sensors = {"ambient_light": {"value": 300}, "seat_occupancy": {"count": 1}}

    def setpoint(temp):
        p.sensors["cabin_temp"] = {"value": temp}
        return {(d, a): v for d, a, v, _, _ in p.desired()}[("hvac", "set_temp")]

    assert setpoint(24.9) == 24.0          # ±1.0℃ 以内不进入调节
    assert setpoint(27.0) == 21.0          # 进入调节：向反方向多给 3℃
    assert setpoint(25.5) == 21.0          # 偏离减小时保持设定，不跟着改
    assert setpoint(24.5) == 21.0          # 仍未回到 ±0.3℃，继续保持
    assert setpoint(24.2) == 24.0          # 回到舒适区间，恢复目标温度
    assert setpoint(24.9) == 24.0          # 刚退出调节，±1.0℃ 内不会马上再进入
    assert setpoint(25.5) == 22.5          # 再次超出 ±1.0℃ 才重新调节
    assert setpoint(26.5) == 21.5          # 偏离加大时加码
    assert setpoint(23.5) == 24.0          # 越过目标到另一侧，立即退出调节


def test_hold_s_shortens_but_never_extends():
    arb = Arbiter()
    t = 1_000_000
    r = req("passenger", "passenger_explicit", "hvac", "set_temp", 25)
    d = arb.decide({**r, "hold_s": 30}, now=t)
    assert d["outcome"] == "executed" and d["hold_s"] == 30
    d = arb.decide(req("environment", "comfort_auto", "hvac", "set_temp", 23, ts=t + 29_000), now=t + 29_000)
    assert d["outcome"] == "rejected"                      # 30 秒内仍被占用
    d = arb.decide(req("environment", "comfort_auto", "hvac", "set_temp", 23, ts=t + 31_000), now=t + 31_000)
    assert d["outcome"] == "executed"                      # 30 秒后环境智能体可以纠正

    arb = Arbiter()
    d = arb.decide({**r, "hold_s": 600}, now=t)
    assert d["hold_s"] == 120                              # 只能缩短，不能超过默认 120 秒
    assert arb.decide({**r, "value": 26, "hold_s": "x"}, now=t)["hold_s"] == 120   # 不合法时用默认值
    assert arb.decide(req("environment", "comfort_auto", "hvac", "fan", 4), now=t)["hold_s"] == 0


def test_feel_commands_step_one_degree_with_short_hold():
    state = {"hvac.set_temp": 24.0, "hvac.fan": 3}
    r = parse("有点冷", state)
    assert r["actions"] == [("hvac", "set_temp", 25.0), ("hvac", "fan", 2)] and r["hold_s"] == 30
    r = parse("好热啊", state)
    assert r["actions"] == [("hvac", "set_temp", 23.0), ("hvac", "fan", 4)] and r["hold_s"] == 30
    assert parse("温度调到二十六度", state)["hold_s"] is None      # 明确数值：默认 120 秒
    assert parse("空调调高两度", state)["hold_s"] is None
