"""环境调节智能体：根据温湿度、CO2、光照、乘客数量和驾驶员状态调节空调、座椅加热和灯光。

规则（阈值规则 + SQLite 中学到的乘客偏好温度）：
- 双温区：主驾 / 副驾温区各自有目标温度和滞回状态，风量两区共用
- 目标温度：每 30 秒读取 preference 表的 target_temp（主驾）/ target_temp_passenger（副驾），没有时用 24℃
- 驾驶员疲劳：设定温度 = 目标 - 2℃，风量 5，灯光 80（driver_state 优先级）
- 温度调节带滞回：车内温度偏离目标超过 ±1.0℃ 进入"调节"状态，设定温度向反方向多给一些（最多 3℃）以加快调节；
  调节期间保持这个设定（只在偏离进一步加大时加码），直到回到目标 ±0.3℃ 以内才回到"舒适"状态，恢复目标温度和常规风量
- CO2 > 1000 ppm：切外循环并加大风量；< 700 ppm 时恢复内循环
- 车内温度 < 18℃ 且有人：座椅加热 2 档
- 环境光 < 50 lux：氛围灯 30，否则 20
"""

import os
import time

from .. import preference
from .. import protocol as P
from ..arbiter import make_request
from ..bus import AgentNode, setup_logging
from ..recorder import DEFAULT_DB

NAME = "environment"


class ZoneController:
    """单个温区的温度滞回状态机。"""

    def __init__(self, target: float, band: float = 1.0, settle: float = 0.3):
        self.target = target
        self.band = band              # 偏离超过此值进入调节状态
        self.settle = settle          # 回到此范围以内才退出调节状态
        self.adjust_setpoint = None   # 调节状态下保持的设定温度；None 表示处于舒适状态

    def setpoint(self, temp: float) -> float | None:
        """返回调节状态下的设定温度，舒适状态返回 None。"""
        err = temp - self.target
        # 取 0.5℃ 步长，避免温度每变一点就发一次请求
        wanted = round((self.target - max(-3.0, min(3.0, err))) * 2) / 2
        if self.adjust_setpoint is None:
            if abs(err) > self.band:
                self.adjust_setpoint = wanted
        elif abs(err) <= self.settle or (err > 0) != (self.adjust_setpoint < self.target):
            self.adjust_setpoint = None  # 回到舒适区间，或已经越过目标到另一侧
        elif abs(wanted - self.target) > abs(self.adjust_setpoint - self.target):
            self.adjust_setpoint = wanted  # 偏离继续加大时加码，偏离减小时保持不变
        return self.adjust_setpoint


ZONE_NAME = {"set_temp": "主驾", "set_temp_passenger": "副驾"}
ZONE_SENSOR = {"set_temp": "driver", "set_temp_passenger": "passenger"}


class EnvironmentPolicy:
    def __init__(self, target_temp: float = 24.0, band: float = 1.0, settle: float = 0.3):
        self.zones = {action: ZoneController(target_temp, band, settle) for action in P.TEMP_ZONES}
        self.sensors: dict = {}
        self.driver_level = "normal"

    # 兼容只有一个目标温度的用法：target 指主驾温区
    @property
    def target(self) -> float:
        return self.zones["set_temp"].target

    @target.setter
    def target(self, value: float):
        self.zones["set_temp"].target = value

    def desired(self) -> list[tuple]:
        """返回 [(device, action, value, priority, reason)]，同一设置项按 疲劳 > 空气质量 > 温度/灯光 取第一条。"""
        cabin = self.sensors.get("cabin_temp", {})
        temp = cabin.get("value")
        co2 = self.sensors.get("co2", {}).get("value")
        lux = self.sensors.get("ambient_light", {}).get("value")
        occupants = self.sensors.get("seat_occupancy", {}).get("count", 1)

        fatigue, air, comfort = [], [], []
        if self.driver_level in P.FATIGUE_LEVELS:
            # 只给主驾温区降温，不影响副驾乘客
            fatigue += [
                ("hvac", "set_temp", self.target - 2, "driver_state", "驾驶员疲劳，主驾温区降温提神"),
                ("hvac", "fan", 5, "driver_state", "驾驶员疲劳，加大风量"),
                ("cabin_light", "brightness", 80, "driver_state", "驾驶员疲劳，调亮车内灯光"),
            ]

        if co2 is not None:
            if co2 > 1000:
                air.append(("hvac", "air_mode", "fresh", "comfort_auto", f"CO2 {co2:.0f} ppm 偏高，切外循环"))
                air.append(("hvac", "fan", 6, "comfort_auto", "CO2 偏高，加大换气"))
            elif co2 < 700:
                air.append(("hvac", "air_mode", "recirc", "comfort_auto", "空气质量良好，恢复内循环"))

        if temp is not None:
            adjusting = []
            for action, zone in self.zones.items():
                zt = cabin.get(ZONE_SENSOR[action], temp)  # 没有分区数据时用平均温度
                sp = zone.setpoint(zt)
                if sp is not None:
                    adjusting.append(action)
                    comfort.append(("hvac", action, sp, "comfort_auto",
                                    f"{ZONE_NAME[action]} {zt:.1f}℃ 偏离目标 {zone.target:.0f}℃"))
                else:
                    comfort.append(("hvac", action, zone.target, "comfort_auto",
                                    f"{ZONE_NAME[action]}温度已在舒适区间"))
            # 风量两区共用：任一温区在调节就加大
            if adjusting:
                comfort.append(("hvac", "fan", min(7, 4 + occupants // 2), "comfort_auto", "温度偏离，加大风量"))
            else:
                comfort.append(("hvac", "fan", min(7, 2 + occupants // 2), "comfort_auto", "温度适宜，风量回到常规"))
            if occupants > 0:
                comfort.append(("seat_heater", "level", 2 if temp < 18 else 0, "comfort_auto",
                                "车内偏冷，开启座椅加热" if temp < 18 else "温度适宜，关闭座椅加热"))
        light = 30 if lux is not None and lux < 50 else 20
        comfort.append(("cabin_light", "brightness", light, "comfort_auto",
                        "环境较暗，开启氛围灯" if light == 30 else "环境光正常"))

        seen, result = set(), []
        for item in fatigue + air + comfort:
            key = (item[0], item[1])
            if key not in seen:
                seen.add(key)
                result.append(item)
        return result


def main():
    setup_logging()
    node = AgentNode(NAME)
    policy = EnvironmentPolicy(float(os.environ.get("TARGET_TEMP", 24.0)))
    device_state: dict = {}
    last_sent: dict = {}  # key -> (value, 发送时间)；被拒绝后 15 秒内不重复请求

    @node.on(P.SENSOR_ALL)
    def on_sensor(topic, payload):
        policy.sensors[topic.rsplit("/", 1)[-1]] = payload

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        level = payload.get("level", "normal")
        changed = level != policy.driver_level
        policy.driver_level = level
        if changed:
            last_sent.clear()  # 状态变化后立即重新评估
            tick()

    @node.on(P.DEVICE_STATE)
    def on_device(topic, payload):
        device_state.update(payload.get("state", {}))

    def tick():
        now = time.monotonic()
        for device, action, value, priority, reason in policy.desired():
            key = P.setting_key(device, action)
            if device_state.get(key) == value:
                continue
            prev = last_sent.get(key)
            if prev and prev[0] == value and now - prev[1] < 15:
                continue
            last_sent[key] = (value, now)
            node.publish(P.CMD_REQUEST.format(device=device),
                         make_request(NAME, priority, device, action, value, reason))

    db_path = os.environ.get("COCKPIT_DB", DEFAULT_DB)
    default_target = policy.target

    def load_preference():
        changed = False
        for action, key in preference.ZONE_PREF.items():
            target = float(preference.read_value(db_path, key, default_target))
            if target != policy.zones[action].target:
                policy.zones[action].target = target
                changed = True
        if changed:
            last_sent.clear()  # 目标变了，下一次 tick 立即重新评估

    node.every(2.0, tick)
    node.every(30.0, load_preference)
    load_preference()
    node.run()


if __name__ == "__main__":
    main()
