"""边缘推理服务（FastAPI）：驾驶员监测、语音转写和乘客表情，结果发布到 MQTT。

接口：
- WS   /dms/ws         浏览器 JPEG 帧 → 标定 / 疲劳 / 分心，发布到 cabin/state/driver
- POST /asr            上传音频（浏览器 MediaRecorder 的 webm/ogg、wav、mp3 均可）
                       参数 engine=whisper|sensevoice，compute_type=int8|float32
                       返回文本和耗时，并把文本发布到 cabin/input/utterance
- POST /emotion/face   上传图片 → 人脸检测（复用 DMS 的 Face Landmarker 模型）→ 表情分类
                       返回情绪和耗时，并发布到 cabin/state/passenger_emotion
- POST /emotion/speech 上传音频 → 本地 RAVDESS 八类语音情绪模型
                       发布到 cabin/state/passenger_speech_emotion；publish_result=false 仅返回结果
- POST /behavior/driver 上传驾驶舱整帧图片 → 本地 Revitsone MobileViT 驾驶行为分类（DRIVER_BEHAVIOR_ONNX）
                       发布到 cabin/state/driver_behavior；publish_result=false 仅返回结果
- GET  /health         各模型加载状态和 MQTT 连接状态

表情分类模型（环境变量 EMOTION_BACKEND）：
- emotiefflib（默认）：EmotiEffLib 的 ONNX 模型 enet_b0_8_best_vgaf，首次使用时下载到 ~/.emotiefflib
- onnx：加载第 6 步训练导出的模型，EMOTION_ONNX=模型路径，同名 .json 里写 labels / img_size / mean / std

驾驶行为：DRIVER_BEHAVIOR_ONNX=backend/models/driver_behavior_mvit_xxs_128.onnx（同名 .json 写 labels / img_size / mean / std）；
未配置时接口返回 503。当前只发布分类结果，尚未并入 DMS 的疲劳 / 分心判定。

语音情绪：SPEECH_EMOTION_MODEL=<train_speech_emotion.py 输出目录>/best；未配置时接口返回 503。

运行：uvicorn cockpit.edge.server:app --port 8000（或 python -m cockpit.edge.server）
"""

import asyncio
import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from .. import protocol as P
from .audio import decode_audio
from .speech_emotion import SpeechEmotionClassifier

log = logging.getLogger(__name__)

FACE_MODEL = Path(os.environ.get(
    "FACE_LANDMARKER", Path(__file__).resolve().parents[2] / "models" / "face_landmarker.task"))
ASR_MODEL = os.environ.get("ASR_MODEL", "tiny")          # faster-whisper 模型名或本地目录
ASR_COMPUTE = os.environ.get("ASR_COMPUTE_TYPE", "int8")
ASR_PROMPT = os.environ.get("ASR_PROMPT", "以下是普通话的句子，使用简体中文。")   # 可写入座舱指令词汇，见 README


def clean_asr_text(text: str) -> str:
    """去掉汉字 / 数字之间多余的空格和顿号。词汇提示会让 Whisper 把话断成"主驾、温度、调到、二十六度"，
    指令解析器按连续文字匹配，断开后会漏掉操作；句末标点保留。"""
    import re
    return re.sub(r"(?<=[\u4e00-\u9fff0-9])[\s、]+(?=[\u4e00-\u9fff0-9])", "", text)


# ================= 纯函数 =================

def crop_box(xs, ys, w: int, h: int, margin: float = 0.15) -> tuple[int, int, int, int]:
    """由人脸关键点（像素坐标）求外接框，四周留 margin 比例的边，并限制在图像内。返回 (x0, y0, x1, y1)。"""
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    mx, my = (x1 - x0) * margin, (y1 - y0) * margin
    return (max(0, int(x0 - mx)), max(0, int(y0 - my)), min(w, int(x1 + mx)), min(h, int(y1 + my)))


def softmax(xs):
    import numpy as np
    x = np.asarray(xs, dtype="float64")
    e = np.exp(x - x.max())
    return e / e.sum()


def normalize_label(label: str) -> str:
    """EmotiEffLib 的 Happiness / Sadness 等统一成 protocol.EMOTIONS 的小写形式。"""
    return label.strip().lower()


# ================= 模型封装（懒加载，首次请求时才加载） =================

class AsrEngines:
    def __init__(self):
        self.models = {}
        self.lock = threading.Lock()

    def whisper(self, compute_type: str):
        key = ("whisper", ASR_MODEL, compute_type)
        with self.lock:
            if key not in self.models:
                from faster_whisper import WhisperModel
                t = time.perf_counter()
                self.models[key] = WhisperModel(ASR_MODEL, device="cpu", compute_type=compute_type)
                log.info("faster-whisper %s (%s) 加载 %.1fs", ASR_MODEL, compute_type, time.perf_counter() - t)
            return self.models[key]

    def sensevoice(self):
        key = ("sensevoice",)
        with self.lock:
            if key not in self.models:
                try:
                    from funasr import AutoModel
                except ImportError as e:
                    raise RuntimeError("未安装 funasr，SenseVoice 不可用（pip install funasr torch torchaudio）") from e
                self.models[key] = AutoModel(model="iic/SenseVoiceSmall", disable_update=True)
            return self.models[key]

    def transcribe(self, path: str, engine: str = "whisper", compute_type: str = ASR_COMPUTE) -> dict:
        t0 = time.perf_counter()
        if engine == "sensevoice":
            model = self.sensevoice()
            t1 = time.perf_counter()
            from funasr.utils.postprocess_utils import rich_transcription_postprocess
            res = model.generate(input=path, language="zh", use_itn=True)
            text = rich_transcription_postprocess(res[0]["text"]) if res else ""
            audio_s = None
            name = "SenseVoiceSmall"
        else:
            model = self.whisper(compute_type)
            t1 = time.perf_counter()
            segments, info = model.transcribe(decode_audio(path), language="zh", beam_size=1, vad_filter=True,
                                              initial_prompt=ASR_PROMPT)
            text = clean_asr_text("".join(s.text for s in segments).strip())
            audio_s = round(info.duration, 2)
            name = f"faster-whisper-{ASR_MODEL}"
        t2 = time.perf_counter()
        return {"text": text, "engine": engine, "model": name, "compute_type": compute_type if engine == "whisper" else None,
                "audio_s": audio_s, "load_ms": round((t1 - t0) * 1000), "infer_ms": round((t2 - t1) * 1000)}


class FaceDetector:
    """用 Face Landmarker（IMAGE 模式）找人脸框，和 DMS 共用一个模型文件。"""

    def __init__(self, model_path: Path = FACE_MODEL):
        self.model_path = model_path
        self.landmarker = None
        self.lock = threading.Lock()

    def detect(self, rgb):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        with self.lock:
            if self.landmarker is None:
                if not self.model_path.exists():
                    raise RuntimeError(f"找不到人脸模型 {self.model_path}，见 README 第三步的下载命令")
                self.landmarker = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
                    base_options=BaseOptions(model_asset_path=str(self.model_path)),
                    running_mode=vision.RunningMode.IMAGE, num_faces=1))
            res = self.landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        if not res.face_landmarks:
            return None
        h, w = rgb.shape[:2]
        pts = res.face_landmarks[0]
        return crop_box([p.x * w for p in pts], [p.y * h for p in pts], w, h)


class EmotionClassifier:
    def __init__(self, backend: str | None = None):
        self.backend = backend or os.environ.get("EMOTION_BACKEND", "emotiefflib")
        self.model = None
        self.name = None
        self.lock = threading.Lock()

    def _load(self):
        if self.backend == "onnx":
            import onnxruntime as ort
            path = Path(os.environ["EMOTION_ONNX"])
            meta = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
            self.model = (ort.InferenceSession(str(path), providers=["CPUExecutionProvider"]), meta)
            self.name = path.name
        else:
            from emotiefflib.facial_analysis import EmotiEffLibRecognizer
            self.model = EmotiEffLibRecognizer(engine="onnx", model_name="enet_b0_8_best_vgaf")
            self.name = "EmotiEffLib enet_b0_8_best_vgaf (ONNX)"

    def classify(self, face_rgb) -> dict:
        with self.lock:
            if self.model is None:
                self._load()
            if self.backend == "onnx":
                from .image_preprocess import image_to_tensor
                sess, meta = self.model
                x = image_to_tensor(face_rgb, meta)[None]
                logits = sess.run(None, {sess.get_inputs()[0].name: x})[0][0]
                probs, labels = softmax(logits), meta["labels"]
            else:
                _, probs = self.model.predict_emotions(face_rgb, logits=False)
                probs = probs[0]
                labels = [self.model.idx_to_emotion_class[i] for i in range(len(probs))]
        scores = {normalize_label(lb): round(float(p), 3) for lb, p in zip(labels, probs)}
        best = max(scores, key=scores.get)
        return {"emotion": best, "confidence": scores[best], "scores": scores}


class DriverBehaviorClassifier:
    """驾驶行为图像分类（整帧，不裁脸）：与 EmotionClassifier 的 onnx 后端共用预处理和 meta 格式。"""

    def __init__(self, path: str | None = None):
        configured = path or os.environ.get("DRIVER_BEHAVIOR_ONNX")
        self.path = Path(configured) if configured else None
        self.model = None
        self.lock = threading.Lock()

    def classify(self, rgb) -> dict:
        if self.path is None:
            raise RuntimeError("未配置 DRIVER_BEHAVIOR_ONNX")
        with self.lock:
            if self.model is None:
                import onnxruntime as ort
                meta = json.loads(self.path.with_suffix(".json").read_text(encoding="utf-8"))
                self.model = (ort.InferenceSession(str(self.path), providers=["CPUExecutionProvider"]), meta)
            sess, meta = self.model
            from .image_preprocess import image_to_tensor
            logits = sess.run(None, {sess.get_inputs()[0].name: image_to_tensor(rgb, meta)[None]})[0][0]
        probs = softmax(logits)
        scores = {normalize_label(lb): round(float(p), 3) for lb, p in zip(meta["labels"], probs)}
        best = max(scores, key=scores.get)
        return {"behavior": best, "confidence": scores[best], "scores": scores}


# ================= FastAPI 应用 =================

def create_app(mqtt_enabled: bool | None = None):
    from fastapi import FastAPI, File, HTTPException, UploadFile
    from fastapi.middleware.cors import CORSMiddleware
    from starlette.websockets import WebSocket, WebSocketDisconnect
    from starlette.concurrency import run_in_threadpool

    from ..bus import AgentNode
    from .dms import BrowserDms

    if mqtt_enabled is None:
        mqtt_enabled = os.environ.get("EDGE_NO_MQTT") != "1"
    asr, faces, emotions = AsrEngines(), FaceDetector(), EmotionClassifier()
    speech_emotions = SpeechEmotionClassifier()
    behaviors = DriverBehaviorClassifier()
    node = AgentNode("edge") if mqtt_enabled else None
    driver_owner = None
    steering_grip = {}
    if node:
        @node.on(P.SENSOR.format(name="steering_grip"))
        def on_grip(topic, payload):
            steering_grip.update(payload)

    @asynccontextmanager
    async def lifespan(app):
        if node:
            node.client.connect_async(node.host, node.port, keepalive=30)
            node.client.loop_start()
        yield
        if node:
            node.publish(node.status_topic, {"name": "edge", "online": False}, retain=True, qos=1)
            time.sleep(0.2)
            node.client.loop_stop()
            node.client.disconnect()

    app = FastAPI(title="座舱边缘推理服务", lifespan=lifespan)
    # HMI（Vite 5173 端口）在浏览器里直接调用本服务；服务默认只监听 127.0.0.1
    origin_pattern = r"https?://(localhost|127\.0\.0\.1|\d+\.\d+\.\d+\.\d+)(:\d+)?"
    app.add_middleware(CORSMiddleware, allow_origin_regex=origin_pattern,
                       allow_methods=["*"], allow_headers=["*"])

    def publish(topic, payload):
        if node and node.client.is_connected():
            node.publish(topic, payload)

    @app.get("/health")
    def health():
        return {
            "ok": True,
            "mqtt": bool(node and node.client.is_connected()),
            "asr_loaded": [list(k) for k in asr.models],
            "asr_default": {"model": ASR_MODEL, "compute_type": ASR_COMPUTE},
            "face_model": str(FACE_MODEL), "face_model_exists": FACE_MODEL.exists(),
            "emotion_backend": emotions.backend, "emotion_loaded": emotions.name,
            "dms_active": driver_owner is not None,
            "driver_behavior": {"configured": behaviors.path is not None,
                                "model_exists": bool(behaviors.path and behaviors.path.exists()),
                                "loaded": behaviors.model is not None},
            "speech_emotion": {"configured": speech_emotions.path is not None,
                               "model_exists": bool(speech_emotions.path and speech_emotions.path.is_dir()),
                               "loaded": speech_emotions.model is not None,
                               "model_path": str(speech_emotions.path) if speech_emotions.path else None},
        }

    def decode_image(data):
        import cv2
        import numpy as np
        if not data or len(data) > 2 * 1024 * 1024:
            raise ValueError("图片为空或超过 2 MB，请使用 640×480 的画面")
        bgr = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            raise ValueError("无法解码图片")
        if bgr.shape[0] * bgr.shape[1] > 1920 * 1080:
            raise ValueError("图片尺寸过大，请使用 640×480 的画面")
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    @app.websocket("/dms/ws")
    async def driver_camera(ws: WebSocket):
        nonlocal driver_owner
        origin = ws.headers.get("origin")
        if origin and not re.fullmatch(origin_pattern, origin):
            await ws.close(code=1008)
            return
        await ws.accept()
        if driver_owner is not None:
            await ws.send_json({"error": "驾驶员摄像头已被另一个页面使用，请先在那里关闭监测"})
            await ws.close(code=1008)
            return
        owner = uuid.uuid4().hex
        driver_owner = owner
        dms = BrowserDms(FACE_MODEL)

        def heartbeat(active=True, calibrating=False):
            publish(P.DMS_STATUS, {"active": active, "calibrating": calibrating,
                                   "source": "browser", "session_id": owner})

        try:
            await ws.send_json({"ready": True})
            from .behavior_fusion import BehaviorTracker, apply_behavior
            tracker = BehaviorTracker()   # 驾驶行为模型只在配置了 DRIVER_BEHAVIOR_ONNX 时参与
            while True:
                # 空闲连接释放模型和数据源，避免关页 / 断网后继续占用。
                message = await asyncio.wait_for(ws.receive(), timeout=5.0)
                if message["type"] == "websocket.disconnect":
                    break
                if message.get("text"):
                    if message["text"] == "calibrate":
                        dms.reset()
                        tracker.reset()
                        await ws.send_json({"calibrating": True, "progress": 0})
                    else:
                        raise ValueError("不支持的摄像头指令")
                    continue
                rgb = await run_in_threadpool(decode_image, message.get("bytes"))
                result = await run_in_threadpool(dms.process, rgb, dict(steering_grip))
                if behaviors.path is not None and not result.get("calibrating"):
                    from ..agents.driver_monitor import ALERT
                    result = await run_in_threadpool(apply_behavior, behaviors, tracker, rgb, result, ALERT)
                heartbeat(calibrating=result.get("calibrating", False))
                if not result.get("calibrating"):
                    publish(P.DRIVER_STATE, dict(result))
                await ws.send_json({**result, "mqtt": bool(node and node.client.is_connected())})
        except WebSocketDisconnect:
            pass
        except asyncio.TimeoutError:
            await ws.close(code=1000, reason="摄像头画面传输超时，请重新开启")
        except (ValueError, RuntimeError, ImportError) as e:
            await ws.send_json({"error": str(e)})
            await ws.close(code=1011)
        except Exception:
            log.exception("浏览器驾驶员监测失败")
            await ws.send_json({"error": "驾驶员识别失败，请检查边缘服务日志后重试"})
            await ws.close(code=1011)
        finally:
            await run_in_threadpool(dms.close)
            if driver_owner == owner:
                driver_owner = None
                heartbeat(False)

    @app.post("/asr")
    async def transcribe(audio: UploadFile = File(...), engine: str = "whisper", compute_type: str = ASR_COMPUTE,
                         seat: str = "front_passenger", publish_text: bool = True):
        if engine not in ("whisper", "sensevoice") or compute_type not in ("int8", "float32", "int8_float32"):
            raise HTTPException(400, "engine 只能是 whisper/sensevoice，compute_type 只能是 int8/float32")
        data = await audio.read()
        if not data:
            raise HTTPException(400, "音频为空")
        suffix = Path(audio.filename or "a.webm").suffix or ".webm"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(data)
            path = f.name
        t0 = time.perf_counter()
        try:
            result = await run_in_threadpool(asr.transcribe, path, engine, compute_type)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except RuntimeError as e:
            raise HTTPException(501, str(e))
        finally:
            os.unlink(path)
        result["total_ms"] = round((time.perf_counter() - t0) * 1000)
        if publish_text and result["text"]:
            publish(P.UTTERANCE, {"text": result["text"], "seat": seat, "source": "asr",
                                  "asr": {k: result[k] for k in ("model", "compute_type", "infer_ms")}})
        return result

    @app.post("/emotion/speech")
    async def emotion_speech(audio: UploadFile = File(...), seat: str = "front_passenger", publish_result: bool = True):
        if seat not in ("driver", "front_passenger", "rear_left", "rear_right"):
            raise HTTPException(400, "seat 只能是 driver/front_passenger/rear_left/rear_right")
        data = await audio.read(10 * 1024 * 1024 + 1)
        if not data:
            raise HTTPException(400, "音频为空")
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(413, "音频不得超过 10 MB")
        suffix = Path(audio.filename or "speech.wav").suffix or ".wav"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(data)
            path = f.name
        t0 = time.perf_counter()
        try:
            result = await run_in_threadpool(speech_emotions.classify, path)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except (RuntimeError, ImportError) as e:
            raise HTTPException(503, str(e))
        except Exception:
            log.exception("语音情绪推理失败")
            raise HTTPException(503, "语音情绪模型推理失败，请检查服务日志")
        finally:
            os.unlink(path)
        result.update(seat=seat, total_ms=round((time.perf_counter() - t0) * 1000),
                      mqtt=bool(node and node.client.is_connected()))
        if publish_result:
            publish(P.PASSENGER_SPEECH_EMOTION, dict(result))
        return result

    @app.post("/emotion/face")
    async def emotion_face(image: UploadFile = File(...), seat: str = "front_passenger"):
        try:
            rgb = decode_image(await image.read(2 * 1024 * 1024 + 1))
        except ValueError as e:
            raise HTTPException(400, str(e))
        t0 = time.perf_counter()
        try:
            box = await run_in_threadpool(faces.detect, rgb)
        except (RuntimeError, ImportError) as e:
            raise HTTPException(503, str(e))
        t1 = time.perf_counter()
        result = {"face": box is not None, "bbox": box, "seat": seat, "detect_ms": round((t1 - t0) * 1000, 1)}
        if box:
            x0, y0, x1, y1 = box
            try:
                result.update(await run_in_threadpool(emotions.classify, rgb[y0:y1, x0:x1]))
            except Exception as e:
                log.exception("乘客表情模型加载或推理失败")
                raise HTTPException(503, f"表情模型不可用，请检查模型和依赖：{type(e).__name__}")
            result["model"] = emotions.name
        result["classify_ms"] = round((time.perf_counter() - t1) * 1000, 1)
        result["infer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        result["mqtt"] = bool(node and node.client.is_connected())
        publish(P.PASSENGER_EMOTION, dict(result))
        return result

    @app.post("/behavior/driver")
    async def behavior_driver(image: UploadFile = File(...), publish_result: bool = True):
        try:
            rgb = decode_image(await image.read(2 * 1024 * 1024 + 1))
        except ValueError as e:
            raise HTTPException(400, str(e))
        t0 = time.perf_counter()
        try:
            result = await run_in_threadpool(behaviors.classify, rgb)
        except (RuntimeError, ImportError, OSError) as e:
            raise HTTPException(503, f"驾驶行为模型不可用：{e}")
        result.update(infer_ms=round((time.perf_counter() - t0) * 1000, 1), model=behaviors.path.name,
                      mqtt=bool(node and node.client.is_connected()))
        if publish_result:
            publish(P.DRIVER_BEHAVIOR, dict(result))
        return result

    return app


def __getattr__(name):
    # uvicorn cockpit.edge.server:app 时才创建应用，单元测试导入本模块不会连接 MQTT
    if name == "app":
        globals()["app"] = create_app()
        return globals()["app"]
    raise AttributeError(name)


def main():
    import argparse

    import uvicorn

    from ..bus import setup_logging
    setup_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
