from cockpit.agents.passenger import EmotionTrigger, emotion_actions, parse, split_by_risk

import pytest


@pytest.fixture
def emotion_service(monkeypatch):
    """执行真实乘客回调和仲裁逻辑，消息投递由测试驱动。"""
    from copy import deepcopy
    from types import SimpleNamespace
    from cockpit import protocol as P
    from cockpit.agents import passenger
    from cockpit.arbiter import Arbiter

    now = [0.0]

    class Node:
        def __init__(self):
            self.handlers, self.timers, self.messages = {}, {}, []
            self.arbiter = Arbiter()
            self.cursor = 0

        def on(self, topic):
            def register(fn):
                self.handlers[topic] = fn
                return fn
            return register

        def every(self, interval, fn):
            self.timers[interval] = fn

        def publish(self, topic, payload, **kwargs):
            self.messages.append((topic, deepcopy(payload)))

        def run(self):
            pass

        def emit(self, topic, payload):
            self.handlers[topic](topic, payload)

        def reset(self):
            self.emit(P.EMOTION_SERVICE_CONTROL, {"reset": True})

        def flush_commands(self):
            while self.cursor < len(self.messages):
                topic, payload = self.messages[self.cursor]
                self.cursor += 1
                if topic.startswith("cabin/cmd/request/"):
                    self.arbiter.decide(payload)
                    self.emit(P.DEVICE_STATE, {"state": dict(self.arbiter.state)})

        def negative(self):
            now[0] += 2
            self.emit(P.PASSENGER_EMOTION, {"emotion": "anger", "face": True})

        def latest(self, topic):
            return next(payload for t, payload in reversed(self.messages) if t == topic)

    node = Node()
    monkeypatch.setattr(passenger, "AgentNode", lambda name: node)
    monkeypatch.setattr(passenger, "time", SimpleNamespace(monotonic=lambda: now[0]))
    passenger.main()
    node.emit(P.EMOTION_SERVICE_CONTROL, {"mode": "demo"})
    node.arbiter.state["cabin_light.brightness"] = 70
    node.emit(P.DEVICE_STATE, {"state": dict(node.arbiter.state)})
    return node, now


def test_demo_reset_removes_pending_cards_and_ignores_old_feedback(emotion_service):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.negative()
    node.negative()
    rec = node.latest(P.HMI_RECOMMEND)
    notice = node.latest(P.HMI_NOTICE)
    node.flush_commands()
    assert node.arbiter.state["cabin_light.brightness"] == 30

    node.reset()
    status = node.latest(P.EMOTION_SERVICE_STATUS)
    assert status["recommendation_ids"] == status["notice_ids"] == []
    assert status["resetting"] and not status["pending"]
    node.emit(P.HMI_FEEDBACK, {"recommendation_id": rec["recommendation_id"], "accepted": True})
    node.emit(P.HMI_FEEDBACK, {"notice_id": notice["notice_id"], "undo": True})
    node.flush_commands()
    assert node.arbiter.state["media.playlist"] == "off"
    assert node.arbiter.state["cabin_light.brightness"] == 70
    node.negative()
    node.negative()
    assert node.latest(P.HMI_RECOMMEND)["recommendation_id"] != rec["recommendation_id"]
    assert node.latest(P.HMI_NOTICE)["notice_id"] != notice["notice_id"]


def test_demo_reset_after_confirmation_restores_replayable_device_state(emotion_service):
    from cockpit import protocol as P
    node, _ = emotion_service
    for _ in range(3):
        node.negative()
        node.negative()
        rec = node.latest(P.HMI_RECOMMEND)
        node.emit(P.HMI_FEEDBACK, {"recommendation_id": rec["recommendation_id"], "accepted": True})
        node.flush_commands()
        assert node.arbiter.state["media.playlist"] == "light"
        assert node.arbiter.state["cabin_light.brightness"] == 30
        node.reset()
        node.negative()  # 复位完成前不能提前消费触发机会
        node.flush_commands()
        status = node.latest(P.EMOTION_SERVICE_STATUS)
        assert not status["resetting"] and not status["reset_error"]
        assert status["recent_hits"] == status["cooldown_remaining_s"] == 0
        assert node.arbiter.state["media.playlist"] == "off"
        assert node.arbiter.state["cabin_light.brightness"] == 70
    assert sum(t == P.HMI_RECOMMEND for t, _ in node.messages) == 3


def test_demo_reset_timeout_is_visible_and_retry_recovers(emotion_service):
    from cockpit import protocol as P
    node, now = emotion_service
    node.reset()
    now[0] += 6
    node.timers[1.0]()
    assert node.latest(P.EMOTION_SERVICE_STATUS)["reset_error"]
    node.negative()
    node.negative()
    assert not any(t == P.HMI_RECOMMEND for t, _ in node.messages)
    node.reset()
    node.flush_commands()
    assert not node.latest(P.EMOTION_SERVICE_STATUS)["reset_error"]
    node.negative()
    node.negative()
    assert node.latest(P.HMI_RECOMMEND)


def test_normal_reset_does_not_change_devices(emotion_service):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.emit(P.EMOTION_SERVICE_CONTROL, {"mode": "normal"})
    before = len(node.messages)
    node.reset()
    assert not any(t.startswith("cabin/cmd/request/") for t, _ in node.messages[before:])


def test_media_commands():
    s = {"media.volume": 12}
    assert parse("播放轻音乐", s)["actions"] == [("media", "playlist", "light")]
    assert parse("关掉音乐", s)["actions"] == [("media", "playlist", "off")]
    assert parse("声音小一点", s)["actions"] == [("media", "volume", 8)]
    assert parse("音量调到二十", s)["actions"] == [("media", "volume", 20)]


def test_emotion_trigger_needs_duration_and_cools_down():
    tr = EmotionTrigger(min_s=6, cooldown_s=300)
    assert tr.feed(0, "anger") is None
    assert tr.feed(4, "anger") is None
    assert tr.feed(6, "anger") == "anger"
    assert tr.feed(8, "anger") is None             # 冷却中
    assert tr.feed(10, "neutral") is None
    tr.rejected("anger", 10)
    assert tr.feed(400, "anger") is None
    assert tr.feed(406, "anger") is None           # 被拒绝后冷却加倍到 600 秒
    assert tr.feed(611, "anger") == "anger"


def test_emotion_actions_split_by_risk():
    state = {"cabin_light.brightness": 80, "media.playlist": "off", "media.volume": 20}
    title, actions = emotion_actions("anger", state)
    low, rest = split_by_risk(actions)
    assert low == [{"device": "cabin_light", "action": "brightness", "value": 30}]
    assert {(a["action"], a["value"]) for a in rest} == {("playlist", "light"), ("volume", 10)}
    assert emotion_actions("happiness", state) == ("", [])
    # 已在播放轻音乐、灯光已经较暗：没有可推荐的操作
    assert emotion_actions("disgust", {"cabin_light.brightness": 20, "media.playlist": "light"})[1] == []


def test_demo_tolerates_different_negative_emotions_and_one_missed_face():
    tr = EmotionTrigger()
    tr.set_mode("demo")
    assert tr.feed(0, "anger") is None
    assert tr.feed(2, None) is None
    assert tr.feed(4, "sadness") == "sadness"
    assert tr.status(4)["cooldown_remaining_s"] == 10
    assert tr.status(4)["recent_hits"] == 0


def test_demo_requires_recent_evidence_and_current_negative_emotion():
    tr = EmotionTrigger()
    tr.set_mode("demo")
    assert tr.feed(0, "anger") is None
    assert tr.feed(9, "anger") is None  # 旧识别已超出 8 秒窗口
    assert tr.feed(10, "neutral") is None
    assert tr.feed(11, None) is None
    assert tr.feed(12, "sadness") is None  # 最近 3 次仅 1 次负面
    assert tr.feed(14, "contempt") == "contempt"


def test_demo_cooldown_and_rejection_apply_across_negative_emotions():
    tr = EmotionTrigger()
    tr.set_mode("demo")
    tr.feed(0, "anger")
    assert tr.feed(2, "disgust") == "disgust"
    assert tr.feed(4, "sadness") is None
    assert tr.feed(6, "anger") is None
    tr.rejected("disgust", 6)
    assert tr.feed(24, "anger") is None
    assert tr.feed(26, "sadness") == "sadness"


def test_reset_clears_demo_evidence_and_cooldown():
    tr = EmotionTrigger()
    tr.set_mode("demo")
    tr.feed(0, "anger")
    tr.feed(2, "anger")
    tr.rejected("anger", 3)
    revision = tr.revision
    tr.reset()
    assert tr.revision > revision
    assert tr.status(4) == {"mode": "demo", "cooldown_remaining_s": 0, "recent_hits": 0}
    assert tr.feed(4, "anger") is None
    assert tr.feed(6, "anger") == "anger"


def test_return_to_normal_restores_duration_and_long_cooldown():
    tr = EmotionTrigger()
    tr.set_mode("demo")
    tr.feed(0, "anger")
    tr.feed(2, "anger")
    tr.set_mode("normal")
    assert tr.feed(3, "anger") is None
    assert tr.feed(5, "disgust") is None
    assert tr.feed(10, "disgust") is None
    assert tr.feed(11, "disgust") == "disgust"
    assert tr.status(11)["cooldown_remaining_s"] == 300
    tr.rejected("disgust", 12)
    assert tr.status(12)["cooldown_remaining_s"] == 600


def test_normal_missing_face_restarts_duration():
    tr = EmotionTrigger()
    tr.feed(0, "anger")
    assert tr.feed(5, None) is None
    assert tr.feed(6, "anger") is None
    assert tr.feed(11, "anger") is None
    assert tr.feed(12, "anger") == "anger"


def test_confirmed_cloud_temperature_uses_short_hold():
    from cockpit.agents.passenger import confirmed_actions
    rec = {"kind": "cloud", "actions": [{"device": "hvac", "action": "set_temp", "value": 23},
                                        {"device": "media", "action": "playlist", "value": "light"}]}
    acts = confirmed_actions(rec)
    assert acts[0]["hold_s"] == 30 and "hold_s" not in acts[1]
    assert "hold_s" not in confirmed_actions({**rec, "kind": "emotion"})[0]


def test_recorder_migrates_old_decision_table(tmp_path):
    import sqlite3
    from cockpit.recorder import open_db
    db = tmp_path / "old.db"
    old = sqlite3.connect(db)
    old.execute("CREATE TABLE decision_log (decision_id TEXT PRIMARY KEY, ts INTEGER NOT NULL, request_ts INTEGER, "
                "request_id TEXT, source TEXT, priority TEXT, device TEXT, action TEXT, requested_value TEXT, "
                "value TEXT, outcome TEXT NOT NULL, reason TEXT, note TEXT, blocked_by TEXT, overrides TEXT)")
    old.commit()
    old.close()
    conn = open_db(db)
    assert "hold_s" in {r[1] for r in conn.execute("PRAGMA table_info(decision_log)")}
    conn.close()


def test_dual_zone_temperature_commands():
    state = {"hvac.set_temp": 24.0, "hvac.set_temp_passenger": 22.0, "hvac.fan": 3}
    assert parse("有点冷", state, seat="front_passenger")["actions"][0] == ("hvac", "set_temp_passenger", 23.0)
    assert parse("有点冷", state, seat="driver")["actions"][0] == ("hvac", "set_temp", 25.0)
    assert parse("主驾调到二十二度", state, seat="front_passenger")["actions"] == [("hvac", "set_temp", 22)]
    assert parse("两边都调到26度", state)["actions"] == [("hvac", "set_temp", 26), ("hvac", "set_temp_passenger", 26)]


def test_environment_manages_both_zones():
    from cockpit.agents.environment import EnvironmentPolicy
    p = EnvironmentPolicy(24.0)
    p.sensors = {"cabin_temp": {"value": 26, "driver": 24.2, "passenger": 27.8}, "ambient_light": {"value": 300},
                 "seat_occupancy": {"count": 2}}
    want = {(d, a): (v, pr) for d, a, v, pr, _ in p.desired()}
    assert want[("hvac", "set_temp")] == (24.0, "comfort_auto")            # 主驾舒适
    assert want[("hvac", "set_temp_passenger")] == (21.0, "comfort_auto")  # 副驾偏热，单独调节
    assert want[("hvac", "fan")] == (5, "comfort_auto")
    p.driver_level = "tired"
    want = {(d, a): (v, pr) for d, a, v, pr, _ in p.desired()}
    assert want[("hvac", "set_temp")] == (22.0, "driver_state")            # 疲劳只给主驾降温
    assert want[("hvac", "set_temp_passenger")] == (21.0, "comfort_auto")
