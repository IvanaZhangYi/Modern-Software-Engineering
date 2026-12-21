"""协议故障注入。实际多进程测试见 experiments/e2e_negotiation.py。"""
from types import SimpleNamespace

import pytest

from cockpit import arbiter, coordination, coordinator, protocol as P
from cockpit.bus import now_ms
from cockpit.negotiation import participate
from test_execution_feedback import Bus


@pytest.fixture
def negotiation(monkeypatch):
    clock = [10.]
    monkeypatch.setattr(coordination, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    bus = Bus()
    arbiter.register_handlers(bus, distributed=True)
    for who, priority, value, bounds in [
        ("driver_monitor", "driver_state", 80, [60, 90]),
        ("passenger", "passenger_explicit", 30, [20, 70]),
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
