from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cockpit import protocol as P
from cockpit.edge.server import DriverBehaviorClassifier, create_app


def jpeg():
    import cv2
    import numpy as np
    return cv2.imencode('.jpg', np.zeros((48, 64, 3), dtype=np.uint8))[1].tobytes()


def test_unconfigured_model_is_reported_and_returns_503(monkeypatch):
    monkeypatch.delenv('DRIVER_BEHAVIOR_ONNX', raising=False)
    with TestClient(create_app(mqtt_enabled=False)) as client:
        assert client.get('/health').json()['driver_behavior'] == {
            'configured': False, 'model_exists': False, 'loaded': False}
        assert client.post('/behavior/driver', files={'image': ('a.jpg', b'')}).status_code == 400
        assert client.post('/behavior/driver', files={'image': ('a.jpg', b'bad image')}).status_code == 400
        response = client.post('/behavior/driver', files={'image': ('a.jpg', jpeg())})
        assert response.status_code == 503 and 'DRIVER_BEHAVIOR_ONNX' in response.json()['detail']


def test_missing_model_file_returns_503_not_500(monkeypatch, tmp_path):
    monkeypatch.setenv('DRIVER_BEHAVIOR_ONNX', str(tmp_path / 'missing.onnx'))
    with TestClient(create_app(mqtt_enabled=False)) as client:
        assert client.get('/health').json()['driver_behavior']['model_exists'] is False
        assert client.post('/behavior/driver', files={'image': ('a.jpg', jpeg())}).status_code == 503


def test_result_is_published_to_its_own_topic_and_publish_can_be_disabled(monkeypatch, tmp_path):
    from cockpit import bus
    published = []

    class FakeNode:
        def __init__(self, name):
            self.host, self.port, self.status_topic = 'localhost', 1883, P.AGENT_STATUS.format(name=name)
            self.client = SimpleNamespace(connect_async=lambda *a, **kw: None, loop_start=lambda: None,
                                          loop_stop=lambda: None, disconnect=lambda: None, is_connected=lambda: True)

        def on(self, pattern):
            return lambda fn: fn

        def publish(self, topic, payload, **kwargs):
            published.append((topic, dict(payload)))

    model = tmp_path / 'driver.onnx'
    model.touch()
    monkeypatch.setenv('DRIVER_BEHAVIOR_ONNX', str(model))
    monkeypatch.setattr(bus, 'AgentNode', FakeNode)
    monkeypatch.setattr(DriverBehaviorClassifier, 'classify', lambda self, rgb: {
        'behavior': 'safe_driving', 'confidence': .9, 'scores': {'safe_driving': .9, 'texting': .1}})
    with TestClient(create_app(mqtt_enabled=True)) as client:
        result = client.post('/behavior/driver', files={'image': ('a.jpg', jpeg())}).json()
        assert result['behavior'] == 'safe_driving' and result['model'] == 'driver.onnx' and result['mqtt'] is True
        assert published[-1][0] == P.DRIVER_BEHAVIOR
        assert not any(t == P.DRIVER_STATE for t, _ in published)    # 目前不并入疲劳 / 分心判定
        count = len(published)
        assert client.post('/behavior/driver?publish_result=false',
                           files={'image': ('a.jpg', jpeg())}).status_code == 200
        assert len(published) == count
