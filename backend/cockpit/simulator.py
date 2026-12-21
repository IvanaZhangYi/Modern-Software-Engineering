"""传感器仿真器：按场景脚本生成车内外传感器数据，并对执行器指令做简单的物理响应。

- 车内温度：主驾 / 副驾两个温区各自向对应的空调设定温度靠近（风量越大越快），受外部热负荷影响，两区之间有热交换
- CO2：内循环时随乘客数上升，外循环时向 450 ppm 回落
- 前车雷达：按接近速度更新车距；距离过近时模拟驾驶员制动
- 驾驶员状态：第三步接入摄像头之前，由场景脚本模拟发布（simulated=true）

用法：python -m cockpit.simulator [--scenario demo]；HMI 也可以通过 cabin/sim/control 切换场景。
"""

import argparse
import random
import time

from . import protocol as P
from .bus import AgentNode, now_ms, setup_logging
from .arbiter import validate_value

PHYS_DT = 0.1  # 物理步长（秒）


class Cabin:
    def __init__(self):
        self.device = dict(P.DEFAULT_DEVICE_STATE)  # 执行器当前状态，跟随仲裁器下发的指令
        self.reset()

    def reset(self):
        self.temp = 24.0              # 主驾温区
        self.temp_p = 24.0            # 副驾温区
        self.heat_source = 26.0       # 外部热负荷的等效温度（晒太阳时更高）
        self.humidity = 45.0
        self.co2 = 600.0
        self.lux = 300.0
        self.seats = [True, False, False, False]  # 主驾、副驾、后左、后右
        self.grip = 22.0              # 方向盘握力（N）
        self.grip_drift = 0.0         # 每秒变化量
        self.distance = 60.0
        self.closing = 0.0            # 接近速度（m/s），>0 表示在靠近
        self.braking = False

    def step(self, dt: float):
        d = self.device
        fan = d["hvac.fan"]
        hvac_rate = 0.03 * (0.3 + fan / 7)
        mix = (self.temp_p - self.temp) * 0.01  # 两个温区之间的热交换
        self.temp += ((d["hvac.set_temp"] - self.temp) * hvac_rate + (self.heat_source - self.temp) * 0.004 + mix) * dt
        self.temp_p += ((d["hvac.set_temp_passenger"] - self.temp_p) * hvac_rate
                        + (self.heat_source - self.temp_p) * 0.004 - mix) * dt
        occupants = sum(self.seats)
        if d["hvac.air_mode"] == "recirc":
            self.co2 += (occupants * 6 - (self.co2 - 450) * 0.002) * dt
        else:
            self.co2 += (occupants * 2 - (self.co2 - 450) * 0.02 * (1 + fan / 7)) * dt
        self.grip = max(0.0, min(30.0, self.grip + self.grip_drift * dt))

        if self.closing > 0 and self.distance < 22:
            self.braking = True
        if self.braking:
            self.closing -= 7.0 * dt  # 驾驶员制动，减速度 7 m/s²
            if self.closing <= -1.0:
                self.closing, self.braking = -1.0, False
        self.distance = max(1.0, self.distance - self.closing * dt)


def noise(scale):
    return random.uniform(-scale, scale)


def scenario_steps(name: str):
    """返回 [(相对秒数, 旁白, 动作函数(cabin, sim))]。"""
    def driver(level, score=None):
        return lambda c, s: s.set_driver(level, score)

    if name == "baseline":
        return [(0, "常态行驶：车内 24℃，一人驾驶", lambda c, s: s.reset_cabin())]
    if name in ("negotiation", "neg_retry"):
        return [
            (0, "联合协商：副驾乘客准备休息", lambda c, s: c.seats.__setitem__(1, True)),
            (2, "驾驶员疲劳，副驾同时表示灯光刺眼",
             lambda c, s: (s.set_driver("tired", .48), s.say("车内灯光太亮了，有点刺眼"))),
            (14, "驾驶员恢复清醒", driver("normal", .05)),
        ]
    if name == "neg_rest":
        return [
            (0, "副驾准备休息，环境智能体维持常规照明", lambda c, s: c.seats.__setitem__(1, True)),
            (2, "副驾希望调暗灯光", lambda c, s: s.say("我想休息，车内灯光太亮了")),
        ]
    if name == "neg_air":
        return [
            (0, "四人乘车，二氧化碳浓度升高",
             lambda c, s: (setattr(c, "seats", [True] * 4), setattr(c, "co2", 1500.0))),
            (2, "乘客希望加大风量，环境智能体核对换气需求", lambda c, s: s.say("风大一点")),
        ]
    if name == "neg_conflict":
        return [
            (0, "副驾乘客准备关灯", lambda c, s: c.seats.__setitem__(1, True)),
            (2, "驾驶员疲劳需要照明，乘客明确要求关灯",
             lambda c, s: (s.set_driver("tired", .48), s.say("关闭车内灯"))),
            (14, "驾驶员恢复清醒", driver("normal", .05)),
        ]
    if name == "fatigue":
        return [
            (0, "场景一：疲劳驾驶。驾驶员开始疲劳，握力逐渐下降", lambda c, s: setattr(c, "grip_drift", -0.8)),
            (2, "驾驶员打了个哈欠（轻度疲劳）", driver("normal", 0.22)),
            (6, "检测到疲劳（PERCLOS 偏高，中度疲劳）", driver("tired", 0.45)),
            (14, "驾驶员一度闭眼（重度疲劳）", driver("asleep", 0.75)),
            (18, "驾驶员被提醒后恢复清醒", driver("tired", 0.42)),
            (26, "疲劳状态解除", lambda c, s: (s.set_driver("normal", 0.05), setattr(c, "grip_drift", 0.8))),
        ]
    if name == "cold_conflict":
        return [
            (0, "场景二：冲突仲裁。阳光直射，车内升温，环境智能体准备强力降温",
             lambda c, s: (setattr(c, "heat_source", 40.0), setattr(c, "temp", 27.5), setattr(c, "temp_p", 27.5),
                           c.seats.__setitem__(1, True))),
            (10, "副驾乘客说：有点冷", lambda c, s: s.say("有点冷")),
            (25, "环境智能体再次请求降温，会被仲裁器拒绝（体感指令占用 30 秒）", None),
        ]
    if name == "air_quality":
        return [
            (0, "场景三：空气质量下降。四人乘车，内循环，CO2 快速上升",
             lambda c, s: (setattr(c, "seats", [True] * 4), setattr(c, "co2", 900.0))),
        ]
    if name == "collision":
        return [
            (0, "场景四：前方碰撞风险。前车 60 m，匀速跟车",
             lambda c, s: (setattr(c, "distance", 60.0), setattr(c, "closing", 0.0))),
            (3, "前车急刹，以 10 m/s 接近", lambda c, s: setattr(c, "closing", 10.0)),
            (12, "恢复安全车距", lambda c, s: (setattr(c, "distance", 60.0), setattr(c, "closing", 0.0))),
        ]
    if name == "distracted_collision":
        return [
            (0, "场景五：分心 + 碰撞。驾驶员低头看手机，预警阈值放大",
             lambda c, s: (setattr(c, "distance", 70.0), setattr(c, "closing", 0.0), s.set_driver("distracted", 0.6))),
            (3, "前车急刹，以 10 m/s 接近（预警会比场景四更早出现）", lambda c, s: setattr(c, "closing", 10.0)),
            (12, "恢复安全车距，驾驶员抬头", lambda c, s: (setattr(c, "distance", 60.0), setattr(c, "closing", 0.0),
                                                   s.set_driver("normal", 0.05))),
        ]
    if name == "demo":
        steps, offset = [], 0
        for sub, length in (("baseline", 6), ("fatigue", 34), ("baseline", 6), ("cold_conflict", 34),
                            ("baseline", 6), ("air_quality", 40), ("baseline", 6), ("collision", 18),
                            ("distracted_collision", 18), ("baseline", 1)):
            steps += [(offset + t, txt, fn) for t, txt, fn in scenario_steps(sub)]
            offset += length
        return steps
    raise ValueError(f"未知场景 {name}")


SCENARIOS = ["baseline", "fatigue", "cold_conflict", "air_quality", "collision", "distracted_collision", "negotiation", "neg_retry", "neg_rest", "neg_air", "neg_conflict", "demo"]


class Simulator:
    def __init__(self, node: AgentNode, simulate_driver: bool = True):
        self.node = node
        self.cabin = Cabin()
        self.simulate_driver = simulate_driver
        self.real_driver_until = 0.0
        self.driver = ("normal", 0.05)
        self.light_target = P.LIGHT_REFERENCE
        self.scenario = "baseline"
        self.steps = []
        self.start = time.monotonic()
        self.narration = ""

    def reset_cabin(self):
        """场景之间互不影响：重置车内状态，并通知仲裁器清空上一个场景留下的占用。"""
        self.cabin.reset()
        self.node.publish(P.SIM_RESET, {"scenario": self.scenario})

    def load(self, name: str, light_target=None):
        if name not in SCENARIOS:
            return
        self.light_target = P.demo_light_target(
            light_target if name in ("negotiation", "neg_conflict") else None)
        self.scenario = name
        self.reset_cabin()
        self.driver = ("normal", 0.05)
        self.steps = scenario_steps(name)
        self.start = time.monotonic()
        self.narration = ""
        self.publish_driver()

    def set_driver(self, level, score):
        self.driver = (level, score)
        self.publish_driver()

    def publish_driver(self):
        if self.simulate_driver and time.monotonic() >= self.real_driver_until:
            level, score = self.driver
            grade = P.fatigue_grade(level, score)
            self.node.publish(P.DRIVER_STATE, {"level": level, "score": score, "fatigue_grade": grade,
                                               "fatigue_label": P.FATIGUE_GRADES[grade], "simulated": True,
                                               "light_target": self.light_target})

    def on_real_driver(self, payload):
        if payload.get("simulated") is False:
            self.real_driver_until = time.monotonic() + 5.0

    def on_dms_status(self, payload):
        self.real_driver_until = time.monotonic() + 5.0 if payload.get("active") else 0.0
        if not payload.get("active"):
            self.publish_driver()

    def say(self, text):
        self.node.publish(P.UTTERANCE, {"text": text, "seat": "front_passenger", "simulated": True,
                                       "simulate_revision": self.scenario == "neg_retry"})

    def tick(self):
        t = time.monotonic() - self.start
        while self.steps and self.steps[0][0] <= t:
            _, text, fn = self.steps.pop(0)
            self.narration = text
            if fn:
                fn(self.cabin, self)
            self.publish_status(t)
        self.cabin.step(PHYS_DT)

    def publish_status(self, t=None):
        t = time.monotonic() - self.start if t is None else t
        self.node.publish(P.SIM_STATUS, {"scenario": self.scenario, "t": round(t, 1),
                                         "narration": self.narration, "scenarios": SCENARIOS,
                                         "light_targets": P.LIGHT_TARGETS, "light_target": self.light_target})

    def publish_sensors(self):
        c = self.cabin
        pub = lambda name, payload: self.node.publish(P.SENSOR.format(name=name), payload)
        driver, passenger = round(c.temp + noise(0.05), 2), round(c.temp_p + noise(0.05), 2)
        pub("cabin_temp", {"value": round((driver + passenger) / 2, 2), "driver": driver, "passenger": passenger,
                           "unit": "°C"})
        pub("humidity", {"value": round(c.humidity + noise(0.5), 1), "unit": "%"})
        pub("co2", {"value": round(c.co2 + noise(5)), "unit": "ppm"})
        pub("ambient_light", {"value": round(c.lux + noise(5)), "unit": "lux"})
        pub("seat_occupancy", {"seats": c.seats, "count": sum(c.seats)})
        pub("steering_grip", {"left_n": round(c.grip + noise(0.5), 1), "right_n": round(c.grip + noise(0.5), 1)})

    def publish_radar(self):
        c = self.cabin
        self.node.publish(P.SENSOR.format(name="front_radar"),
                          {"distance_m": round(c.distance, 2), "closing_speed_mps": round(c.closing, 2)})


def register_actuator(node, cabin):
    seen = {}

    @node.on(P.CMD_EXEC_ALL)
    def on_exec(topic, cmd):
        now = now_ms()
        cid = cmd["decision_id"]
        if now >= cmd["expires_ms"] or cid in seen:
            return
        seen[cid] = cmd["expires_ms"]
        device, action = cmd["device"], cmd["action"]
        key = P.setting_key(device, action)
        ok = False
        if key in cabin.device and topic == P.CMD_EXEC.format(device=device):
            value, note = validate_value(P.DEVICES[device][action], cmd.get("value"))
            if value is not None and not note:
                cabin.device[key] = value
                ok = True
        node.publish(P.EXEC_ACK, {"decision_id": cid, "device": device, "action": action,
                                  "ok": ok, "value": cabin.device.get(key)}, qos=1)

    def report():
        now = now_ms()
        for cid, deadline in list(seen.items()):
            if now >= deadline:
                del seen[cid]
        node.publish(P.EXEC_STATE, {"state": cabin.device.copy()})

    node.every(1.0, report)


def main():
    setup_logging()
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="baseline", choices=SCENARIOS)
    ap.add_argument("--no-driver", action="store_true", help="不模拟驾驶员状态（接入真实 DMS 后使用）")
    args = ap.parse_args()

    node = AgentNode("simulator")
    sim = Simulator(node, simulate_driver=not args.no_driver)

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        sim.on_real_driver(payload)

    @node.on(P.DMS_STATUS)
    def on_dms_status(topic, payload):
        sim.on_dms_status(payload)

    @node.on(P.SIM_CONTROL)
    def on_control(topic, payload):
        sim.load(payload.get("scenario", "baseline"), payload.get("light_target"))

    register_actuator(node, sim.cabin)

    node.every(PHYS_DT, sim.tick)
    node.every(1.0, sim.publish_sensors)
    node.every(0.2, sim.publish_radar)
    node.every(1.0, sim.publish_status)
    node.every(3.0, sim.publish_driver)
    sim.load(args.scenario)
    node.run()


if __name__ == "__main__":
    main()
