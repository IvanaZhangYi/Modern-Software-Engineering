"""协议故障注入。实际多进程测试见 experiments/e2e_negotiation.py。"""
from types import SimpleNamespace

import pytest

from cockpit import arbiter, coordination, coordinator, protocol as P
from cockpit.bus import now_ms
from cockpit.negotiation import participate
from test_execution_feedback import Bus


@pytest.fixture
def negotiation(monkeypatch, request):
    other = getattr(request, "param", "passenger")
    clock = [10.]
    monkeypatch.setattr(coordination, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    bus = Bus()
    arbiter.register_handlers(bus, distributed=True)
    for who, priority, value, bounds in [
        ("driver_monitor", "driver_state", 80, [60, 90]),
        (other, "passenger_explicit", 30, [20, 70]),
    ]:
        r = arbiter.make_request(who, priority, "cabin_light", "brightness", value, "test")
        bus.send(P.CMD_REQUEST_ALL, dict(r, acceptable=bounds))
    clock[0] += .11
    bus.timers[coordination.WINDOW / 4]()
    return bus, clock, bus.messages(P.NEG_START)[0]


LIGHT = P.CMD_EXEC.format(device="cabin_light")


def test_lost_coordinator_and_late_result(negotiation):
    bus, clock, s = negotiation
    assert not bus.messages(LIGHT)
    clock[0] += .41
    bus.timers[coordination.WINDOW / 4]()
    bus.send(P.NEG_RESULT, dict(negotiation_id=s["negotiation_id"], approved=True, value=70))
    assert [cmd["value"] for cmd in bus.messages(LIGHT)] == [80]


@pytest.mark.parametrize("event", ["safety", "reset"])
def test_cancel_before_vote(negotiation, event):
    bus, _, s = negotiation
    if event == "safety":
        bus.send(P.CMD_REQUEST_ALL, arbiter.make_request("safety", "safety", "seatbelt",
                                                        "pretension", True, "test"))
        assert bus.messages(P.CMD_EXEC.format(device="seatbelt"))
    else:
        bus.send(P.SIM_RESET, {})
    assert bus.messages(P.NEG_CANCEL)
    bus.send(P.NEG_RESULT, dict(negotiation_id=s["negotiation_id"], approved=True, value=70))
    assert not bus.messages(LIGHT)


def test_outside_authorized_range(negotiation):
    bus, _, s = negotiation
    bus.send(P.NEG_RESULT, dict(negotiation_id=s["negotiation_id"], approved=True, value=20))
    assert bus.messages(LIGHT)[0]["value"] == 80


def test_real_counter_and_vote_with_changed_context(negotiation):
    _, _, s = negotiation
    center = Bus()
    coordinator.register_handlers(center)
    center.send(P.NEG_START, s)
    agents = {}
    for name in ("driver_monitor", "passenger"):
        a = agents[name] = Bus()
        participate(a, name)
        a.send(P.DEVICE_STATE, {"state": {"hvac.fan": 5}})
        a.send(P.NEG_CFP, center.messages(P.NEG_CFP)[0])
        reply = a.messages(P.NEG_COUNTER)[0]
        center.send(P.NEG_COUNTER, reply)
        center.send(P.NEG_COUNTER, reply)
    candidate, = center.messages(P.NEG_CANDIDATE)
    assert candidate["value"] == 60
    agents["driver_monitor"].send(P.DEVICE_STATE, {"state": {"hvac.fan": 2}})
    for a in agents.values():
        a.send(P.NEG_CANDIDATE, candidate)
        center.send(P.NEG_VOTE, a.messages(P.NEG_VOTE)[0])
    result, = center.messages(P.NEG_RESULT)
    assert not result["approved"]


def test_absent_participant(negotiation, monkeypatch):
    _, _, s = negotiation
    center = Bus()
    coordinator.register_handlers(center)
    center.send(P.NEG_START, s)
    later = now_ms() + 200
    monkeypatch.setattr(coordinator, "now_ms", lambda: later)
    center.timers[.05]()
    assert center.messages(P.NEG_RESULT)[0]["reason"] == "协商超时"


def test_refresh_uses_fresh_id_same_deadline_and_single_dispatch(negotiation):
    bus, clock, original = negotiation
    clock[0] += .08
    rejection = dict(negotiation_id=original["negotiation_id"], value=60, approved=False, refresh=True)
    bus.send(P.NEG_RESULT, rejection)
    first, second = bus.messages(P.NEG_START)
    assert second["negotiation_id"] != first["negotiation_id"]
    assert second["retry_of"] == first["negotiation_id"]
    assert second["plan_id"] == first["plan_id"]
    assert second["expires_ms"] <= first["expires_ms"]
    bus.send(P.NEG_RESULT, dict(rejection, approved=True))
    assert not bus.messages(LIGHT)
    bus.send(P.NEG_RESULT, dict(rejection, negotiation_id=second["negotiation_id"]))
    assert len(bus.messages(P.NEG_START)) == 2
    assert [c["value"] for c in bus.messages(LIGHT)] == [80]


@pytest.mark.parametrize("reason", ["budget", "generic", "interrupt"])
def test_refresh_boundaries(negotiation, reason):
    bus, clock, s = negotiation
    if reason == "budget":
        clock[0] += .36
    if reason == "interrupt":
        bus.send(P.SAFETY_ALERT, {"level": "critical"})
    bus.send(P.NEG_RESULT, dict(negotiation_id=s["negotiation_id"], approved=False,
                                value=60, refresh=reason != "generic"))
    assert len(bus.messages(P.NEG_START)) == 1
    assert len(bus.messages(LIGHT)) == int(reason != "interrupt")


@pytest.mark.parametrize("scene,limits,expected,policy", [
    ("rest", (40, 80), 45, "protected"),
    ("fatigue", (40, 80), 57, "dynamic"),
    ("rest", (70, 70), 70, "dynamic"),
    ("normal", (40, 80), 45, "normal"),
])
def test_weight_comparison(scene, limits, expected, policy):
    group = [dict(device="cabin_light", action="brightness", source=who, priority=priority,
                  value=v, acceptable=bounds) for who, priority, v, bounds in [
        ("driver_monitor", "driver_state", 72, [40, 100]),
        ("passenger", "passenger_explicit", 45, [10, 80]),
        ("environment", "environment", 23, [0, 80])]]
    value, info = coordinator.compare_candidates(group, scene, None, 12, *limits)
    assert (value, info["policy"]) == (expected, policy)
    if policy == "protected":
        assert (info["fixed_error"], info["dynamic_error"]) == (0, 1)


def test_absent_role_uses_normal_weights(negotiation):
    _, _, s = negotiation
    value, info = coordinator.compare_candidates(s["requests"], "air", None, 70, 60, 70)
    assert info["policy"] == "absent" and value == info["fixed"]


@pytest.mark.parametrize("value,reason", [(20, "超出原提案"), (60, "不足 4 档")])
def test_fallback_reason_survives_arbitration(negotiation, value, reason):
    bus, _, s = negotiation
    bus.send(P.NEG_RESULT, dict(negotiation_id=s["negotiation_id"], approved=True, value=value))
    final = bus.messages(P.NEG_TRACE)[-1]
    assert final["type"] == "FALLBACK" and reason in final["fallback_reason"]
    assert bus.messages(P.JOINT_PLAN)[-1]["actions"][0]["fallback_reason"] == final["fallback_reason"]


@pytest.mark.parametrize("text,target", [("风大一点", 5), ("风大点", 5), ("风太大", 1), ("风小一点", 1)])
def test_air_demo_voice_direction(text, target):
    from cockpit.agents.passenger import parse
    assert parse(text, {"hvac.fan": 3})["actions"] == [("hvac", "fan", target)]


@pytest.mark.parametrize("target,simulated,expected", [
    (70, True, 70), (90, True, 90), (65, True, 80), ("85", True, 80), (75, False, 80)])
def test_simulated_light_target(target, simulated, expected):
    from cockpit.agents.driver_monitor import register_driver
    bus = Bus()
    register_driver(bus)
    bus.send(P.DRIVER_STATE, dict(level="tired", simulated=simulated, light_target=target))
    proposal, = bus.messages(P.CMD_REQUEST.format(device="cabin_light"))
    assert proposal["value"] == expected
    assert proposal["acceptable"] == [60, 90]


def test_light_target_reset_when_switching_scenario():
    from cockpit.simulator import Simulator
    bus = Bus()
    sim = Simulator(bus)
    sim.load("negotiation", 75)
    sim.load("fatigue", 90)
    sim.load("neg_conflict")
    assert [m["light_target"] for m in bus.messages(P.DRIVER_STATE)] == [75, 80, 80]


@pytest.mark.parametrize("who,negotiation", [
    ("driver_monitor", "passenger"), ("passenger", "passenger"),
    ("environment", "environment"), ("assistant", "assistant"),
], indirect=["negotiation"])
def test_member_refusal_restarts_and_stops_after_three_attempts(negotiation, who):
    bus, _, session = negotiation
    center = Bus()
    coordinator.register_handlers(center)
    for attempt in range(1, 4):
        s = bus.messages(P.NEG_START)[-1]
        assert s["attempt"] == attempt and s["expires_ms"] <= session["expires_ms"]
        sid = s["negotiation_id"]
        center.send(P.NEG_START, s)
        for r in s["requests"]:
            center.send(P.NEG_COUNTER, dict(negotiation_id=sid, sender=r["source"], round=2,
                                             bounds={r["request_id"]: r["acceptable"]}))
        proposal = center.messages(P.NEG_CANDIDATE)[-1]
        center.send(P.NEG_VOTE, dict(proposal, sender="outsider", accept=False))
        assert len(center.messages(P.NEG_RESULT)) == attempt - 1
        center.send(P.NEG_VOTE, dict(proposal, sender=who, accept=False))
        rejection = center.messages(P.NEG_RESULT)[-1]
        assert rejection["rejected_by"] == who
        bus.send(P.NEG_RESULT, rejection)
        bus.send(P.NEG_RESULT, dict(rejection, approved=True))
    assert len(bus.messages(P.NEG_START)) == 3
    assert len(bus.messages(LIGHT)) == 1


@pytest.mark.parametrize("scene,revision,expected,approved,caps", [
    ("stable", False, 60, True, [40, 70]),
    ("fan_drop", False, 70, True, [40, 70, 70]),
    ("exact", False, 80, False, [30]),
    ("stable", True, 60, True, [70, 55, 70]),
])
def test_lighting_concessions(monkeypatch, scene, revision, expected, approved, caps):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "experiments"))
    import negotiation_study as study

    case = dict(scene=scene, level="tired", lux=70, current=30, fan=5,
                final_fan=2 if scene == "fan_drop" else 5)
    group = study.requests(case, 60, 70)
    if revision:
        group[1]["simulate_revision"] = True
    bus = study.Bus()
    monkeypatch.setattr(study, "Bus", lambda: bus)
    value, agreed, _ = study.distributed(case, group, False, retry=True, protect=True)
    assert (value, agreed) == (expected, approved)
    events = [m for t, m in bus.events if t == P.NEG_TRACE]
    assert [next(iter(m["bounds"].values()))[1] for m in events
            if m["type"] == "COUNTER_PROPOSE" and m["sender"] == "passenger"] == caps
    starts = [m for t, m in bus.events if t == P.NEG_START]
    assert [m["attempt"] for m in starts] == list(range(1, len(caps) + 1))
    assert len(starts) <= coordination.MAX_ATTEMPTS
    assert all(m["expires_ms"] <= starts[0]["expires_ms"] for m in starts)
    if scene == "fan_drop":
        assert [m["value"] for m in events if m["type"] == "CANDIDATE"] == [60, 70]
        assert any(m["type"] == "REJECT" and m["sender"] == "driver_monitor" for m in events)
