"""安全预警智能体：根据前车距离和接近速度计算碰撞时间（TTC），分级预警并联动安全带预紧。

驾驶员疲劳或分心时，预警阈值放大 1.2 倍，让预警更早触发。
"""

import math
import time

from .. import protocol as P
from ..arbiter import make_request
from ..bus import AgentNode, now_ms, setup_logging

NAME = "safety"
WARN_TTC = 4.0      # 秒
CRITICAL_TTC = 3.0  # 秒
INATTENTIVE_FACTOR = 1.2


RADAR_TIMEOUT_MS = 1000


def finite(x):
    return type(x) in (float, int) and -math.inf < x < math.inf


def ttc(distance_m: float, closing_speed_mps: float) -> float | None:
    """接近速度 <= 0（不在靠近）时 TTC 为无穷大。"""
    if not finite(distance_m) or distance_m <= 0 or not finite(closing_speed_mps):
        return None
    if closing_speed_mps <= 0.1:
        return math.inf
    return distance_m / closing_speed_mps


def thresholds(driver_level: str) -> tuple[float, float]:
    f = INATTENTIVE_FACTOR if driver_level in P.INATTENTIVE_LEVELS else 1.0
    # 与发布的阈值保持一致，避免 3.0 × 1.2 的浮点误差漏判 3.6 秒边界。
    return round(WARN_TTC * f, 2), round(CRITICAL_TTC * f, 2)


def risk_level(t: float | None, driver_level: str) -> str:
    if t is None:
        return "fault"
    warn, crit = thresholds(driver_level)
    if t <= crit:
        return "critical"
    if t <= warn:
        return "warning"
    return "none"


def register_handlers(node):
    driver = "normal"
    level = "none"
    last_frame = time.monotonic()
    last_ts = None
    want = None
    actual = None
    last_request = -math.inf

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        nonlocal driver
        driver = payload.get("level", "normal")

    @node.on(P.DEVICE_STATE)
    def on_state(topic, payload):
        nonlocal actual
        key = "seatbelt.pretension"
        actual = None if key in payload.get("uncertain", []) else payload["state"].get(key)

    def sync_belt(force=False):
        nonlocal last_request
        if want is None or (level == "fault" and not want):
            return
        if (not force and (actual is want or time.monotonic() - last_request < 1.2)):
            return
        last_request = time.monotonic()
        reason = "前方碰撞风险，预紧安全带" if want else "有效雷达数据确认已退出危险级别，释放预紧"
        node.publish(P.CMD_REQUEST.format(device="seatbelt"), make_request(
            NAME, "safety", "seatbelt", "pretension", want, reason), qos=1)

    def update(radar, t):
        nonlocal level, want
        previous = level
        level = risk_level(t, driver)
        warn, crit = thresholds(driver)
        if level != "fault":
            target = level == "critical"
            changed = target != want
            want = target
            if changed and (target or previous in ("critical", "fault") or actual is True):
                sync_belt(True)
        if level != "none" or previous != "none":
            message = {"critical": "前方碰撞风险！请立即制动", "warning": "注意前车距离",
                       "fault": "前向雷达异常，无法判断碰撞风险",
                       "none": "雷达恢复正常" if previous == "fault" else "风险解除"}[level]
            node.publish(P.SAFETY_ALERT, {
                "level": level, "message": message, "last_critical": want is True,
                "ttc_s": round(t, 2) if finite(t) else None,
                "distance_m": radar.get("distance_m") if t is not None else None,
                "closing_speed_mps": radar.get("closing_speed_mps") if t is not None else None,
                "warn_ttc_s": round(warn, 2), "critical_ttc_s": round(crit, 2),
                "driver_level": driver,
            })

    @node.on(P.SENSOR.format(name="front_radar"))
    def on_radar(topic, radar):
        nonlocal last_frame, last_ts
        ts = radar.get("ts") if isinstance(radar, dict) else None
        if not finite(ts) or abs(now_ms() - ts) >= RADAR_TIMEOUT_MS:
            return update({}, None)
        if last_ts is not None and ts <= last_ts:
            return
        last_ts = ts
        last_frame = time.monotonic()
        update(radar, ttc(radar.get("distance_m"), radar.get("closing_speed_mps")))

    def check():
        if time.monotonic() - last_frame >= RADAR_TIMEOUT_MS / 1000:
            update({}, None)
        sync_belt()

    node.every(0.2, check)


def main():
    setup_logging()
    node = AgentNode(NAME)
    register_handlers(node)
    node.run()


if __name__ == "__main__":
    main()
