"""覆盖在线消息处理函数，包括无回执、过期、乱序和重复消息。"""
import pytest

from cockpit import arbiter, preference, protocol as P, recorder, simulator
from cockpit.agents import safety
from cockpit.bus import now_ms


class Bus:
    def __init__(self):
        self.handlers = {}
        self.timers = {}
        self.events = []

    def on(self, topic):
        def register(fn):
            self.handlers.setdefault(topic, []).append(fn)
            return fn
        return register

    def every(self, seconds, fn):
        self.timers[seconds] = fn

    def publish(self, topic, data, **kwargs):
        self.events.append((topic, data.copy()))

    def send(self, topic, data, pattern=None):
        for fn in self.handlers[pattern or topic]:
            fn(topic, data)

    def messages(self, topic):
        return [d for t, d in self.events if t == topic]


RADAR = P.SENSOR.format(name="front_radar")
BELT = P.CMD_REQUEST.format(device="seatbelt")
EXEC = P.CMD_EXEC.format(device="hvac")
KEY = "hvac.set_temp"


@pytest.mark.parametrize("distance,speed", [
    (0, 5), (-1, 5), (None, 5), ("10", 5), (True, 5), (float("inf"), 5),
    (10, float("nan")), (10, None), (10, False),
])
def test_invalid_radar(distance, speed):
    assert safety.risk_level(safety.ttc(distance, speed), "normal") == "fault"


def test_radar_fault_preserves_belt_until_recovery(monkeypatch):
    bus = Bus()
    clock = [100.]
    monkeypatch.setattr(safety.time, "monotonic", lambda: clock[0])
    safety.register_handlers(bus)
    ts = now_ms()
    bus.send(RADAR, dict(ts=ts, distance_m=10, closing_speed_mps=5))
    assert bus.messages(P.SAFETY_ALERT)[-1]["level"] == "critical"
    bus.send(RADAR, dict(ts=ts+1, closing_speed_mps=5))
    assert bus.messages(P.SAFETY_ALERT)[-1]["level"] == "fault"
    bus.send(RADAR, dict(ts=ts-5000, distance_m=60, closing_speed_mps=0))
    bus.send(RADAR, dict(ts=ts+2, distance_m=10, closing_speed_mps=5))
    clock[0] += 1.1
    bus.timers[0.2]()
    assert bus.messages(P.SAFETY_ALERT)[-1]["level"] == "fault"
    assert [r["value"] for r in bus.messages(BELT)] == [True]
    bus.send(RADAR, dict(ts=ts+3, distance_m=60, closing_speed_mps=0))
    assert bus.messages(P.SAFETY_ALERT)[-1]["level"] == "none"
    assert bus.messages(BELT)[-1]["value"] is False


def request(bus, temp=26, priority="passenger_explicit"):
    req = arbiter.make_request("passenger", priority, "hvac", "set_temp", temp, "test")
    bus.send(P.CMD_REQUEST_ALL, req)
    return bus.messages(EXEC)[-1]


def test_ack_required_and_duplicate_ignored():
    bus = Bus()
    arb = arbiter.register_handlers(bus, joint=False)
    cabin = simulator.Cabin()
    simulator.register_actuator(bus, cabin)
    cmd = request(bus)
    assert arb.state[KEY] == 24 and not arb.holds and not bus.messages(P.DECISION)
    bus.send(EXEC, cmd, P.CMD_EXEC_ALL)
    ack = bus.messages(P.EXEC_ACK)[0]
    assert cabin.device[KEY] == 26 and arb.state[KEY] == 24
    bus.send(P.EXEC_ACK, dict(ack, decision_id="unknown"))
    assert not bus.messages(P.DECISION)
    bus.send(P.EXEC_ACK, ack)
    bus.send(P.EXEC_ACK, ack)
    assert [d["outcome"] for d in bus.messages(P.DECISION)] == ["executed"]
    assert arb.state[KEY] == 26 and KEY in arb.holds


@pytest.mark.parametrize("ok,value", [(False, 26), (True, 25)])
def test_failed_execution_does_not_commit(ok, value):
    bus = Bus()
    arb = arbiter.register_handlers(bus, joint=False)
    cmd = request(bus)
    bus.send(P.EXEC_ACK, dict(cmd, ok=ok, value=value))
    assert bus.messages(P.DECISION)[0]["outcome"] == "failed"
    assert arb.state[KEY] == 24 and not arb.holds
    assert KEY in bus.messages(P.DEVICE_STATE)[-1]["uncertain"]


def test_timeout_late_ack_and_readback(monkeypatch):
    bus = Bus()
    arb = arbiter.register_handlers(bus, joint=False)
    cmd = request(bus)
    monkeypatch.setattr(arbiter, "now_ms", lambda: cmd["expires_ms"])
    bus.timers[0.05]()
    bus.send(P.EXEC_ACK, dict(cmd, ok=True))
    assert arb.state[KEY] == 24 and not arb.holds
    monkeypatch.setattr(arbiter, "now_ms", lambda: cmd["expires_ms"]+2)
    bus.send(P.EXEC_STATE, {"state": {KEY: 26}, "ts": cmd["expires_ms"]+1})
    assert arb.state[KEY] == 26
    assert [d["outcome"] for d in bus.messages(P.DECISION)] == ["timeout"]


def test_priority_and_superseded_ack():
    bus = Bus()
    arb = arbiter.register_handlers(bus, joint=False)
    old = request(bus)
    request(bus, 22, "comfort_auto")
    assert bus.messages(P.DECISION)[-1]["outcome"] == "rejected"
    new = request(bus, 24, "driver_state")
    bus.send(P.EXEC_ACK, dict(new, ok=True))
    bus.send(P.EXEC_ACK, dict(old, ok=True))
    assert arb.state[KEY] == 24
    assert [d["outcome"] for d in bus.messages(P.DECISION)] == ["rejected", "failed", "executed"]


def test_recorder_learns_once(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setenv("COCKPIT_DB", str(db))
    conn = recorder.open_db(db)
    preference.save(conn, {"target_temp": 24})
    conn.close()
    bus = Bus()
    monkeypatch.setattr(recorder, "AgentNode", lambda name: bus)

    def replay():
        action = dict(device="hvac", action="set_temp", value=26)
        bus.send(P.HMI_RECOMMEND, dict(ts=99, recommendation_id="r", kind="cloud", actions=[action]))
        for _ in range(2):
            bus.send(P.HMI_FEEDBACK, dict(ts=100, recommendation_id="r", accepted=True))
        for outcome in ("failed", "timeout", "rejected", "unchanged", "executed", "executed"):
            bus.send(P.DECISION, dict(action, ts=101, priority="passenger_explicit",
                                      decision_id=outcome, outcome=outcome))

    bus.run = replay
    recorder.main()
    conn = recorder.open_db(db)
    assert preference.load_all(conn) == {"target_temp": 24.6, "accept.cloud": 1}
    assert conn.execute("SELECT count(*) FROM user_feedback").fetchone()[0] == 1
    conn.close()
