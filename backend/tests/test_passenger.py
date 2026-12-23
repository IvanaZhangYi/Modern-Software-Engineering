from cockpit.agents.passenger import (
    AutoExecutionTracker, EmotionTrigger, emotion_actions, fuse_emotion, parse, split_by_risk,
)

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
                    decision = self.arbiter.decide(payload)
                    self.emit(P.DECISION, decision)   # 与真实仲裁器一样：先发裁决，再发设备状态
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
    assert not any(t == P.HMI_NOTICE for t, _ in node.messages)   # 仲裁结果回来之前不提示
    node.flush_commands()
    notice = node.latest(P.HMI_NOTICE)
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
    node.flush_commands()                          # 新一轮的灯光裁决回来后才有新提示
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


# ---------- 自动执行：提示必须等仲裁结果 ----------
def notices(node):
    from cockpit import protocol as P
    return [p for t, p in node.messages if t == P.HMI_NOTICE]


def test_driver_state_hold_rejects_light_so_no_notice_is_shown(emotion_service):
    """截图里的 bug：灯光被驾驶员状态占用，请求被拒绝，HMI 却提示"已调到 30%"。"""
    from cockpit import protocol as P
    from cockpit.arbiter import make_request
    node, _ = emotion_service
    node.arbiter.decide(make_request("environment", "driver_state", "cabin_light", "brightness", 80, "疲劳"))
    node.emit(P.DEVICE_STATE, {"state": dict(node.arbiter.state)})
    node.negative()
    node.negative()
    node.flush_commands()
    assert node.arbiter.state["cabin_light.brightness"] == 80         # 仲裁器拒绝，灯光没变
    assert notices(node) == []
    assert node.latest(P.EMOTION_SERVICE_STATUS)["notice_ids"] == []
    assert node.latest(P.HMI_RECOMMEND)["actions"]                      # 音乐推荐不受影响


def test_executed_notice_undo_restores_value_before_the_action(emotion_service):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.negative()
    node.negative()
    node.flush_commands()
    [notice] = notices(node)
    assert notice["text"] == "已为您车内灯光调到 30%" and node.arbiter.state["cabin_light.brightness"] == 30
    node.emit(P.HMI_FEEDBACK, {"notice_id": notice["notice_id"], "undo": True})
    node.flush_commands()
    assert node.arbiter.state["cabin_light.brightness"] == 70           # 夹具里执行前是 70


def test_unchanged_and_late_decisions_give_no_notice(emotion_service):
    from cockpit import protocol as P
    node, now = emotion_service
    node.arbiter.state["cabin_light.brightness"] = 80
    node.emit(P.DEVICE_STATE, {"state": dict(node.arbiter.state)})
    node.negative()
    node.negative()
    now[0] += 4                                   # 超过 3 秒仍没有裁决
    node.timers[0.5]()
    node.flush_commands()                         # 迟到的裁决不再补发提示
    assert notices(node) == []


def test_demo_reset_discards_decisions_still_in_flight(emotion_service):
    node, _ = emotion_service
    node.negative()
    node.negative()                               # 灯光请求已发出，裁决还没回来
    node.reset()
    node.flush_commands()
    assert notices(node) == []


# ---------- 语音情绪与表情融合 ----------
def test_fuse_emotion_rules():
    assert fuse_emotion("anger", None, 0.0) == "anger"
    assert fuse_emotion("anger", "happiness", 0.3) == "anger"          # 置信度太低，忽略
    assert fuse_emotion(None, "anger", 0.6) == "anger"                 # 没检测到人脸
    assert fuse_emotion(None, "calm", 0.9) == "neutral"
    assert fuse_emotion("disgust", "calm", 0.8) == "neutral"           # 强语音推翻负面表情
    assert fuse_emotion("disgust", "calm", 0.6) == "disgust"
    assert fuse_emotion("neutral", "anger", 0.8) == "anger"
    assert fuse_emotion("happiness", "anger", 0.9) == "happiness"
    assert fuse_emotion("anger", "anger", 0.9) == "anger"


def test_auto_execution_tracker_outcomes():
    a = {"device": "cabin_light", "action": "brightness", "value": 30}
    prev = {**a, "value": 80}
    t = AutoExecutionTracker(timeout_s=3.0)
    t.start("n1", "emotion", "x", [a], [prev], ["r1"], now=0.0)
    res = t.on_decision({"request_id": "r1", "outcome": "executed"})
    assert res["actions"] == [a] and res["previous"] == [prev]
    for outcome in ("rejected", "unchanged"):
        t.start("n2", "emotion", "x", [a], [prev], ["r2"], now=0.0)
        assert t.on_decision({"request_id": "r2", "outcome": outcome})["actions"] == []
    t.start("n3", "emotion", "x", [a], [prev], ["r3"], now=0.0)
    assert t.expire(1.0) == [] and t.expire(5.0)[0]["skipped"][0]["outcome"] == "timeout"
    assert t.on_decision({"request_id": "r3", "outcome": "executed"}) is None


def speech(node, emotion, conf=0.9, seat="front_passenger"):
    from cockpit import protocol as P
    node.emit(P.PASSENGER_SPEECH_EMOTION, {"emotion": emotion, "confidence": conf, "seat": seat})


def face(node, emotion):
    from cockpit import protocol as P
    node.emit(P.PASSENGER_EMOTION, {"emotion": emotion, "face": True})


def fusion(node):
    from cockpit import protocol as P
    node.timers[1.0]()                             # 状态主题每秒由定时器刷新
    return node.latest(P.EMOTION_SERVICE_STATUS)["fusion"]


def test_strong_negative_speech_with_neutral_face_triggers_service(emotion_service):
    from cockpit import protocol as P
    node, now = emotion_service
    face(node, "neutral")
    for _ in range(2):
        now[0] += 2
        speech(node, "anger")
    assert fusion(node)["fused"] == "anger"
    assert any(t == P.CMD_REQUEST.format(device="cabin_light") for t, _ in node.messages)


def test_calm_speech_vetoes_negative_face_and_weak_speech_is_ignored(emotion_service):
    from cockpit import protocol as P
    node, now = emotion_service
    speech(node, "calm", 0.9)
    for _ in range(3):
        now[0] += 2
        face(node, "anger")
    assert fusion(node)["fused"] == "neutral"
    assert not any(t == P.HMI_RECOMMEND for t, _ in node.messages)
    speech(node, "calm", 0.4)                      # 置信度低于 0.5：忽略，回到表情结果
    now[0] += 2
    face(node, "anger")
    assert fusion(node)["fused"] == "anger"


def test_speech_expires_and_driver_speech_is_ignored(emotion_service):
    node, now = emotion_service
    speech(node, "anger", 0.9, seat="driver")
    face(node, "neutral")
    assert fusion(node)["speech"] is None
    speech(node, "anger")
    now[0] += 11                                   # 超过 10 秒有效期
    face(node, "neutral")
    assert fusion(node)["fused"] == "neutral"


def test_reset_drops_late_decisions(emotion_service):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.negative()
    node.negative()
    node.reset()
    node.flush_commands()
    assert not any(t == P.HMI_NOTICE for t, _ in node.messages)


@pytest.mark.parametrize("seat,delay,expected", [
    ("driver", 0, True), ("rear_left", 0, True), ("front_passenger", 0, False), ("front_passenger", 11, True)])
def test_speech_scope(emotion_service, seat, delay, expected):
    from cockpit import protocol as P
    node, now = emotion_service
    node.emit(P.PASSENGER_SPEECH_EMOTION, {"seat": seat, "emotion": "calm", "confidence": .8})
    now[0] += delay
    node.negative()
    node.negative()
    node.flush_commands()
    assert any(t == P.HMI_NOTICE for t, _ in node.messages) == expected


@pytest.mark.parametrize("text", ["关闭车内灯", "关灯", "把灯关掉", "太亮了，帮我关灯"])
def test_light_off_is_exact(emotion_service, text):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.emit(P.UTTERANCE, {"text": text})
    request = node.latest(P.CMD_REQUEST.format(device="cabin_light"))
    assert node.latest(P.PASSENGER_STATE)["intent"] == "light_off"
    assert request["value"] == 0
    assert "acceptable" not in request and "concession" not in request
    node.flush_commands()
    assert node.arbiter.state["cabin_light.brightness"] == 0


@pytest.mark.parametrize("text", ["车内灯光太亮了", "有点刺眼"])
def test_light_dim_can_negotiate(emotion_service, text):
    from cockpit import protocol as P
    node, _ = emotion_service
    node.emit(P.UTTERANCE, {"text": text})
    request = node.latest(P.CMD_REQUEST.format(device="cabin_light"))
    assert node.latest(P.PASSENGER_STATE)["intent"] == "light_dim"
    assert request["value"] == 10
    assert request["acceptable"] == [10, 40]
    assert request["concession"] == [10, 70]
