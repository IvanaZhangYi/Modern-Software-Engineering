import math

from cockpit.agents.driver_monitor import (
    DmsConfig, DmsFrame, DriverStateMachine, PerclosWindow, PoseCalibrator,
    euler_from_matrix, eye_aspect_ratio, gaze_ratio, mouth_aspect_ratio,
)


def eye(height):
    """宽 1.0、上下眼睑间距 height 的 6 点眼睛。"""
    return [(0, 0), (0.33, height / 2), (0.66, height / 2), (1, 0), (0.66, -height / 2), (0.33, -height / 2)]


def run(sm, frames, dt=0.1, t0=0.0):
    """按固定帧间隔喂入一串 DmsFrame 参数字典，返回最后一帧结果。"""
    out, t = None, t0
    for kw in frames:
        out = sm.update(DmsFrame(t, **kw))
        t += dt
    return out, t


def test_ear_mar_gaze():
    assert math.isclose(eye_aspect_ratio(eye(0.3)), 0.3)
    assert eye_aspect_ratio(eye(0.05)) < 0.2
    assert mouth_aspect_ratio([(0, 0), (1, 0), (0.5, 0.35), (0.5, -0.35)]) == 0.7
    e = eye(0.3)
    assert gaze_ratio(e, (0.5, 0)) == 0
    assert gaze_ratio(e, (0.9, 0)) > 0.6


def test_euler_from_matrix():
    a = math.radians(30)
    # 绕 x 轴转 30°
    rx = [[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]]
    pitch, yaw, roll = euler_from_matrix(rx)
    assert round(pitch) == 30 and round(yaw) == 0 and round(roll) == 0
    # 绕 y 轴转 30°
    ry = [[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]]
    pitch, yaw, roll = euler_from_matrix(ry)
    assert round(pitch) == 0 and round(yaw) == 30


def test_perclos_time_weighted():
    w = PerclosWindow(60)
    for i in range(100):            # 10 秒，其中后 3 秒闭眼
        w.add(i * 0.1, i >= 70)
    assert 0.28 < w.value() < 0.32
    w.add(100.0, False)             # 超出 60 秒窗口后旧样本被丢弃
    assert w.coverage() <= 60


def test_normal_driver_stays_normal():
    sm = DriverStateMachine()
    # 每 4 秒眨一次眼（0.2 秒），持续 30 秒
    frames = [{"ear": 0.1 if i % 40 < 2 else 0.3} for i in range(300)]
    out, _ = run(sm, frames)
    assert out["level"] == "normal" and out["score"] < 0.3


def test_long_eye_closure_is_asleep_then_recovers_after_hold():
    sm = DriverStateMachine()
    out, t = run(sm, [{"ear": 0.3}] * 20)
    out, t = run(sm, [{"ear": 0.1}] * 16, t0=t)    # 闭眼 1.5 秒
    assert out["level"] == "asleep"
    out, t = run(sm, [{"ear": 0.3}] * 10, t0=t)    # 睁眼 1 秒：还在防抖期
    assert out["level"] == "asleep"
    out, t = run(sm, [{"ear": 0.3}] * 30, t0=t)    # 再 3 秒：降级
    assert out["level"] != "asleep"


def test_high_perclos_is_tired():
    sm = DriverStateMachine()
    # 每秒闭眼 0.3 秒（不连续，不会判为 asleep），PERCLOS ≈ 0.3
    frames = [{"ear": 0.1 if i % 10 < 3 else 0.3} for i in range(200)]
    out, _ = run(sm, frames)
    assert out["perclos"] > 0.25
    assert out["level"] == "tired" and out["score"] >= 0.6


def test_perclos_needs_enough_coverage():
    sm = DriverStateMachine()
    frames = [{"ear": 0.1 if i % 10 < 3 else 0.3} for i in range(50)]  # 只有 5 秒
    out, _ = run(sm, frames)
    assert out["level"] == "normal"


def test_yawns_and_hands_off_add_up_to_tired():
    sm = DriverStateMachine()
    frames = []
    for _ in range(2):  # 两次哈欠，各张嘴 1.5 秒
        frames += [{"ear": 0.3, "mar": 0.8}] * 15 + [{"ear": 0.3, "mar": 0.05}] * 30
    out, t = run(sm, frames)
    assert out["yawns"] == 2 and out["level"] == "normal"   # 只有哈欠：0.15 分
    sm.update_grip(t, 2.0, 1.5)
    sm.update_grip(t + 3.5, 2.0, 1.5)
    assert sm.grip_low
    # 加上点头两次
    frames = ([{"pitch": 22}] * 10 + [{"pitch": 0}] * 10) * 2
    out, _ = run(sm, frames, t0=t + 3.5)
    assert out["nods"] == 2 and out["hands_off"]
    assert out["level"] == "tired"     # 0.15 + 0.1 + 0.15 = 0.4


def test_distraction_needs_duration():
    sm = DriverStateMachine()
    out, t = run(sm, [{"yaw": 40}] * 15)         # 1.5 秒：还不算
    assert out["level"] == "normal"
    out, t = run(sm, [{"yaw": 40}] * 10, t0=t)   # 累计 2.5 秒
    assert out["level"] == "distracted"
    sm2 = DriverStateMachine()
    out, _ = run(sm2, [{"gaze": 0.9}] * 25)
    assert out["level"] == "distracted"
    sm3 = DriverStateMachine()
    out, _ = run(sm3, [{"face": False}] * 25)    # 看不到人脸也视为分心
    assert out["level"] == "distracted"


def test_closed_eyes_are_not_counted_as_gaze_away():
    sm = DriverStateMachine(DmsConfig(asleep_closed_s=100))
    out, _ = run(sm, [{"ear": 0.1, "gaze": 0.9}] * 30)
    assert out["level"] != "distracted"


def test_calibrator_uses_median():
    c = PoseCalibrator(1.0)
    for i in range(12):
        c.feed(i * 0.1, 10 + (i % 3), -5, 0.3)
    assert c.base == (11, -5, 0.3)


def test_fatigue_grades():
    from cockpit import protocol as P
    assert P.fatigue_grade("normal", 0.05) == 0
    assert P.fatigue_grade("normal", 0.22) == 1
    assert P.fatigue_grade("normal", 0.1, yawns=1) == 1
    assert P.fatigue_grade("tired", 0.45) == 2
    assert P.fatigue_grade("tired", 0.75) == 3
    assert P.fatigue_grade("normal", 0.1, eyes_closed_s=1.6) == 3
    assert P.fatigue_grade("asleep", 0.3) == 3
    sm = DriverStateMachine()
    out, _ = run(sm, [{"ear": 0.3}] * 20 + [{"ear": 0.1}] * 16)
    assert out["fatigue_grade"] == 3 and out["fatigue_label"] == P.FATIGUE_GRADES[3]
