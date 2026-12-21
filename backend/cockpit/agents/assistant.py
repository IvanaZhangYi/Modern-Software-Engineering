"""独立的 ReAct 智能助手。通过 MQTT 委托乘客智能体管理推荐卡片。"""
import threading
import uuid

from .. import agent_react, protocol as P
from ..arbiter import make_request
from ..bus import AgentNode, setup_logging
from ..negotiation import participate
from .passenger import agent_react_hold


def main():
    setup_logging()
    node = AgentNode("assistant")
    participate(node, "assistant")
    device_state = dict(P.DEFAULT_DEVICE_STATE)
    last_emotion = {"label": None}

    @node.on(P.DEVICE_STATE)
    def on_state(topic, msg):
        device_state.update(msg.get("state", {}))

    @node.on(P.EMOTION_SERVICE_STATUS)
    def on_emotion(topic, msg):
        last_emotion["label"] = msg.get("fusion", {}).get("fused")

    # ---- 智能助手：MQTT 版工具执行器 ----
    waiting: dict[str, dict] = {}   # request_id -> {"event", "decision"}
    sensors: dict = {}
    driver = {"state": {}}
    current = {"cancel": None}

    @node.on(P.SENSOR_ALL)
    def on_sensor(topic, payload):
        sensors[topic.rsplit("/", 1)[-1]] = payload

    @node.on(P.DRIVER_STATE)
    def on_driver(topic, payload):
        driver["state"] = payload

    @node.on(P.DECISION)
    def on_decision(topic, d):
        w = waiting.get(d.get("request_id"))
        if w:
            w["decision"] = d
            w["event"].set()

    class MqttExecutor:
        def __init__(self, text, cancel):
            self.text = text
            self.cancel = cancel

        def get_state(self):
            with node.lock:
                return {
                    "device": dict(device_state),
                    "sensors": {k: {kk: vv for kk, vv in v.items() if kk != "ts"} for k, v in sensors.items()
                                if k in ("cabin_temp", "co2", "humidity", "ambient_light", "seat_occupancy")},
                    "driver": {k: driver["state"].get(k) for k in ("level", "fatigue_label", "score")},
                    "passenger_emotion": last_emotion["label"],
                }

        def request(self, device, action, value):
            if self.cancel.is_set():
                return {"outcome": "skipped", "note": "对话已取消"}
            hold_s = agent_react_hold(device, action)
            req = make_request("assistant", "passenger_explicit", device, action, value,
                               f"智能助手：「{self.text}」", hold_s)
            w = {"event": threading.Event(), "decision": None}
            waiting[req["request_id"]] = w
            node.publish(P.CMD_REQUEST.format(device=device), req)
            ok = w["event"].wait(2.0)   # 等仲裁器的裁决，最多 2 秒
            waiting.pop(req["request_id"], None)
            if not ok:
                return {"outcome": "timeout", "note": "2 秒内没有收到仲裁结果"}
            d = w["decision"]
            return {k: d.get(k) for k in ("outcome", "value", "note", "blocked_by", "hold_s")}

        def recommend(self, actions, reason):
            if self.cancel.is_set():
                return {"outcome": "skipped", "note": "对话已取消"}
            rid = uuid.uuid4().hex[:10]
            node.publish(P.ASSIST_RECOMMEND, {"recommendation_id": rid, "actions": actions,
                         "title": reason or f"「{self.text}」"}, qos=1)
            return {"outcome": "recommended", "recommendation_id": rid, "note": "已发推荐卡片，等待乘客确认"}

    def start_assistant(text, seat, emotion=None):
        cancel = threading.Event()
        if current["cancel"]:
            current["cancel"].set()  # 新的提问会取消正在进行的对话
        current["cancel"] = cancel
        threading.Thread(target=run_assistant, args=(text, seat, emotion, cancel), daemon=True).start()

    def run_assistant(text, seat, emotion, cancel):
        result = agent_react.run(text, MqttExecutor(text, cancel), seat=seat, cancel=cancel,
                                 on_trace=lambda ev: node.publish(P.AGENT_TRACE, ev))
        node.publish(P.PASSENGER_STATE, {
            "text": text, "intent": "assistant", "actions": [], "needs_cloud": False,
            "parser": result["source"], "reply": result["reply"], "rounds": result["rounds"],
            "emotion": emotion,
        })

    @node.on(P.AGENT_ASK)
    def on_ask(topic, payload):
        if payload.get("text", "").strip():
            start_assistant(payload["text"].strip(), payload.get("seat", "front_passenger"), payload.get("emotion") or last_emotion["label"])

    @node.on(P.SIM_RESET)
    @node.on(P.AGENT_CANCEL)
    def on_cancel(topic, payload):
        if current["cancel"]:
            current["cancel"].set()

    node.run()


if __name__ == "__main__":
    main()
