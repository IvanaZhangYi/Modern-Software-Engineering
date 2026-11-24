"""端到端检查：主动服务（灯光）的 HMI 提示必须等仲裁结果，被拒绝时不提示。

需要先启动 MQTT broker、仲裁器和乘客需求智能体（用 run_all 全部启动也可以）；HMI 可以同时打开，
在场景 A / B 发生时截图。脚本只用 MQTT 发消息，不依赖 mosquitto_pub。

  cd backend && python ../experiments/e2e_notice_check.py [--host localhost] [--port 1883] [--pause]

加 --pause 会在两个场景的关键时刻停下来，等你在 HMI 上截好图再按回车继续（提示和决策记录会一直留在界面上）。

场景 A（被占用）：用 driver_state 优先级占住灯光（模拟驾驶员疲劳） → 乘客情绪触发主动服务 → 仲裁器拒绝 → 不能出现“已调到 30%”的提示。
场景 B（空闲）：占用清除后再触发 → 仲裁器执行 → 之后才出现提示 → 撤销恢复到执行前的亮度。
全部通过返回 0，否则返回 1。
"""

import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import paho.mqtt.client as mqtt  # noqa: E402

from cockpit import protocol as P  # noqa: E402
from cockpit.arbiter import make_request  # noqa: E402

LIGHT = P.CMD_REQUEST.format(device="cabin_light")
# 模拟“驾驶员疲劳占用灯光”的请求来源。名字必须不同于真实环境智能体的 "environment"：仲裁器允许同一来源
# 覆盖自己的占用，用同名来源的话，真实环境智能体会在 2 秒内把灯光改回 20%，占用就失效了。
OCCUPIER = "e2e_driver_state"


class Bus:
    def __init__(self, host, port):
        self.log = []   # (本地接收时间, topic, payload)
        self.lock = threading.Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="e2e-check")
        self.client.on_message = self._on_message
        self.client.connect(host, port)
        for topic in (P.DECISION, P.HMI_NOTICE, P.EMOTION_SERVICE_STATUS, P.DEVICE_STATE):
            self.client.subscribe(topic, qos=1)
        self.client.loop_start()

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8"))
        except ValueError:
            return
        with self.lock:
            self.log.append((time.monotonic(), msg.topic, payload))

    def send(self, topic, payload):
        payload.setdefault("ts", int(time.time() * 1000))   # 与 AgentNode.publish 一致；记录器要求有 ts
        self.client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1)

    def find(self, topic, since, pred=lambda p: True):
        with self.lock:
            return [(t, p) for t, tp, p in self.log if tp == topic and t >= since and pred(p)]

    def wait(self, topic, since, pred=lambda p: True, timeout=8.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            hits = self.find(topic, since, pred)
            if hits:
                return hits[0]
            time.sleep(0.1)
        return None

    def light_state(self):
        with self.lock:
            states = [p for _, tp, p in self.log if tp == P.DEVICE_STATE]
        return states[-1]["state"].get("cabin_light.brightness") if states else None


results = []
PAUSE = False


def pause(message):
    if PAUSE:
        input(f"\n>>> {message}\n    截好图后按回车继续……")


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'通过' if ok else '失败'}] {name}" + (f"  —— {detail}" if detail else ""))


def reset_demo(bus):
    """清空占用、进入演示模式并复位（复位会把灯光设为 70、音乐关闭）。"""
    bus.send(P.SIM_RESET, {"scenario": "e2e"})
    bus.send(P.EMOTION_SERVICE_CONTROL, {"mode": "demo"})
    time.sleep(0.5)
    since = time.monotonic()
    bus.send(P.EMOTION_SERVICE_CONTROL, {"reset": True})
    done = bus.wait(P.EMOTION_SERVICE_STATUS, since, lambda p: p.get("resetting") is False and not p.get("reset_error"), 10)
    check("演示复位完成", done is not None)


def disgust(bus, n=3):
    for _ in range(n):
        bus.send(P.PASSENGER_EMOTION, {"emotion": "disgust", "face": True})
        time.sleep(1.0)


def passenger_light_decision(bus, since, timeout=8.0):
    return bus.wait(P.DECISION, since, lambda p: p.get("source") == "passenger" and p.get("device") == "cabin_light", timeout)


def scenario_a(bus):
    print("\n== 场景 A：灯光被驾驶员状态占用 ==")
    reset_demo(bus)
    req = make_request(OCCUPIER, "driver_state", "cabin_light", "brightness", 80, "疲劳，调亮灯光")
    since = time.monotonic()
    bus.send(LIGHT, req)
    held = bus.wait(P.DECISION, since, lambda p: p.get("request_id") == req["request_id"])
    check("驾驶员状态占住灯光（80%）", bool(held) and held[1]["outcome"] == "executed")
    time.sleep(1.0)
    since = time.monotonic()
    disgust(bus)
    decision = passenger_light_decision(bus, since)
    check("乘客智能体发出了灯光请求", decision is not None)
    if decision:
        d = decision[1]
        check("仲裁器拒绝（被驾驶员状态占用）", d["outcome"] == "rejected" and (d.get("blocked_by") or {}).get("source") == OCCUPIER,
              f"outcome={d['outcome']} note={d.get('note')}")
    time.sleep(4.0)   # 超过乘客智能体 3 秒的等待上限，确认没有迟到的提示
    notices = bus.find(P.HMI_NOTICE, since, lambda p: "灯光" in p.get("text", ""))
    check("没有出现“已为您车内灯光调到 30%”提示", not notices, f"收到 {len(notices)} 条" if notices else "")
    check("灯光仍是 80%", bus.light_state() == 80, f"当前 {bus.light_state()}")
    pause("场景 A 截图：首页“最近决策”应有红色“拒绝 车内灯光 → 30%”，右下角不应有灯光提示。")


def scenario_b(bus):
    print("\n== 场景 B：灯光空闲 ==")
    reset_demo(bus)
    time.sleep(1.0)
    before = bus.light_state()
    since = time.monotonic()
    disgust(bus)
    decision = passenger_light_decision(bus, since)
    check("仲裁器执行了灯光请求", decision is not None and decision[1]["outcome"] == "executed")
    notice = bus.wait(P.HMI_NOTICE, since, lambda p: "灯光" in p.get("text", ""))
    check("执行之后出现了提示", notice is not None and decision is not None and notice[0] >= decision[0],
          notice[1]["text"] if notice else "没有收到提示")
    if notice:
        pause("场景 B 截图：“最近决策”应有绿色“执行 车内灯光 → 30%”，右下角应出现“已为您车内灯光调到 30%”。")
        since = time.monotonic()
        bus.send(P.HMI_FEEDBACK, {"notice_id": notice[1]["notice_id"], "undo": True})
        undo = bus.wait(P.DECISION, since, lambda p: p.get("source") == "passenger" and p.get("device") == "cabin_light")
        check(f"撤销恢复到执行前的亮度（{before}%）", undo is not None and undo[1]["value"] == before,
              f"撤销后 value={undo[1]['value'] if undo else None}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="localhost")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--pause", action="store_true", help="在关键时刻暂停，方便在 HMI 上截图")
    args = ap.parse_args()
    global PAUSE
    PAUSE = args.pause
    bus = Bus(args.host, args.port)
    time.sleep(1.0)   # 等待订阅和 retained 状态
    scenario_a(bus)
    scenario_b(bus)
    bus.client.loop_stop()
    ok = all(results)
    print(f"\n{'全部通过' if ok else '有失败项'}：{sum(results)}/{len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
