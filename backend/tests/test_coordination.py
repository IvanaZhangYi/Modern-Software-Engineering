"""使用实际仲裁回调和可控时钟，覆盖批次边界与回执。"""
from types import SimpleNamespace

import pytest

from cockpit import arbiter, coordination, protocol as P
from cockpit.agents.environment import EnvironmentPolicy, proposals
from test_execution_feedback import Bus


@pytest.fixture
def runtime(monkeypatch):
    bus = Bus()
    clock = [1.]
    monkeypatch.setattr(coordination, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    arb = arbiter.register_handlers(bus)

    def advance(seconds=.11):
        clock[0] += seconds
        bus.timers[coordination.WINDOW / 4]()

    return bus, arb, advance


def send(bus, source, priority, value, bounds=None, device="cabin_light", action="brightness", **kw):
    r = arbiter.make_request(source, priority, device, action, value, "test")
    bus.send(P.CMD_REQUEST_ALL, dict(r, acceptable=bounds, **kw))
    return r["request_id"]


def commands(bus):
    return [d for t, d in bus.events if t.startswith("cabin/cmd/exec/")]


def conflict(bus):
    send(bus, "environment", "driver_state", 80, [60, 90])
    send(bus, "passenger", "passenger_explicit", 30, [20, 70])
    send(bus, "environment", "comfort_auto", 50, [40, 80])


def test_joint_per_setting_and_ack(runtime):
    bus, arb, advance = runtime
    conflict(bus)
    send(bus, "hmi", "passenger_explicit", 26, None, "hvac", "set_temp_passenger")
    send(bus, "environment", "comfort_auto", "fresh", None, "hvac", "air_mode")
    assert not commands(bus)
    advance()
    assert len(commands(bus)) == 3
    assert len({d["plan_id"] for d in commands(bus)}) == 1
    assert not bus.messages(P.DECISION)
    for cmd in commands(bus):
        bus.send(P.EXEC_ACK, dict(cmd, ok=True))
    assert 60 <= arb.state["cabin_light.brightness"] <= 70
    assert arb.holds["cabin_light.brightness"].priority == "driver_state"
    assert arb.holds["hvac.set_temp_passenger"].priority == "passenger_explicit"
    assert "hvac.air_mode" not in arb.holds
    results = bus.messages(P.DECISION)
    assert sum(d["outcome"] == "merged" for d in results) == 2
    assert len({d["request_id"] for d in results}) == len(results) == 5


@pytest.mark.parametrize("scene,topic,payload,expected", [
    ("normal", P.DRIVER_STATE, {"level": "normal"}, 60),
    ("fatigue", P.DRIVER_STATE, {"level": "tired"}, 65),
    ("air", P.SENSOR.format(name="co2"), {"value": 1200}, 60),
    ("rest", P.PASSENGER_STATE, {"resting": True}, 60),
])
def test_context_weights(runtime, scene, topic, payload, expected):
    bus, _, advance = runtime
    bus.send(topic, payload)
    conflict(bus)
    advance()
    plan = bus.messages(P.JOINT_PLAN)[0]
    assert plan["scene"] == scene
    assert commands(bus)[0]["value"] == expected


def test_safety_bypasses_queue_and_blocks_same_setting(runtime):
    bus, arb, advance = runtime
    conflict(bus)
    send(bus, "safety", "safety", 95)
    assert [d["value"] for d in commands(bus)] == [95]
    bus.send(P.EXEC_ACK, dict(commands(bus)[0], ok=True))
    advance()
    assert len(commands(bus)) == 1
    assert arb.holds["cabin_light.brightness"].priority == "safety"
    assert all(d["outcome"] == "rejected" for d in bus.messages(P.DECISION)[1:])


def test_preempt_inflight_and_ignore_old_ack(runtime):
    bus, arb, advance = runtime
    conflict(bus)
    advance()
    old = commands(bus)[0]
    send(bus, "safety", "safety", 90)
    assert [d["outcome"] for d in bus.messages(P.DECISION)] == ["failed"] * 3
    bus.send(P.EXEC_ACK, dict(commands(bus)[1], ok=True))
    bus.send(P.EXEC_ACK, dict(old, ok=True))
    assert arb.state["cabin_light.brightness"] == 90


def test_timeout_and_reset(runtime):
    bus, _, advance = runtime
    conflict(bus)
    advance(.31)
    assert commands(bus)[0]["value"] == 80
    assert bus.messages(P.JOINT_PLAN)[0]["actions"][0]["stage"] == "超时回退"
    conflict(bus)
    bus.send(P.SIM_RESET, {})
    advance()
    assert len(commands(bus)) == 1


def test_concession_and_no_borrowed_priority(runtime):
    bus, _, advance = runtime
    send(bus, "environment", "driver_state", 80, [60, 90])
    send(bus, "passenger", "passenger_explicit", 10, [10, 30], concession=[10, 70])
    advance()
    action = bus.messages(P.JOINT_PLAN)[0]["actions"][0]
    assert action["stage"] == "让步协商" and 60 <= action["value"] <= 70


def test_compatible_manual_setting_keeps_p2(runtime):
    bus, arb, advance = runtime
    send(bus, "environment", "driver_state", 80, [60, 90])
    send(bus, "hmi", "passenger_explicit", 65)
    advance()
    cmd = commands(bus)[0]
    assert cmd["value"] == 65
    bus.send(P.EXEC_ACK, dict(cmd, ok=True))
    assert arb.holds["cabin_light.brightness"].priority == "passenger_explicit"


def test_exact_manual_setting_and_same_source_hold(runtime):
    bus, _, advance = runtime
    send(bus, "passenger", "passenger_explicit", 75)
    send(bus, "environment", "comfort_auto", 25, [10, 40])
    advance()
    assert commands(bus)[0]["value"] == 75
    bus.send(P.EXEC_ACK, dict(commands(bus)[0], ok=True))
    send(bus, "passenger", "comfort_auto", 30)
    advance()
    assert len(commands(bus)) == 1
    assert bus.messages(P.DECISION)[-1]["outcome"] == "rejected"


def test_safety_channel_reserved(runtime):
    bus, _, advance = runtime
    send(bus, "passenger", "safety", 20)
    send(bus, "hmi", "passenger_explicit", True, None, "seatbelt", "pretension")
    advance()
    assert not commands(bus)
    assert len(bus.messages(P.DECISION)) == 2


def test_environment_keeps_parallel_goals():
    policy = EnvironmentPolicy()
    policy.driver_level = "tired"
    policy.sensors = {"co2": {"value": 1300}, "cabin_temp": {"value": 24}}
    group = proposals(policy)["hvac.fan"]
    assert [r["value"] for r in group] == [5, 6, 2]
    assert len(proposals(policy, joint=False)["hvac.fan"]) == 1
