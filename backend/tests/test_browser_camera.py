from types import SimpleNamespace

import pytest

from cockpit import protocol as P
from cockpit.edge import dms as D
from cockpit.edge.server import create_app
from cockpit.simulator import Simulator


def jpeg():
    import cv2
    import numpy as np
    return cv2.imencode('.jpg', np.zeros((48, 64, 3), dtype=np.uint8))[1].tobytes()


@pytest.fixture
def observation(monkeypatch):
    values = {'ear': .3, 'mar': .0, 'gaze': 0.0}
    monkeypatch.setattr(D, 'landmark_metrics', lambda pts: dict(values))
    monkeypatch.setattr(D, 'euler_from_matrix', lambda matrix: tuple(matrix))
    face = SimpleNamespace(face_landmarks=[[SimpleNamespace(x=.5, y=.5)]],
                           facial_transformation_matrixes=[(0, 0, 0)])
    return values, face


def test_browser_calibrates_then_detects_closed_eyes(tmp_path, observation):
    values, face = observation
    dms = D.BrowserDms(tmp_path / 'model')
    for t in (10, 10.75, 11.5, 12.25):
        result = dms.observe(face, 640, 480, t)
        assert result['calibrating'] and 'level' not in result
    result = dms.observe(face, 640, 480, 13)
    assert result['level'] == 'normal' and not result['calibrating']
    assert result['ear_threshold'] == .21
    values['ear'] = .05
    dms.observe(face, 640, 480, 13.2)
    result = dms.observe(face, 640, 480, 14.8)
    assert result['level'] == 'asleep' and result['alert'] == 'urgent'
    assert result['simulated'] is False and result['source'] == 'browser'
    dms.reset()
    assert dms.observe(face, 640, 480, 15)['calibrating']


def test_no_face_restarts_calibration_and_triggers_distraction_after_calibration(tmp_path, observation):
    _, face = observation
    absent = SimpleNamespace(face_landmarks=[])
    dms = D.BrowserDms(tmp_path / 'model')
    dms.observe(face, 640, 480, 10)
    waiting = dms.observe(absent, 640, 480, 12)
    assert waiting['calibrating'] and waiting['progress'] == 0
    for t in (13, 14, 15, 16, 17):
        dms.observe(face, 640, 480, t)
    dms.observe(absent, 640, 480, 18)
    assert dms.observe(absent, 640, 480, 20.1)['level'] == 'distracted'


def test_long_frame_gap_requires_new_calibration(tmp_path, monkeypatch):
    import numpy as np
    import mediapipe as mp
    ticks = iter([10.0, 10.2, 12.0])
    monkeypatch.setattr(D.time, 'monotonic', lambda: next(ticks))
    monkeypatch.setattr(mp, 'Image', lambda **kw: None)
    dms = D.BrowserDms(tmp_path / 'model')
    stamps = []
    dms.landmarker = SimpleNamespace(detect_for_video=lambda image, ts: stamps.append(ts))
    monkeypatch.setattr(dms, 'observe', lambda *a: {})
    dms.process(np.zeros((2, 2, 3), dtype=np.uint8))
    first_sm = dms.sm
    dms.process(np.zeros((2, 2, 3), dtype=np.uint8))
    assert dms.sm is first_sm
    dms.process(np.zeros((2, 2, 3), dtype=np.uint8))
    assert dms.sm is not first_sm and stamps == sorted(set(stamps))


def test_websocket_frames_calibration_exclusive_owner_and_cleanup(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(D.BrowserDms, 'process', lambda self, rgb, grip: {
        'level': 'normal', 'face': True, 'calibrating': False, 'simulated': False})
    resets = []
    original_reset = D.BrowserDms.reset
    def reset(self):
        resets.append(1)
        original_reset(self)
    monkeypatch.setattr(D.BrowserDms, 'reset', reset)
    with TestClient(create_app(mqtt_enabled=False)) as client:
        with client.websocket_connect('/dms/ws') as ws:
            assert ws.receive_json()['ready']
            assert client.get('/health').json()['dms_active']
            with client.websocket_connect('/dms/ws') as second:
                assert '已被' in second.receive_json()['error']
            ws.send_bytes(jpeg())
            result = ws.receive_json()
            assert result['level'] == 'normal' and result['mqtt'] is False
            ws.send_text('calibrate')
            assert ws.receive_json()['calibrating']
            assert len(resets) == 2
            ws.send_bytes(b'bad image')
            assert '解码' in ws.receive_json()['error']
        assert not client.get('/health').json()['dms_active']
        with client.websocket_connect('/dms/ws') as ws:
            assert ws.receive_json()['ready']


def test_camera_image_validation_and_passenger_results(monkeypatch):
    from fastapi.testclient import TestClient
    from cockpit.edge.server import EmotionClassifier, FaceDetector
    monkeypatch.setattr(FaceDetector, 'detect', lambda self, rgb: (1, 1, 20, 20))
    monkeypatch.setattr(EmotionClassifier, 'classify', lambda self, rgb: {
        'emotion': 'happiness', 'confidence': .9, 'scores': {'happiness': .9}})
    with TestClient(create_app(mqtt_enabled=False)) as client:
        for data in (b'', b'bad image', b'x' * (2 * 1024 * 1024 + 1)):
            assert client.post('/emotion/face', files={'image': ('a.jpg', data)}).status_code == 400
        result = client.post('/emotion/face', files={'image': ('a.jpg', jpeg())}).json()
        assert result['face'] and result['emotion'] == 'happiness' and result['mqtt'] is False
        monkeypatch.setattr(FaceDetector, 'detect', lambda self, rgb: None)
        result = client.post('/emotion/face', files={'image': ('a.jpg', jpeg())}).json()
        assert result['face'] is False and 'emotion' not in result
        monkeypatch.setattr(FaceDetector, 'detect', lambda self, rgb: (_ for _ in ()).throw(RuntimeError('缺少模型')))
        assert client.post('/emotion/face', files={'image': ('a.jpg', jpeg())}).status_code == 503


def test_simulator_yields_to_camera_and_resumes_on_close_or_expiry(monkeypatch):
    from cockpit import simulator
    now = [10.0]
    monkeypatch.setattr(simulator.time, 'monotonic', lambda: now[0])
    published = []
    sim = Simulator(SimpleNamespace(publish=lambda topic, payload: published.append((topic, payload))))
    sim.publish_driver()
    assert published[-1][0] == P.DRIVER_STATE
    published.clear()
    sim.on_dms_status({'active': True})
    sim.publish_driver()
    sim.load('fatigue')
    assert not any(t == P.DRIVER_STATE for t, _ in published)
    sim.on_dms_status({'active': False})
    assert published[-1][0] == P.DRIVER_STATE
    published.clear()
    sim.on_real_driver({'simulated': False})
    now[0] = 14.9
    sim.publish_driver()
    assert not published
    now[0] = 15.1
    sim.publish_driver()
    assert published[-1][1]['simulated']


@pytest.mark.parametrize('endpoint,field', [('/emotion/face', 'image'), ('/asr', 'audio'), ('/emotion/speech', 'audio')])
def test_slow_other_models_do_not_block_driver_camera(monkeypatch, endpoint, field):
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from cockpit.edge.server import AsrEngines, FaceDetector
    from cockpit.edge.speech_emotion import SpeechEmotionClassifier
    started, release = threading.Event(), threading.Event()

    def slow_model(*args):
        started.set()
        release.wait(timeout=4)
        return {'text': ''} if field == 'audio' else None

    monkeypatch.setattr(FaceDetector, 'detect', slow_model)
    monkeypatch.setattr(AsrEngines, 'transcribe', slow_model)
    monkeypatch.setattr(SpeechEmotionClassifier, 'classify', slow_model)
    monkeypatch.setattr(D.BrowserDms, 'process', lambda *a: {'face': False, 'calibrating': True})
    with TestClient(create_app(mqtt_enabled=False)) as client, ThreadPoolExecutor(1) as worker:
        pending = worker.submit(client.post, endpoint, files={field: ('frame.jpg', jpeg())})
        try:
            assert started.wait(2)
            t0 = time.perf_counter()
            with client.websocket_connect('/dms/ws') as ws:
                assert ws.receive_json()['ready']
                ws.send_bytes(jpeg())
                assert ws.receive_json()['calibrating']
            assert time.perf_counter() - t0 < 2
        finally:
            release.set()
        assert pending.result(timeout=2).status_code == 200
