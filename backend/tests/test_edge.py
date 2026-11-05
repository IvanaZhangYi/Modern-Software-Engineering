import pytest

from cockpit import cloud_llm
from cockpit.edge.server import crop_box, normalize_label, softmax
from cockpit.edge.image_preprocess import image_to_tensor


def test_crop_box_margin_and_clamp():
    assert crop_box([10, 110], [20, 220], 640, 480, margin=0.1) == (0, 0, 120, 240)
    assert crop_box([600, 700], [400, 500], 640, 480, margin=0) == (600, 400, 640, 480)


def test_softmax_and_labels():
    p = softmax([1.0, 1.0, 1.0])
    assert abs(p.sum() - 1) < 1e-9 and abs(p[0] - 1 / 3) < 1e-9
    assert normalize_label("Happiness") == "happiness"


@pytest.mark.parametrize("grayscale", [False, True])
def test_onnx_image_preprocessing_matches_training_validation(grayscale):
    import numpy as np
    from PIL import Image
    from torchvision import transforms

    rgb = np.random.default_rng(7).integers(0, 256, (53, 67, 3), dtype=np.uint8)
    meta = {"img_size": 128, "grayscale": grayscale,
            "mean": [0.485, 0.456, 0.406], "std": [0.229, 0.224, 0.225]}
    steps = [transforms.Grayscale(num_output_channels=3)] if grayscale else []
    expected = transforms.Compose(steps + [transforms.Resize((128, 128)), transforms.ToTensor(),
                                          transforms.Normalize(meta["mean"], meta["std"])])(Image.fromarray(rgb))
    np.testing.assert_allclose(image_to_tensor(rgb, meta), expected.numpy(), atol=1e-6)


def test_health_without_mqtt():
    TestClient = pytest.importorskip("fastapi.testclient").TestClient
    from cockpit.edge.server import create_app
    with TestClient(create_app(mqtt_enabled=False)) as c:
        r = c.get("/health").json()
        assert r["ok"] and r["mqtt"] is False
        assert c.post("/asr", files={"audio": ("a.webm", b"")}).status_code == 400
        assert c.post("/emotion/face", files={"image": ("a.jpg", b"not an image")}).status_code == 400


def test_sanitize_llm_actions():
    acts = cloud_llm.sanitize_actions([
        {"device": "hvac", "action": "set_temp", "value": 40},          # 截断到 30
        {"device": "hvac", "action": "set_temp", "value": 20},          # 同一设置项重复，丢弃
        {"device": "radio", "action": "volume", "value": 3},            # 未知设备，丢弃
        {"device": "media", "action": "playlist", "value": "rock"},     # 非法取值，丢弃
        {"device": "media", "action": "playlist", "value": "light"},
        "garbage",
    ])
    assert acts == [{"device": "hvac", "action": "set_temp", "value": 30.0},
                    {"device": "media", "action": "playlist", "value": "light"}]
    assert cloud_llm.sanitize_actions(None) == []


def test_llm_fallback_without_key_and_on_error(monkeypatch):
    state = {"hvac.fan": 3, "media.volume": 12}
    r = cloud_llm.understand("有点闷，想安静一会儿", state, cfg={**cloud_llm.config(), "api_key": ""})
    assert r["source"] == "fallback" and r["error"]
    keys = {(a["device"], a["action"]): a["value"] for a in r["actions"]}
    assert keys == {("hvac", "air_mode"): "fresh", ("hvac", "fan"): 5, ("media", "volume"): 4}

    def boom(*a, **k):
        raise TimeoutError("timeout")
    monkeypatch.setattr(cloud_llm, "call_llm", boom)
    r = cloud_llm.understand("想放松一下", state, cfg={**cloud_llm.config(), "api_key": "x"})
    assert r["source"] == "fallback" and "TimeoutError" in r["error"]
    assert r["actions"] == [{"device": "media", "action": "playlist", "value": "light"}]


def test_llm_cloud_result_is_sanitized(monkeypatch):
    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content":
                    '```json\n{"actions":[{"device":"hvac","action":"fan","value":9},'
                    '{"device":"door","action":"open","value":true}],"reply":"好的"}\n```'}}]}
    import httpx
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Resp())
    r = cloud_llm.understand("风再大点", {}, cfg={**cloud_llm.config(), "api_key": "x"})
    assert r["source"] == "cloud" and r["actions"] == [{"device": "hvac", "action": "fan", "value": 7}]
