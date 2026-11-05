"""安全预警智能体：根据前车距离和接近速度计算碰撞时间（TTC），分级预警并联动安全带预紧。

驾驶员疲劳或分心时，预警阈值放大 1.4 倍，让预警更早触发。
"""

import math

from .. import protocol as P
from ..arbiter import make_request
from ..bus import AgentNode, setup_logging

NAME = "safety"
WARN_TTC = 4.0      # 秒
CRITICAL_TTC = 2.5  # 秒
INATTENTIVE_FACTOR = 1.4


def ttc(distance_m: float, closing_speed_mps: float) -> float:
    """接近速度 <= 0（不在靠近）时 TTC 为无穷大。"""
    if closing_speed_mps <= 0.1 or distance_m <= 0:
        return math.inf
    return distance_m / closing_speed_mps


def thresholds(driver_level: str) -> tuple[float, float]:
    f = INATTENTIVE_FACTOR if driver_level in P.INATTENTIVE_LEVELS else 1.0
    return WARN_TTC * f, CRITICAL_TTC * f


def risk_level(t: float, driver_level: str) -> str:
    warn, crit = thresholds(driver_level)
    if t <= crit:
        return "critical"
    if t <= warn:
        return "warning"
    return "none"


def main():
    setup_logging()
    node = AgentNode(NAME)
    st = {"driver_level": "normal", "level": "none", "pretension": False}

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        st["driver_level"] = payload.get("level", "normal")

    @node.on(P.SENSOR.format(name="front_radar"))
    def on_radar(topic, radar):
        t = ttc(radar.get("distance_m", math.inf), radar.get("closing_speed_mps", 0.0))
        level = risk_level(t, st["driver_level"])
        warn, crit = thresholds(st["driver_level"])
        if level != "none" or st["level"] != "none":
            node.publish(P.SAFETY_ALERT, {
                "level": level,
                "ttc_s": None if math.isinf(t) else round(t, 2),
                "distance_m": radar.get("distance_m"),
                "closing_speed_mps": radar.get("closing_speed_mps"),
                "warn_ttc_s": round(warn, 2),
                "critical_ttc_s": round(crit, 2),
                "driver_level": st["driver_level"],
                "message": {"critical": "前方碰撞风险！请立即制动", "warning": "注意前车距离", "none": "风险解除"}[level],
            })
        st["level"] = level

        want = level == "critical"
        if want != st["pretension"]:
            st["pretension"] = want
            node.publish(P.CMD_REQUEST.format(device="seatbelt"), make_request(
                NAME, "safety", "seatbelt", "pretension", want,
                f"TTC {t:.2f}s，已到告警阈值 {crit:.1f}s，预紧安全带" if want else "风险解除，释放安全带预紧"))

    node.run()


if __name__ == "__main__":
    main()
