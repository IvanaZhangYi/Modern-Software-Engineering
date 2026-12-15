"""浏览器逐帧驾驶员监测；每条 WebSocket 独立标定，不在服务器打开摄像头。"""

import time

from .behavior_fusion import BehaviorFusion

from ..agents.driver_monitor import (
    ALERT, DmsConfig, DmsFrame, DriverStateMachine, PoseCalibrator,
    _make_landmarker, euler_from_matrix, landmark_metrics,
)


class BrowserDms:
    def __init__(self, model_path):
        self.model_path = model_path
        self.landmarker = None
        self.last_ms = 0
        self.last_frame = None
        self.behavior = BehaviorFusion()
        self.reset()

    def reset(self):
        self.behavior.reset()
        self.cfg = DmsConfig()
        self.sm = DriverStateMachine(self.cfg)
        self.calib = PoseCalibrator(3.0)

    def process(self, rgb, grip=None):
        import mediapipe as mp
        if self.landmarker is None:
            if not self.model_path.exists():
                raise RuntimeError("缺少 face_landmarker.task，请按 README 下载人脸模型")
            self.landmarker = _make_landmarker(self.model_path)
        now = time.monotonic()
        # 网络停顿不能被计入连续闭眼、分心或 PERCLOS 时间。
        if self.last_frame is not None and now - self.last_frame > 1.0:
            self.reset()
        self.last_frame = now
        stamp = max(self.last_ms + 1, int(now * 1000))
        self.last_ms = stamp
        t0 = time.perf_counter()
        res = self.landmarker.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), stamp)
        state = self.observe(res, rgb.shape[1], rgb.shape[0], now, grip)
        state["infer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return state

    def observe(self, res, width, height, now, grip=None):
        face = bool(res.face_landmarks)
        metrics = None
        if face:
            metrics = landmark_metrics([(p.x * width, p.y * height) for p in res.face_landmarks[0]])
            if not res.facial_transformation_matrixes:
                raise RuntimeError("人脸模型未返回头部姿态，请检查模型文件")
            pitch, yaw, _ = euler_from_matrix(res.facial_transformation_matrixes[0])
            self.calib.feed(now, pitch, yaw, metrics["ear"])
        elif self.calib.base is None:
            self.calib = PoseCalibrator(3.0)

        common = {"face": face, "source": "browser", "simulated": False, "ts": int(time.time() * 1000)}
        if self.calib.base is None:
            progress = min(99, int((now - self.calib.start) / 3 * 100)) if self.calib.start else 0
            return {**common, "calibrating": True, "progress": progress}

        bp, by, be = self.calib.base
        self.cfg.ear_closed = round(min(0.25, max(0.12, be * 0.7)), 3)
        if grip:
            self.sm.update_grip(now, grip.get("left_n"), grip.get("right_n"))
        obs = (DmsFrame(now, True, metrics["ear"], metrics["mar"], pitch - bp, yaw - by, metrics["gaze"])
               if face else DmsFrame(now, face=False))
        state = dict(self.sm.update(obs))
        return {**state, **common, "calibrating": False, "progress": 100,
                "alert": ALERT[state["level"]], "ear_threshold": self.cfg.ear_closed}

    def close(self):
        if self.landmarker:
            self.landmarker.close()
            self.landmarker = None
