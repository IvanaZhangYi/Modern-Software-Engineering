from pathlib import Path

import pytest

from cockpit.agents.passenger import AutoExecutionTracker, fuse_emotion, parse
from cockpit.edge.behavior_fusion import BehaviorTracker, BehaviorFusion, fuse_state
from cockpit.edge.server import clean_asr_text
from cockpit.agents.driver_monitor import ALERT
from cockpit import protocol as P


def group():
    tracker = AutoExecutionTracker()
    tracker.start("g", "emotion", "灯光", [{"value": 30}, {"value": 40}],
                  [{"value": 70}, {"value": 80}], ["a", "b"], 0)
    return tracker


def test_out_of_order_partial_and_duplicate():
    t = group()
    assert t.on_decision(dict(request_id="b", outcome="rejected"), 1) is None
    assert t.on_decision(dict(request_id="b", outcome="executed"), 1) is None
    d = dict(request_id="a", outcome="executed", value=29, previous_value=65)
    notice = t.on_decision(d, 2)
    assert notice["previous"] == [{"value": 65}]
    assert notice["actions"] == [{"value": 29}]
    assert not t.index and not t.groups
    assert t.on_decision(d, 2) is None


@pytest.mark.parametrize("outcome", ["rejected", "unchanged"])
def test_no_notice(outcome):
    t = group()
    assert t.on_decision(dict(request_id="a", outcome=outcome), 1) is None
    result = t.on_decision(dict(request_id="b", outcome=outcome), 1)
    assert result["actions"] == result["previous"] == []
    assert [item["outcome"] for item in result["skipped"]] == [outcome, outcome]
    assert not t.groups


@pytest.mark.parametrize("reset", [True, False])
def test_no_late_notice(reset):
    t = group()
    t.on_decision(dict(request_id="a", outcome="executed", value=30), 0)
    if reset:
        t.clear()
    assert t.on_decision(dict(request_id="b", outcome="executed", value=40), 1 if reset else 3) is None
    assert not t.groups and not t.index


@pytest.mark.parametrize("face,speech,conf,want", [
    (None, "calm", .5, "neutral"), ("anger", "calm", .7, "neutral"),
    ("disgust", "happiness", .69, "disgust"), ("neutral", "anger", .7, "anger"),
    ("neutral", "anger", .49, "neutral"), (None, None, 1, None)])
def test_emotion(face, speech, conf, want):
    assert fuse_emotion(face, speech, conf) == want


def test_transcript():
    text = clean_asr_text("主驾、温度 调到、二十六度")
    assert text == "主驾温度调到二十六度"
    assert ("hvac", "set_temp", 26) in parse(text, P.DEFAULT_DEVICE_STATE)["actions"]


@pytest.mark.parametrize("level", ["normal", "distracted", "tired", "asleep"])
def test_fusion(level):
    tracker = BehaviorTracker(clock=iter([0, 1, 2]).__next__)
    for i in range(3):
        out = fuse_state({"level": level}, tracker, {"behavior": "texting_phone", "confidence": .6}, ALERT)
        assert out["behavior_inattentive"] == (i == 2)
        assert out["level"] == ("distracted" if level == "normal" and i == 2 else level)


def test_behavior_window():
    t = BehaviorTracker(clock=iter(range(6)).__next__)
    assert [t.feed("distracted", c) for c in [1, 1, 1, .1, .1, .1]] == [False, False, True, True, True, False]


def test_model_failure(monkeypatch):
    monkeypatch.setenv("DRIVER_BEHAVIOR_ONNX", "does-not-exist.onnx")
    model = BehaviorFusion()
    result = model.apply({"level": "tired"}, None, ALERT)
    assert result["level"] == "tired" and result["behavior_error"]


def test_websocket_behavior(monkeypatch):
    import numpy as np
    from fastapi.testclient import TestClient
    from cockpit.edge.dms import BrowserDms
    from cockpit.edge.server import create_app
    monkeypatch.setenv("DRIVER_BEHAVIOR_ONNX", "fake")
    monkeypatch.setattr(BrowserDms, "observe", lambda *args: {"level": "normal", "calibrating": False})
    def predict(self, rgb):
        self.mapping = {}
        return {"behavior": "talking_phone", "confidence": .9}
    monkeypatch.setattr(BehaviorFusion, "predict", predict)
    from PIL import Image
    from io import BytesIO
    import cockpit.edge.dms as dms
    from types import SimpleNamespace
    monkeypatch.setattr(dms, "_make_landmarker", lambda path: SimpleNamespace(
        detect_for_video=lambda *_: None, close=lambda: None))
    monkeypatch.setattr("cockpit.edge.server.FACE_MODEL", Path(__file__))
    buf = BytesIO()
    Image.fromarray(np.zeros((128, 128, 3), dtype="uint8")).save(buf, "JPEG")
    with TestClient(create_app(mqtt_enabled=False)) as client, client.websocket_connect("/dms/ws") as ws:
        assert ws.receive_json()["ready"]
        ws.send_bytes(buf.getvalue())
        assert ws.receive_json()["behavior"] == "talking_phone"


def test_behavior_recalibration_clears_history(monkeypatch):
    monkeypatch.setenv("DRIVER_BEHAVIOR_ONNX", "fake")
    fusion = BehaviorFusion()
    fusion.mapping = {"turning": "dangerous"}
    fusion.predict = lambda rgb: {"behavior": "turning", "confidence": 1.0}
    fusion.tracker = BehaviorTracker(clock=iter([0, 1, 2]).__next__)
    for _ in range(3):
        result = fusion.apply({"level": "normal"}, None, ALERT)
    assert result["level"] == "distracted"
    fusion.reset()
    assert fusion.apply({"level": "normal"}, None, ALERT)["level"] == "normal"
