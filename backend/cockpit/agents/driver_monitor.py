"""驾驶员状态监测智能体（DMS）：摄像头 → MediaPipe Face Landmarker → 疲劳/分心判定 → cabin/state/driver。

指标参考 e-candeloro/Driver-State-Detection：
- EAR（眼睛纵横比）：低于阈值视为闭眼；PERCLOS = 60 秒窗口内闭眼帧所占比例
- MAR（嘴部纵横比）：持续张大视为打哈欠
- 头部姿态 pitch / yaw：由 Face Landmarker 输出的面部变换矩阵求欧拉角，相对开头几秒的标定姿态计算
- 视线：虹膜在眼眶中的水平位置，偏离中心过多视为看向别处
- 方向盘握力（cabin/sensor/steering_grip）：双手握力过低视为脱手，给疲劳评分加分

判定（DriverStateMachine）：
- asleep：连续闭眼 ≥ 1.5 秒
- tired：疲劳评分 ≥ 0.4（PERCLOS、哈欠次数、点头、脱手加权）
- distracted：头部偏转 / 低头 / 视线偏离 / 检测不到人脸持续 ≥ 2 秒
- 级别升高立即生效，降低需持续 3 秒（防抖）
另外输出四级疲劳 fatigue_grade（protocol.fatigue_grade）：0 正常 / 1 轻度 / 2 中度 / 3 重度或闭眼，HMI 按级别语音提醒

指标计算和状态机都是纯函数 / 纯类，不依赖摄像头和 MQTT，见 tests/test_dms.py。

用法：
  python -m cockpit.agents.driver_monitor --source 0            # 摄像头 0
  python -m cockpit.agents.driver_monitor --source demo.mp4     # 视频文件
  python -m cockpit.agents.driver_monitor --source 0 --preview --duration 30 --log data/dms_run.jsonl
真实 DMS 运行时，仿真器要加 --no-driver（run_all --dms 会自动处理）。
"""

import argparse
import json
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .. import protocol as P

NAME = "driver_monitor"
DEFAULT_MODEL = Path(__file__).resolve().parents[2] / "models" / "face_landmarker.task"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
             "face_landmarker/float16/latest/face_landmarker.task")

# ---- MediaPipe 478 点人脸网格的关键点索引 ----
# 眼睛 6 点顺序：外眼角、上 1、上 2、内眼角、下 2、下 1（与 Soukupová 的 EAR 定义一致）
RIGHT_EYE = (33, 160, 158, 133, 153, 144)
LEFT_EYE = (362, 385, 387, 263, 373, 380)
MOUTH = (78, 308, 13, 14)        # 左嘴角、右嘴角、上唇内缘、下唇内缘
RIGHT_IRIS, LEFT_IRIS = 468, 473  # 虹膜中心（只有带虹膜的模型才有，共 478 点）


# ================= 纯函数：指标计算 =================

def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def eye_aspect_ratio(pts) -> float:
    """pts 为 6 个 (x, y)：EAR = (|p2-p6| + |p3-p5|) / (2 |p1-p4|)。睁眼约 0.25–0.35，闭眼 < 0.2。"""
    p1, p2, p3, p4, p5, p6 = pts
    width = _dist(p1, p4)
    if width <= 1e-6:
        return 0.0
    return (_dist(p2, p6) + _dist(p3, p5)) / (2.0 * width)


def mouth_aspect_ratio(pts) -> float:
    """pts 为 (左嘴角, 右嘴角, 上唇内缘, 下唇内缘)：MAR = 张口高度 / 嘴宽。闭嘴约 0–0.1，打哈欠 > 0.6。"""
    left, right, top, bottom = pts
    width = _dist(left, right)
    return 0.0 if width <= 1e-6 else _dist(top, bottom) / width


def gaze_ratio(eye_pts, iris) -> float:
    """虹膜在眼眶内的水平位置，归一化到 [-1, 1]：0 为正视，±1 为贴近眼角。"""
    outer, inner = eye_pts[0], eye_pts[3]
    width = inner[0] - outer[0]
    if abs(width) <= 1e-6:
        return 0.0
    pos = (iris[0] - outer[0]) / width  # 0..1
    return max(-1.0, min(1.0, (pos - 0.5) * 2))


def euler_from_matrix(m) -> tuple[float, float, float]:
    """面部变换矩阵（4x4 或 3x3，行优先）的旋转部分 → (pitch, yaw, roll)，单位度。"""
    r = [[m[i][j] for j in range(3)] for i in range(3)]
    sy = math.hypot(r[2][1], r[2][2])
    pitch = math.degrees(math.atan2(r[2][1], r[2][2]))
    yaw = math.degrees(math.atan2(-r[2][0], sy))
    roll = math.degrees(math.atan2(r[1][0], r[0][0]))
    return pitch, yaw, roll


def landmark_metrics(lm) -> dict:
    """lm 为 [(x, y), ...]（归一化坐标，x 已乘以宽高比也可以），返回 EAR / MAR / 视线。"""
    re = [lm[i] for i in RIGHT_EYE]
    le = [lm[i] for i in LEFT_EYE]
    ear = (eye_aspect_ratio(re) + eye_aspect_ratio(le)) / 2
    mar = mouth_aspect_ratio([lm[i] for i in MOUTH])
    gaze = None
    if len(lm) > LEFT_IRIS:
        gaze = (gaze_ratio(re, lm[RIGHT_IRIS]) + gaze_ratio(le, lm[LEFT_IRIS])) / 2
    return {"ear": ear, "mar": mar, "gaze": gaze}


class PerclosWindow:
    """滑动时间窗内闭眼时间占比（按帧间隔加权，帧率波动时也准确）。"""

    def __init__(self, window_s: float = 60.0):
        self.window_s = window_s
        self.samples: deque = deque()  # (t, closed)

    def add(self, t: float, closed: bool):
        self.samples.append((t, closed))
        while self.samples and t - self.samples[0][0] > self.window_s:
            self.samples.popleft()

    def coverage(self) -> float:
        return self.samples[-1][0] - self.samples[0][0] if len(self.samples) > 1 else 0.0

    def value(self) -> float:
        if len(self.samples) < 2:
            return 0.0
        closed = total = 0.0
        prev_t, prev_c = self.samples[0]
        for t, c in list(self.samples)[1:]:
            dt = t - prev_t
            total += dt
            if prev_c:
                closed += dt
            prev_t, prev_c = t, c
        return closed / total if total > 0 else 0.0


@dataclass
class DmsConfig:
    ear_closed: float = 0.20        # EAR 低于此值视为闭眼（--calibrate 时改为标定值 × 0.7）
    perclos_window_s: float = 60.0
    perclos_tired: float = 0.15     # PERCLOS 达到此值疲劳评分记满权重
    asleep_closed_s: float = 1.5    # 连续闭眼多久判为 asleep
    yawn_mar: float = 0.6
    yawn_min_s: float = 1.0         # 嘴张开持续多久算一次哈欠
    yawn_window_s: float = 120.0
    nod_pitch_deg: float = 20.0     # 相对标定姿态低头超过此角度
    nod_min_s: float = 0.8
    distract_yaw_deg: float = 30.0
    distract_pitch_deg: float = 25.0  # 持续低头（看手机）
    distract_gaze: float = 0.6
    distract_min_s: float = 2.0
    no_face_s: float = 2.0
    grip_low_n: float = 5.0         # 双手握力都低于此值视为脱手
    grip_low_min_s: float = 3.0
    tired_score: float = 0.4
    downgrade_hold_s: float = 3.0   # 级别降低前需持续的时间
    min_perclos_coverage_s: float = 10.0  # PERCLOS 窗口不足此时长时不参与评分


@dataclass
class DmsFrame:
    """一帧的观测；face=False 表示没检测到人脸，此时其余字段忽略。"""
    t: float
    face: bool = True
    ear: float = 0.3
    mar: float = 0.0
    pitch: float = 0.0   # 相对标定姿态，正值 = 低头
    yaw: float = 0.0     # 相对标定姿态
    gaze: float | None = 0.0


LEVEL_RANK = {lv: i for i, lv in enumerate(P.DRIVER_LEVELS)}


@dataclass
class DriverStateMachine:
    cfg: DmsConfig = field(default_factory=DmsConfig)

    def __post_init__(self):
        self.perclos = PerclosWindow(self.cfg.perclos_window_s)
        self.closed_since = None
        self.mouth_open_since = None
        self.yawn_counted = False
        self.yawns: deque = deque()
        self.nod_since = None
        self.nods: deque = deque()
        self.nod_counted = False
        self.away_since = None
        self.no_face_since = None
        self.grip_low_since = None
        self.grip_low = False
        self.level = "normal"
        self.pending = None          # (较低级别, 开始时间)，用于降级防抖
        self.last = {}

    # 方向盘握力由 MQTT 回调更新，与帧处理解耦
    def update_grip(self, t: float, left_n: float | None, right_n: float | None):
        if left_n is None or right_n is None:
            return
        if max(left_n, right_n) < self.cfg.grip_low_n:
            self.grip_low_since = self.grip_low_since or t
        else:
            self.grip_low_since = None
        self.grip_low = self.grip_low_since is not None and t - self.grip_low_since >= self.cfg.grip_low_min_s

    def _prune(self, q: deque, t: float, window: float):
        while q and t - q[0] > window:
            q.popleft()

    def update(self, f: DmsFrame) -> dict:
        c, t = self.cfg, f.t
        # ---- 闭眼 / PERCLOS ----
        closed = f.face and f.ear < c.ear_closed
        if f.face:
            self.perclos.add(t, closed)
            self.no_face_since = None
        else:
            self.no_face_since = self.no_face_since or t
        self.closed_since = (self.closed_since or t) if closed else None
        closed_s = t - self.closed_since if self.closed_since else 0.0

        # ---- 哈欠：MAR 持续高于阈值算一次 ----
        if f.face and f.mar > c.yawn_mar:
            self.mouth_open_since = self.mouth_open_since or t
            if not self.yawn_counted and t - self.mouth_open_since >= c.yawn_min_s:
                self.yawns.append(t)
                self.yawn_counted = True
        else:
            self.mouth_open_since, self.yawn_counted = None, False
        self._prune(self.yawns, t, c.yawn_window_s)

        # ---- 点头：短时低头后抬起（持续低头算分心）----
        if f.face and f.pitch > c.nod_pitch_deg:
            self.nod_since = self.nod_since or t
            if not self.nod_counted and t - self.nod_since >= c.nod_min_s:
                self.nods.append(t)
                self.nod_counted = True
        else:
            self.nod_since, self.nod_counted = None, False
        self._prune(self.nods, t, c.perclos_window_s)

        # ---- 分心：偏头 / 持续低头 / 视线偏离 / 没有人脸 ----
        away = f.face and not closed and (
            abs(f.yaw) > c.distract_yaw_deg
            or f.pitch > c.distract_pitch_deg
            or (f.gaze is not None and abs(f.gaze) > c.distract_gaze))
        self.away_since = (self.away_since or t) if away else None
        distracted = (self.away_since is not None and t - self.away_since >= c.distract_min_s) or (
            self.no_face_since is not None and t - self.no_face_since >= c.no_face_s)

        # ---- 疲劳评分 ----
        perclos = self.perclos.value() if self.perclos.coverage() >= c.min_perclos_coverage_s else 0.0
        score = (0.6 * min(1.0, perclos / c.perclos_tired)
                 + 0.15 * min(1.0, len(self.yawns) / 2)
                 + 0.1 * min(1.0, len(self.nods) / 2)
                 + (0.15 if self.grip_low else 0.0))
        score = round(min(1.0, score), 3)

        if closed_s >= c.asleep_closed_s:
            raw = "asleep"
        elif score >= c.tired_score:
            raw = "tired"
        elif distracted:
            raw = "distracted"
        else:
            raw = "normal"
        self._apply(raw, t)

        grade = P.fatigue_grade(self.level, score, closed_s, len(self.yawns))
        self.last = {
            "level": self.level,
            "fatigue_grade": grade,
            "fatigue_label": P.FATIGUE_GRADES[grade],
            "score": score,
            "perclos": round(self.perclos.value(), 3),
            "ear": round(f.ear, 3) if f.face else None,
            "mar": round(f.mar, 3) if f.face else None,
            "yaw": round(f.yaw, 1) if f.face else None,
            "pitch": round(f.pitch, 1) if f.face else None,
            "gaze": None if not f.face or f.gaze is None else round(f.gaze, 2),
            "eyes_closed_s": round(closed_s, 2),
            "yawns": len(self.yawns),
            "nods": len(self.nods),
            "hands_off": self.grip_low,
            "face": f.face,
            "raw_level": raw,
        }
        return self.last

    def _apply(self, raw: str, t: float):
        """升级立即生效；降级需持续 downgrade_hold_s，避免眨眼或短暂转头导致级别来回跳。"""
        if LEVEL_RANK[raw] >= LEVEL_RANK[self.level]:
            self.level, self.pending = raw, None
            return
        if self.pending is None or self.pending[0] != raw:
            self.pending = (raw, t)
        elif t - self.pending[1] >= self.cfg.downgrade_hold_s:
            self.level, self.pending = raw, None


ALERT = {"normal": "none", "distracted": "reminder", "tired": "reminder", "asleep": "urgent"}


class PoseCalibrator:
    """开头若干秒取头部姿态和 EAR 的中位数作为该驾驶员的基准（摄像头装在哪都能用）。"""

    def __init__(self, duration_s: float = 3.0):
        self.duration_s = duration_s
        self.start = None
        self.samples: list[tuple[float, float, float]] = []
        self.base = None  # (pitch, yaw, ear)

    def feed(self, t: float, pitch: float, yaw: float, ear: float) -> bool:
        if self.base is not None:
            return True
        self.start = self.start or t
        self.samples.append((pitch, yaw, ear))
        if t - self.start >= self.duration_s and len(self.samples) >= 5:
            cols = list(zip(*self.samples))
            self.base = tuple(sorted(c)[len(c) // 2] for c in cols)
        return self.base is not None


# ================= 摄像头 + MQTT（运行时才导入 cv2 / mediapipe） =================

def _open_source(source: str):
    import cv2
    src = int(source) if source.isdigit() else source
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        raise SystemExit(f"无法打开视频源 {source}（摄像头需在 系统设置 → 隐私与安全性 → 摄像头 中允许终端访问）")
    return cap


def _make_landmarker(model_path: Path):
    from mediapipe.tasks.python import BaseOptions, vision
    if not model_path.exists():
        raise SystemExit(f"找不到模型 {model_path}\n请先下载：curl -L -o {model_path} {MODEL_URL}")
    opts = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        output_facial_transformation_matrixes=True,
    )
    return vision.FaceLandmarker.create_from_options(opts)


def register_driver(node):
    """摄像头、网页与仿真模式共享同一套疲劳干预提案。"""
    from ..negotiation import participate
    from .environment import EnvironmentPolicy, proposals

    participate(node, NAME)
    policy = EnvironmentPolicy(float(os.environ.get("TARGET_TEMP", 24.0)))
    last_sent = 0.

    @node.on(P.PREFERENCE)
    def preference(topic, msg):
        policy.target = msg.get("preferences", {}).get("target_temp", policy.target)

    @node.on(P.SIM_RESET)
    def reset(topic, msg):
        policy.driver_level = "normal"

    @node.on(P.DRIVER_STATE)
    def monitor(topic, msg):
        nonlocal last_sent
        level = msg.get("level", "normal")
        changed = policy.driver_level != level
        policy.driver_level = level
        if level not in P.FATIGUE_LEVELS or (not changed and time.monotonic() - last_sent < 15):
            return
        last_sent = time.monotonic()
        policy.driver_light_target = P.demo_light_target(
            msg.get("light_target") if msg.get("simulated") is True else None)
        for group in proposals(policy).values():
            for req in group:
                if req["priority"] == "driver_state":
                    req["source"] = NAME
                    node.publish(P.CMD_REQUEST.format(device=req["device"]), req, qos=1)


def main():
    from ..bus import AgentNode, setup_logging

    ap = argparse.ArgumentParser(description="驾驶员状态监测（MediaPipe Face Landmarker）")
    ap.add_argument("--state-only", action="store_true", help="订阅仿真或网页驾驶状态，不打开摄像头")
    ap.add_argument("--source", default=os.environ.get("DMS_SOURCE", "0"), help="摄像头编号或视频文件路径")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--preview", action="store_true", help="弹出窗口显示检测结果（按 q 退出）")
    ap.add_argument("--duration", type=float, default=0, help="运行多少秒后退出，0 表示一直运行")
    ap.add_argument("--log", help="把每次发布的状态追加写入 JSONL 文件")
    ap.add_argument("--no-mqtt", action="store_true", help="不连接 MQTT，只在终端打印（调试用）")
    ap.add_argument("--calibrate", type=float, default=3.0, help="开头标定姿态和睁眼 EAR 的秒数，0 关闭")
    ap.add_argument("--pitch-sign", type=float, default=1.0, help="若低头时 pitch 为负，设为 -1")
    ap.add_argument("--publish-hz", type=float, default=4.0)
    args = ap.parse_args()
    setup_logging()
    if args.state_only:
        node = AgentNode(NAME)
        register_driver(node)
        node.run()
        return

    import cv2
    import mediapipe as mp

    cfg = DmsConfig()
    sm = DriverStateMachine(cfg)
    calib = PoseCalibrator(args.calibrate) if args.calibrate > 0 else None

    node = None
    if not args.no_mqtt:
        node = AgentNode(NAME)

        register_driver(node)

        @node.on(P.SENSOR.format(name="steering_grip"))
        def on_grip(topic, payload):
            sm.update_grip(time.monotonic(), payload.get("left_n"), payload.get("right_n"))

        threading.Thread(target=node.run, daemon=True).start()

    cap = _open_source(args.source)
    is_file = not args.source.isdigit()
    landmarker = _make_landmarker(Path(args.model))
    log_f = open(args.log, "a", encoding="utf-8") if args.log else None
    t0 = time.monotonic()
    last_pub, last_level, frames, infer_total = 0.0, None, 0, 0.0
    file_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frames += 1
            # 视频文件按帧号计时，摄像头按真实时间
            t = frames / file_fps if is_file else time.monotonic() - t0
            if args.duration and t >= args.duration:
                break
            h, w = frame.shape[:2]
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            t_inf = time.perf_counter()
            res = landmarker.detect_for_video(image, int(t * 1000))
            infer_ms = (time.perf_counter() - t_inf) * 1000
            infer_total += infer_ms

            if res.face_landmarks:
                # x 乘宽、y 乘高换成像素比例，EAR/MAR 才不受画面宽高比影响
                lm = [(p.x * w, p.y * h) for p in res.face_landmarks[0]]
                m = landmark_metrics(lm)
                pitch = yaw = 0.0
                if res.facial_transformation_matrixes:
                    pitch, yaw, _ = euler_from_matrix(res.facial_transformation_matrixes[0])
                    pitch *= args.pitch_sign
                if calib is not None and not calib.feed(t, pitch, yaw, m["ear"]):
                    # 标定期间不判定，只显示提示
                    obs = None
                else:
                    if calib is not None:
                        bp, by, be = calib.base
                        pitch, yaw = pitch - bp, yaw - by
                        if not getattr(calib, "applied", False):
                            cfg.ear_closed = round(min(0.25, max(0.12, be * 0.7)), 3)
                            calib.applied = True
                    obs = DmsFrame(t, True, m["ear"], m["mar"], pitch, yaw, m["gaze"])
            else:
                lm = None
                obs = DmsFrame(t, face=False)

            state = sm.update(obs) if obs else None
            if state:
                state.update(infer_ms=round(infer_ms, 1), simulated=False, source=args.source,
                             alert=ALERT[state["level"]], ear_threshold=cfg.ear_closed)
                now = time.monotonic()
                if state["level"] != last_level or now - last_pub >= 1 / args.publish_hz:
                    if node:
                        node.publish(P.DRIVER_STATE, dict(state))
                    if log_f:
                        log_f.write(json.dumps({"t": round(t, 2), **state}, ensure_ascii=False) + "\n")
                    if state["level"] != last_level:
                        print(f"[{t:6.1f}s] 驾驶员状态 → {state['level']}  score={state['score']} "
                              f"perclos={state['perclos']} ear={state['ear']} yaw={state['yaw']} pitch={state['pitch']}")
                    last_pub, last_level = now, state["level"]

            if args.preview:
                _draw(cv2, frame, lm, state, calib)
                cv2.imshow("DMS", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        landmarker.close()
        if args.preview:
            cv2.destroyAllWindows()
        if log_f:
            log_f.close()
        if node:
            node.stop()
            time.sleep(0.5)
        if frames:
            elapsed = time.monotonic() - t0
            print(f"共处理 {frames} 帧，{frames / elapsed:.1f} FPS，平均推理 {infer_total / frames:.1f} ms")


def _draw(cv2, frame, lm, state, calib):
    if lm:
        for i in RIGHT_EYE + LEFT_EYE + MOUTH:
            cv2.circle(frame, (int(lm[i][0]), int(lm[i][1])), 2, (0, 255, 0), -1)
    if state is None:
        text = ["Calibrating... look straight ahead"]
    else:
        text = [f"{state['level']}  score {state['score']}",
                f"EAR {state['ear']}  PERCLOS {state['perclos']}  MAR {state['mar']}",
                f"yaw {state['yaw']}  pitch {state['pitch']}  gaze {state['gaze']}",
                f"infer {state['infer_ms']} ms"]
    color = {"normal": (0, 200, 0), "distracted": (0, 200, 255), "tired": (0, 160, 255),
             "asleep": (0, 0, 255)}.get(state and state["level"], (200, 200, 200))
    for i, line in enumerate(text):
        cv2.putText(frame, line, (10, 30 + i * 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)


if __name__ == "__main__":
    main()
