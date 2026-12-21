"""Launch an isolated loopback broker and real agents. No access to the demo database."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from cockpit import protocol as P
from cockpit.arbiter import make_request


def until(predicate, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise TimeoutError("未收到预期事件")


@contextmanager
def isolated(events):
    def messages(topic):
        return [data for name, data in events if name == topic]

    with ExitStack() as stack:
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        with socket.socket() as a, socket.socket() as b:
            for sock in (a, b):
                sock.bind(("127.0.0.1", 0))
            port, ws = a.getsockname()[1], b.getsockname()[1]
        env = dict(os.environ, LLM_API_KEY="", COCKPIT_ARBITRATION="distributed", MQTT_HOST="127.0.0.1", MQTT_PORT=str(port),
                   MQTT_WS_PORT=str(ws), COCKPIT_DB=str(Path(tmp) / "test.db"))
        def launch(args, directory):
            proc = stack.enter_context(subprocess.Popen(args, cwd=ROOT / directory, env=env,
                                                       stdout=subprocess.PIPE if args[0] == "node" else subprocess.DEVNULL, text=True))
            stack.callback(proc.terminate)
            return proc
        broker = launch(["node", "broker.js"], "hmi")
        if "listening" not in broker.stdout.readline():
            raise RuntimeError("本地测试代理启动失败")
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_message = lambda c, u, m: events.append((m.topic, json.loads(m.payload)))
        client.connect("127.0.0.1", port)
        client.loop_start()
        stack.callback(client.loop_stop)
        stack.callback(client.disconnect)
        client.subscribe("cabin/#", qos=1)
        for mod in ("arbiter", "coordinator", "agents.passenger", "agents.assistant", "agents.driver_monitor", "agents.environment", "agents.safety", "simulator"):
            launch([sys.executable, "-m", "cockpit." + mod] + (["--state-only"] if mod == "agents.driver_monitor" else []), "backend")
        until(lambda: all(messages(P.AGENT_STATUS.format(name=n)) for n in
                          ("arbiter", "coordinator", "assistant", "driver_monitor", "passenger", "environment", "safety", "simulator")))
        until(lambda: messages(P.SIM_STATUS) and messages(P.SIM_STATUS)[-1]["t"] >= 2.5)
        client.test_ws_port = ws
        yield client


def run():
    events = []
    passed = []

    def check(ok, label):
        if not ok:
            raise AssertionError(label)
        passed.append(label)
        print("PASS", label)

    def send(topic, data):
        client.publish(topic, json.dumps(data), qos=1).wait_for_publish(timeout=2)

    def messages(topic, start=0):
        return [data for name, data in events[start:] if name == topic]

    def light():
        states = messages(P.DEVICE_STATE)
        return states[-1]["state"]["cabin_light.brightness"] if states else None

    def trigger():
        start = len(events)
        for _ in range(3):
            send(P.PASSENGER_EMOTION, {"emotion": "disgust", "face": True})
        def matching():
            return [d for d in messages(P.DECISION, start) if d["source"] == "passenger"
                    and d["device"] == "cabin_light" and d["requested_value"] == 30]
        until(matching)
        return start, matching()[0]

    with isolated(events) as client:
        send(P.EMOTION_SERVICE_CONTROL, {"mode": "demo"})
        until(lambda: any(s["mode"] == "demo" for s in messages(P.EMOTION_SERVICE_STATUS)))
        send(P.CMD_REQUEST.format(device="cabin_light"),
             make_request("test_driver", "driver_state", "cabin_light", "brightness", 80, "test"))
        until(lambda: light() == 80)
        check(light() == 80, "A 驾驶状态占用灯光")
        start, decision = trigger()
        check(decision["outcome"] == "rejected", "A 自动请求被拒")
        check(decision["blocked_by"]["source"] == "test_driver", "A 拒绝来源正确")
        time.sleep(3.2)
        check(not messages(P.HMI_NOTICE, start), "A 超过跟踪期限仍无提示")
        check(light() == 80, "A 亮度保持 80")
        send(P.SIM_RESET, {})
        until(lambda: not messages(P.DEVICE_STATE)[-1]["holds"].get("cabin_light.brightness"))
        send(P.EMOTION_SERVICE_CONTROL, {"mode": "demo", "reset": True})
        until(lambda: light() == 70)
        check(light() == 70, "B 复位至 70")
        start, decision = trigger()
        check(decision["outcome"] == "executed", "B 裁决执行")
        until(lambda: messages(P.HMI_NOTICE, start) and light() == 30)
        notices = messages(P.HMI_NOTICE, start)
        check(len(notices) == 1 and events.index((P.DECISION, decision)) <
              events.index((P.HMI_NOTICE, notices[0])), "B 唯一提示晚于裁决")
        check(notices[0]["actions"][0]["value"] == light() == 30, "B 亮度与提示一致")
        send(P.HMI_FEEDBACK, {"notice_id": notices[0]["notice_id"], "undo": True})
        until(lambda: light() == 70)
        check(light() == 70, "B 撤销后恢复 70")
        print(f"{len(passed)}/10")


if __name__ == "__main__":
    run()
