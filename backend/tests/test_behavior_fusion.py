import pytest

from cockpit.edge import behavior_fusion as B
from cockpit.edge import dms as D
from cockpit.edge.server import DriverBehaviorClassifier, create_app


def jpeg():
    import cv2
    import numpy as np
    return cv2.imencode('.jpg', np.zeros((48, 64, 3), dtype=np.uint8))[1].tobytes()


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


@pytest.mark.parametrize('label,expected', [
    ('SafeDriving', 'safe'), ('safe_driving', 'safe'), ('SleepyDriving', 'drowsy'), ('Distracted', 'distracted'),
    ('Drinking', 'distracted'), ('texting_right', 'distracted'), ('DangerousDriving', 'dangerous'),
    ('UnsafeDriving', 'dangerous'), ('something_else', 'unknown'), ('', 'unknown'),
])
def test_label_keywords(label, expected):
    assert B.categorize(label, {}) == expected


def test_label_mapping_override_and_bad_value():
    assert B.categorize('Drinking', {'Drinking': 'safe'}) == 'safe'
    assert B.categorize('DangerousDriving', {'DangerousDriving': 'distracted'}) == 'distracted'
    assert B.categorize('Drinking', {'Drinking': 'nonsense'}) == 'unknown'


def test_env_mapping_is_read_and_invalid_json_is_ignored(monkeypatch):
    monkeypatch.setenv('DRIVER_BEHAVIOR_MAP', '{"Drinking": "safe"}')
    assert B.categorize('Drinking') == 'safe'
    monkeypatch.setenv('DRIVER_BEHAVIOR_MAP', '{not json')
    assert B.categorize('Drinking') == 'distracted'


def test_tracker_needs_sustained_high_confidence_distraction_and_has_hysteresis():
    clock = Clock()
    tr = B.BehaviorTracker(clock)

    def feed(category, conf=.9, dt=.5):
        clock.t += dt
        return tr.feed(category, conf)

    for _ in range(4):
        assert not feed('distracted')                # 单帧、跨度不到 2 s 都不生效
    assert feed('distracted') and feed('distracted')  # 持续满 2 s 才生效
    assert feed('safe')                               # 滞回：偶尔一帧安全不会解除
    for _ in range(6):
        feed('safe')
    assert not tr.active                              # 持续安全后解除


def test_low_confidence_and_non_inattentive_categories_never_activate():
    clock = Clock()
    tr = B.BehaviorTracker(clock)
    for _ in range(10):
        clock.t += .5
        assert not tr.feed('distracted', .4)          # 置信度低于 0.6
    tr.reset()
    for _ in range(10):
        clock.t += .5
        assert not tr.feed('drowsy', .95)             # 疲劳类不由行为模型接管


def test_fuse_only_upgrades_normal_and_keeps_geometry_fatigue():
    clock = Clock()
    tr = B.BehaviorTracker(clock)
    result = {'behavior': 'Distracted', 'confidence': .9}
    state = {'level': 'normal', 'score': .05}
    out = state
    for _ in range(6):
        clock.t += .5
        out = B.fuse_state(state, tr, result, {'distracted': 'reminder'})
    assert out['level'] == 'distracted' and out['distraction_source'] == 'behavior_model'
    assert out['alert'] == 'reminder' and out['behavior_category'] == 'distracted'
    tired = B.fuse_state({'level': 'tired', 'alert': 'warn'}, tr, result, {'distracted': 'reminder'})
    assert tired['level'] == 'tired' and tired['alert'] == 'warn' and tired['behavior_inattentive']


def test_classifier_failure_keeps_dms_state():
    class Broken:
        def classify(self, rgb):
            raise RuntimeError('model unavailable')
    out = B.apply_behavior(Broken(), B.BehaviorTracker(), None, {'level': 'normal'})
    assert out['level'] == 'normal' and out['behavior_error'] == 'model unavailable'


@pytest.fixture
def dms_normal(monkeypatch):
    monkeypatch.setattr(D.BrowserDms, 'process', lambda self, rgb, grip=None: {
        'level': 'normal', 'face': True, 'calibrating': False, 'simulated': False, 'source': 'browser'})


def test_websocket_without_behavior_model_is_unchanged(monkeypatch, dms_normal):
    from fastapi.testclient import TestClient
    monkeypatch.delenv('DRIVER_BEHAVIOR_ONNX', raising=False)
    with TestClient(create_app(mqtt_enabled=False)) as client, client.websocket_connect('/dms/ws') as ws:
        assert ws.receive_json()['ready']
        ws.send_bytes(jpeg())
        result = ws.receive_json()
        assert result['level'] == 'normal' and 'behavior' not in result


def test_websocket_sustained_phone_use_becomes_distracted(monkeypatch, tmp_path, dms_normal):
    from fastapi.testclient import TestClient
    model = tmp_path / 'driver.onnx'
    model.touch()
    monkeypatch.setenv('DRIVER_BEHAVIOR_ONNX', str(model))
    monkeypatch.setattr(B, 'MIN_SPAN_S', 0.0)         # 测试里不等真实的 2 秒
    monkeypatch.setattr(DriverBehaviorClassifier, 'classify', lambda self, rgb: {
        'behavior': 'Distracted', 'confidence': .92, 'scores': {'Distracted': .92}})
    with TestClient(create_app(mqtt_enabled=False)) as client, client.websocket_connect('/dms/ws') as ws:
        assert ws.receive_json()['ready']
        for _ in range(3):
            ws.send_bytes(jpeg())
            result = ws.receive_json()
        assert result['level'] == 'distracted' and result['distraction_source'] == 'behavior_model'
        assert result['behavior'] == 'Distracted' and result['behavior_inattentive'] is True
        ws.send_text('calibrate')
        assert ws.receive_json()['calibrating']


def test_websocket_model_failure_does_not_break_dms(monkeypatch, tmp_path, dms_normal):
    from fastapi.testclient import TestClient
    model = tmp_path / 'driver.onnx'
    model.touch()
    monkeypatch.setenv('DRIVER_BEHAVIOR_ONNX', str(model))

    def broken(self, rgb):
        raise RuntimeError('onnx load failed')
    monkeypatch.setattr(DriverBehaviorClassifier, 'classify', broken)
    with TestClient(create_app(mqtt_enabled=False)) as client, client.websocket_connect('/dms/ws') as ws:
        assert ws.receive_json()['ready']
        ws.send_bytes(jpeg())
        result = ws.receive_json()
        assert result['level'] == 'normal' and 'onnx load failed' in result['behavior_error']
