import importlib.util
import io
import json
import math
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cockpit import protocol as P
from cockpit.edge.audio import decode_audio, prepare_waveform
from cockpit.edge.server import create_app
from cockpit.edge.speech_emotion import SPEECH_LABELS, SpeechEmotionClassifier

spec = importlib.util.spec_from_file_location('train_speech_emotion', Path(__file__).resolve().parents[2] / 'experiments/train_speech_emotion.py')
training = importlib.util.module_from_spec(spec)
spec.loader.exec_module(training)


def wav_bytes(seconds=.5, sample_rate=48000, stereo=True, silent=False):
    t = np.arange(int(sample_rate * seconds)) / sample_rate
    samples = np.zeros(t.shape) if silent else .2 * np.sin(2 * math.pi * 440 * t)
    pcm = (samples * 32767).astype('<i2')
    if stereo:
        pcm = np.repeat(pcm[:, None], 2, axis=1)
    f = io.BytesIO()
    with wave.open(f, 'wb') as writer:
        writer.setnchannels(2 if stereo else 1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(pcm.tobytes())
    return f.getvalue()


def test_ravdess_filename_and_actor_split():
    result = training.parse_filename('03-01-02-02-01-01-24.wav')
    assert result['actor'] == 24 and SPEECH_LABELS[result['label']] == 'calm'
    assert training.parse_filename('03-02-02-02-01-01-24.wav') is None
    for bad in ['audio.wav', '03-01-01-02-01-01-24.wav', '03-01-09-01-01-01-24.wav']:
        with pytest.raises(ValueError):
            training.parse_filename(bad)
    samples = [{'actor': actor, 'label': label} for actor in range(1, 25) for label in range(8)]
    splits = training.split_by_actor(samples, training.actor_ids('1-16'), training.actor_ids('17-20'), training.actor_ids('21-24'))
    assert len(splits['train']) == 128
    assert {r['actor'] for r in splits['train']}.isdisjoint({r['actor'] for r in splits['test']})
    with pytest.raises(ValueError, match='互斥'):
        training.split_by_actor(samples, {1, 2}, {2, 3}, {4})
    with pytest.raises(ValueError, match='8 类'):
        training.split_by_actor([{'actor': n, 'label': 0} for n in (1, 2, 3)], {1}, {2}, {3})


def test_discovery_rejects_duplicate_recordings(tmp_path):
    name = '03-01-02-01-01-01-01.wav'
    (tmp_path / name).touch()
    assert len(training.discover_samples(tmp_path)) == 1
    (tmp_path / 'copy').mkdir()
    (tmp_path / 'copy' / name).touch()
    with pytest.raises(ValueError, match='重复'):
        training.discover_samples(tmp_path)


def test_macro_metrics_include_minority_class_failures():
    result = training.classification_metrics(list(range(8)), [0] * 8)
    assert result['accuracy'] == .125
    assert result['balanced_accuracy'] == .125
    assert result['macro_f1'] < result['accuracy']
    assert result['per_class']['calm']['support'] == 1
    assert len(result['confusion_matrix']) == 8


def test_audio_resampling_duration_silence_and_shared_crop(tmp_path):
    path = tmp_path / 'stereo.wav'
    path.write_bytes(wav_bytes())
    x = decode_audio(str(path), 16000, max_seconds=1)
    assert x.dtype == np.float32 and x.ndim == 1 and len(x) == 8000
    assert np.max(np.abs(x)) > .1
    with pytest.raises(ValueError, match='不得超过'):
        decode_audio(str(path), 16000, max_seconds=.25)
    assert np.array_equal(prepare_waveform(x, 16000, .25), x[2000:6000])
    for bad, message in [(np.zeros(16000), '静音'), (np.ones(100), '过短'), (np.array([np.nan] * 8000), '有限')]:
        with pytest.raises(ValueError, match=message):
            prepare_waveform(bad, 16000, 8)
    path.write_bytes(b'not audio')
    with pytest.raises(ValueError, match='解码'):
        decode_audio(str(path))


def test_api_invalid_inputs_and_unconfigured_model(monkeypatch):
    monkeypatch.delenv('SPEECH_EMOTION_MODEL', raising=False)
    with TestClient(create_app(mqtt_enabled=False)) as client:
        health = client.get('/health').json()['speech_emotion']
        assert health == {'configured': False, 'model_exists': False, 'loaded': False, 'model_path': None}
        assert client.post('/emotion/speech').status_code == 422
        for body in (b'', b'bad audio', wav_bytes(.1), wav_bytes(silent=True)):
            response = client.post('/emotion/speech', files={'audio': ('a.wav', body)})
            assert response.status_code == 400, response.text
        assert client.post('/emotion/speech?seat=roof', files={'audio': ('a.wav', wav_bytes())}).status_code == 400
        assert client.post('/emotion/speech', files={'audio': ('a.wav', b'x' * (10 * 1024 * 1024 + 1))}).status_code == 413
        response = client.post('/emotion/speech', files={'audio': ('a.wav', wav_bytes())})
        assert response.status_code == 503 and 'SPEECH_EMOTION_MODEL' in response.json()['detail']


def test_api_temporary_file_cleanup_and_separate_mqtt_topic(monkeypatch):
    from cockpit import bus
    published, paths = [], []
    class FakeNode:
        def __init__(self, name):
            self.host, self.port, self.status_topic = 'localhost', 1883, P.AGENT_STATUS.format(name=name)
            self.client = SimpleNamespace(connect_async=lambda *a, **kw: None, loop_start=lambda: None,
                                          loop_stop=lambda: None, disconnect=lambda: None, is_connected=lambda: True)
        def on(self, pattern):
            return lambda fn: fn
        def publish(self, topic, payload, **kwargs):
            published.append((topic, dict(payload)))
    monkeypatch.setattr(bus, 'AgentNode', FakeNode)
    def classify(self, path):
        paths.append(Path(path))
        assert paths[-1].read_bytes() == b'fake audio'
        return {'emotion': 'calm', 'confidence': .9, 'scores': {'calm': .9}, 'modality': 'speech'}
    monkeypatch.setattr(SpeechEmotionClassifier, 'classify', classify)
    with TestClient(create_app(mqtt_enabled=True)) as client:
        response = client.post('/emotion/speech?seat=rear_left', files={'audio': ('a.wav', b'fake audio')})
        assert response.status_code == 200
        result = response.json()
        assert result['emotion'] == 'calm' and result['seat'] == 'rear_left' and result['mqtt'] is True
        assert not paths[-1].exists()
        assert published[-1][0] == P.PASSENGER_SPEECH_EMOTION
        assert not any(topic == P.PASSENGER_EMOTION for topic, _ in published)
        count = len(published)
        assert client.post('/emotion/speech?publish_result=false', files={'audio': ('a.wav', b'fake audio')}).status_code == 200
        assert len(published) == count and not paths[-1].exists()
        def broken(self, path):
            paths.append(Path(path))
            raise RuntimeError('model unavailable')
        monkeypatch.setattr(SpeechEmotionClassifier, 'classify', broken)
        assert client.post('/emotion/speech', files={'audio': ('a.wav', b'fake audio')}).status_code == 503
        assert not paths[-1].exists()


def test_training_checkpoint_can_be_loaded_by_real_api(tmp_path, monkeypatch):
    """用极小的随机 Wav2Vec2 和合成波形验证产物兼容；不代表 RAVDESS 模型精度。"""
    import os
    import subprocess
    import sys
    torch = pytest.importorskip('torch')
    transformers = pytest.importorskip('transformers')
    base = tmp_path / 'tiny-base'
    config = transformers.Wav2Vec2Config(
        hidden_size=16, num_hidden_layers=1, num_attention_heads=2, intermediate_size=32,
        conv_dim=(8, 8, 8), conv_stride=(5, 4, 4), conv_kernel=(10, 8, 4),
        num_conv_pos_embeddings=8, num_conv_pos_embedding_groups=2,
        classifier_proj_size=8, num_labels=8, mask_time_prob=0, feat_extract_norm='layer')
    torch.manual_seed(0)
    transformers.Wav2Vec2ForSequenceClassification(config).save_pretrained(base, safe_serialization=True)
    transformers.Wav2Vec2FeatureExtractor(sampling_rate=16000, return_attention_mask=True).save_pretrained(base)
    data = tmp_path / 'audio'
    for actor in (1, 17, 21):
        folder = data / f'Actor_{actor:02}'
        folder.mkdir(parents=True)
        for emotion in range(1, 9):
            (folder / f'03-01-{emotion:02}-01-01-01-{actor:02}.wav').write_bytes(wav_bytes())
    out = tmp_path / 'run'
    script = Path(training.__file__)
    run = subprocess.run([sys.executable, str(script), '--data', str(data), '--out', str(out),
                          '--base-model', str(base), '--epochs', '1', '--batch-size', '4', '--device', 'cpu',
                          '--head-only', '--lr', '.001', '--max-seconds', '.5'],
                         capture_output=True, text=True, timeout=60,
                         env={**os.environ, 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1'})
    assert run.returncode == 0, run.stdout + run.stderr
    assert (out / 'best' / 'model.safetensors').is_file()
    report = json.loads((out / 'metrics.json').read_text())
    assert report['actors'] == {'train': [1], 'val': [17], 'test': [21]}
    assert sum(sum(row) for row in report['test']['confusion_matrix']) == 8
    assert list(report['test']['per_class']) == list(SPEECH_LABELS)
    monkeypatch.setenv('SPEECH_EMOTION_MODEL', str(out / 'best'))
    with TestClient(create_app(mqtt_enabled=False)) as client:
        assert not client.get('/health').json()['speech_emotion']['loaded']
        response = client.post('/emotion/speech?publish_result=false', files={'audio': ('a.wav', wav_bytes(1))})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result['emotion'] in SPEECH_LABELS and set(result['scores']) == set(SPEECH_LABELS)
        assert abs(sum(result['scores'].values()) - 1) < .001
        assert result['sample_rate'] == 16000 and result['used_audio_s'] == .5 and result['truncated']
        assert result['modality'] == 'speech' and result['mqtt'] is False
        assert client.get('/health').json()['speech_emotion']['loaded']
    path = out / 'best' / 'speech_emotion_meta.json'
    meta = json.loads(path.read_text())
    meta['labels'] = list(reversed(SPEECH_LABELS))
    path.write_text(json.dumps(meta))
    with pytest.raises(RuntimeError, match='类别'):
        SpeechEmotionClassifier(out / 'best')._load()
