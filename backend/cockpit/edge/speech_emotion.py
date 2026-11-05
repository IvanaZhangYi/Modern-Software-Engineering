"""加载 train_speech_emotion.py 导出的本地模型，保留 RAVDESS 的八类标签。"""

import json
import os
import threading
import time
from pathlib import Path

from .audio import decode_audio, prepare_waveform

SPEECH_LABELS = ("neutral", "calm", "happiness", "sadness", "anger", "fear", "disgust", "surprise")


class SpeechEmotionClassifier:
    def __init__(self, model_path=None):
        configured = model_path if model_path is not None else os.environ.get("SPEECH_EMOTION_MODEL", "")
        self.path = Path(configured).expanduser() if configured else None
        self.model = None
        self.extractor = None
        self.meta = None
        self.lock = threading.Lock()

    def _load(self):
        if self.path is None or not self.path.is_dir():
            raise RuntimeError("未配置可用的语音情绪模型。请先运行 experiments/train_speech_emotion.py，"
                               "再设置 SPEECH_EMOTION_MODEL=<训练输出目录>/best 并重启边缘服务")
        try:
            from transformers import AutoFeatureExtractor, AutoModelForAudioClassification
        except ImportError as e:
            raise RuntimeError("缺少语音情绪依赖，请安装 backend/requirements-speech-emotion.txt") from e
        try:
            meta = json.loads((self.path / "speech_emotion_meta.json").read_text(encoding="utf-8"))
            if meta.get("labels") != list(SPEECH_LABELS) or meta.get("sample_rate") != 16000:
                raise ValueError("类别或采样率与 RAVDESS 训练协议不一致")
            if (meta.get("schema_version") != 1 or meta.get("crop") != "center"
                    or not 0.25 <= float(meta["max_seconds"]) <= 30):
                raise ValueError("模型预处理配置无效")
            extractor = AutoFeatureExtractor.from_pretrained(self.path, local_files_only=True, trust_remote_code=False)
            model = AutoModelForAudioClassification.from_pretrained(
                self.path, local_files_only=True, trust_remote_code=False, use_safetensors=True)
            labels = [model.config.id2label[i] for i in range(model.config.num_labels)]
            if labels != list(SPEECH_LABELS) or extractor.sampling_rate != meta["sample_rate"]:
                raise ValueError("权重、特征提取器和元数据的类别 / 采样率不一致")
            model.to("cpu").eval()
        except Exception as e:
            raise RuntimeError(f"无法加载语音情绪模型，请检查训练产物：{e}") from e
        self.meta, self.extractor, self.model = meta, extractor, model

    def classify(self, path: str):
        import numpy as np
        t0 = time.perf_counter()
        waveform = decode_audio(path, 16000, max_seconds=30)
        # 无模型时也应将空文件、静音和损坏音频识别为输入错误。
        prepare_waveform(waveform, 16000, 30)
        decode_ms = round((time.perf_counter() - t0) * 1000, 1)
        with self.lock:
            load_ms = 0
            if self.model is None:
                load_start = time.perf_counter()
                self._load()
                load_ms = round((time.perf_counter() - load_start) * 1000, 1)
            import torch
            t1 = time.perf_counter()
            used = prepare_waveform(waveform, 16000, self.meta["max_seconds"])
            inputs = self.extractor(used, sampling_rate=16000, return_tensors="pt", padding=True,
                                    return_attention_mask=True)
            with torch.inference_mode():
                logits = self.model(**inputs).logits[0]
                probs = logits.softmax(dim=-1).cpu().numpy()
            if len(probs) != len(SPEECH_LABELS) or not np.isfinite(probs).all():
                raise RuntimeError("语音情绪模型输出无效")
            best = int(probs.argmax())
            return {"emotion": SPEECH_LABELS[best], "confidence": round(float(probs[best]), 4),
                    "scores": {label: round(float(p), 4) for label, p in zip(SPEECH_LABELS, probs)},
                    "modality": "speech", "model": self.path.name, "base_model": self.meta.get("base_model"),
                    "dataset": "RAVDESS", "training_language": "en", "sample_rate": 16000,
                    "audio_s": round(len(waveform) / 16000, 3), "used_audio_s": round(len(used) / 16000, 3),
                    "truncated": len(used) < len(waveform), "decode_ms": decode_ms, "load_ms": load_ms,
                    "infer_ms": round((time.perf_counter() - t1) * 1000, 1)}
