"""智能体基类：封装 MQTT 连接、订阅分发、定时任务和在线状态。"""

import json
import logging
import os
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from . import protocol as P

log = logging.getLogger(__name__)


def now_ms() -> int:
    return int(time.time() * 1000)


class AgentNode:
    def __init__(self, name: str, host: str | None = None, port: int | None = None):
        self.name = name
        self.host = host or os.environ.get("MQTT_HOST", "localhost")
        self.port = int(port or os.environ.get("MQTT_PORT", 1883))
        self.lock = threading.RLock()  # 回调线程和定时任务共享智能体状态，统一加锁
        self._handlers: list[tuple[str, callable]] = []
        self._timers: list[list] = []  # [间隔秒, 函数, 下次执行时间]
        self._stop = threading.Event()

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"{name}-{uuid.uuid4().hex[:6]}",
        )
        self.status_topic = P.AGENT_STATUS.format(name=name)
        self.client.will_set(self.status_topic, json.dumps({"name": name, "online": False}), qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    # ---- 注册 ----
    def on(self, pattern: str):
        """装饰器：订阅主题（支持 + / # 通配符），处理函数签名为 fn(topic, payload_dict)。"""
        def deco(fn):
            self._handlers.append((pattern, fn))
            return fn
        return deco

    def every(self, seconds: float, fn):
        self._timers.append([seconds, fn, time.monotonic() + seconds])

    # ---- 发布 ----
    def publish(self, topic: str, payload: dict, retain: bool = False, qos: int = 0):
        payload.setdefault("ts", now_ms())
        self.client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=qos, retain=retain)

    # ---- MQTT 回调 ----
    def _on_connect(self, client, userdata, flags, reason_code, properties):
        log.info("%s connected to %s:%s (%s)", self.name, self.host, self.port, reason_code)
        for pattern in {p for p, _ in self._handlers}:
            client.subscribe(pattern, qos=1)
        self.publish(self.status_topic, {"name": self.name, "online": True}, retain=True, qos=1)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8")) if msg.payload else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            log.warning("%s: invalid JSON on %s", self.name, msg.topic)
            return
        for pattern, fn in self._handlers:
            if mqtt.topic_matches_sub(pattern, msg.topic):
                try:
                    with self.lock:
                        fn(msg.topic, payload)
                except Exception:
                    log.exception("%s: handler %s failed on %s", self.name, fn.__name__, msg.topic)

    # ---- 运行 ----
    def run(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        try:
            while not self._stop.is_set():
                t = time.monotonic()
                for timer in self._timers:
                    interval, fn, due = timer
                    if t >= due:
                        timer[2] = t + interval
                        try:
                            with self.lock:
                                fn()
                        except Exception:
                            log.exception("%s: timer %s failed", self.name, fn.__name__)
                self._stop.wait(0.05)
        except KeyboardInterrupt:
            pass
        finally:
            self.publish(self.status_topic, {"name": self.name, "online": False}, retain=True, qos=1)
            time.sleep(0.2)
            self.client.loop_stop()
            self.client.disconnect()

    def stop(self):
        self._stop.set()


def setup_logging():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
