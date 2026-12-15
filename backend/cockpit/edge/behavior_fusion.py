"""驾驶行为模型（Revitsone MobileViT）与 DMS 几何判定的融合。

DMS 的疲劳 / 分心状态机只看人脸几何特征（EAR、PERCLOS、头部姿态）。驾驶行为模型看整帧画面，能发现
打电话、喝水、看手机这类几何特征抓不到的分心。融合规则保守：

- 只把 DMS 判为 normal 的状态升级为 distracted，不改动 tired / asleep（疲劳仍由几何特征负责）；
- 行为模型必须在最近一个时间窗内持续给出高置信度的“分心类”结果才生效（默认 3 s 窗口内至少跨 2 s，
  且 70% 以上的样本是分心类），避免单帧误判；一旦生效，要降到 40% 以下才解除（滞回）；
- 模型没有配置或推理失败时，DMS 照常工作，状态里只附带 behavior_error。

类别名来自模型 json 的 labels，用关键词归类；归类不对时用环境变量 DRIVER_BEHAVIOR_MAP 覆盖，
例如 {"DangerousDriving": "distracted", "Drinking": "safe"}。取值：safe / distracted / drowsy / dangerous / ignore。
"""

import json
import logging
import os
import time
from collections import deque

log = logging.getLogger(__name__)

try:
    MIN_CONF = float(os.environ.get("DRIVER_BEHAVIOR_MIN_CONF", 0.6))
    if not 0 <= MIN_CONF <= 1:
        raise ValueError
except ValueError:
    log.warning("DRIVER_BEHAVIOR_MIN_CONF 无效，使用默认值 0.6")
    MIN_CONF = 0.6
WINDOW_S = 3.0
MIN_SPAN_S = 2.0
ON_RATIO = 0.7
OFF_RATIO = 0.4

# 关键词按顺序匹配（先危险 / 疲劳 / 分心，最后才是安全）
KEYWORDS = (
    ("dangerous", ("danger", "aggress", "reckless", "危险")),
    ("drowsy", ("sleep", "drows", "fatigue", "yawn", "tired", "瞌睡", "疲劳", "哈欠")),
    ("distracted", ("distract", "phone", "text", "talk", "call", "radio", "reach", "makeup", "hair", "drink",
                    "eat", "passenger", "手机", "电话", "喝水", "分心", "回头")),
    ("safe", ("safe", "normal", "attentive", "focus", "安全", "正常")),
)
INATTENTIVE = {"distracted", "dangerous"}


def categorize(label: str, mapping: dict | None = None) -> str:
    """把模型类别名归成 safe / distracted / drowsy / dangerous / unknown（ignore 也归为 unknown）。"""
    if mapping is None:
        try:
            mapping = json.loads(os.environ.get("DRIVER_BEHAVIOR_MAP", "{}"))
        except json.JSONDecodeError:
            log.warning("DRIVER_BEHAVIOR_MAP 不是合法 JSON，已忽略")
            mapping = {}
    if label in mapping:
        value = mapping[label]
        return value if value in ("safe", "distracted", "drowsy", "dangerous") else "unknown"
    low = (label or "").lower()
    if any(w in low for w in ("unsafe", "not_safe", "not safe", "notsafe")):
        return "dangerous"   # "unsafe" 里含有 "safe"，必须先排除
    for category, words in KEYWORDS:
        if any(w in low for w in words):
            return category
    return "unknown"


class BehaviorTracker:
    """每个摄像头连接一个实例：把逐帧分类结果平滑成“持续分心”的判断。"""

    def __init__(self, clock=time.monotonic, min_conf=MIN_CONF):
        self.min_conf = min_conf
        self.clock = clock
        self.samples = deque()   # (t, inattentive: bool)
        self.active = False

    def reset(self):
        self.samples.clear()
        self.active = False

    def feed(self, category: str, confidence: float) -> bool:
        now = self.clock()
        self.samples.append((now, category in INATTENTIVE and confidence >= self.min_conf))
        while self.samples and now - self.samples[0][0] > WINDOW_S:
            self.samples.popleft()
        span = self.samples[-1][0] - self.samples[0][0]
        ratio = sum(1 for _, bad in self.samples if bad) / len(self.samples)
        if self.active:
            self.active = ratio >= OFF_RATIO
        else:
            self.active = span >= MIN_SPAN_S and ratio >= ON_RATIO
        return self.active


def fuse_state(state: dict, tracker: BehaviorTracker, result: dict, alert_map: dict | None = None, mapping=None) -> dict:
    """result 是 DriverBehaviorClassifier.classify 的返回值。返回融合后的新状态字典。"""
    label, conf = result["behavior"], float(result["confidence"])
    category = categorize(label, mapping)
    active = tracker.feed(category, conf)
    out = {**state, "behavior": label, "behavior_confidence": round(conf, 3),
           "behavior_category": category, "behavior_inattentive": active}
    if active and state.get("level") == "normal":
        out["level"] = "distracted"
        out["distraction_source"] = "behavior_model"
        if alert_map and "distracted" in alert_map:
            out["alert"] = alert_map["distracted"]
    return out


def apply_behavior(classifier, tracker: BehaviorTracker, rgb, state: dict, alert_map: dict | None = None) -> dict:
    """融合入口：模型不可用或推理失败时返回原状态（附 behavior_error），不影响 DMS。"""
    try:
        result = classifier.classify(rgb)
    except Exception as e:   # noqa: BLE001 - 行为模型是增强项，任何失败都不能拖垮 DMS
        log.warning("驾驶行为模型推理失败：%s", e)
        return {**state, "behavior_error": str(e)}
    return fuse_state(state, tracker, result, alert_map)


class BehaviorFusion:
    """每个 DMS 会话独立计时，与 HTTP 接口共享带锁的分类器。"""
    def __init__(self):
        self.path = os.getenv("DRIVER_BEHAVIOR_ONNX")
        self.classifier = None
        self.mapping = None
        self.reset()

    def reset(self):
        self.error = None
        self.tracker = None

    def predict(self, rgb):
        if self.classifier is None:
            from .server import DriverBehaviorClassifier
            self.classifier = DriverBehaviorClassifier()
        return self.classifier.classify(rgb)

    def apply(self, state, rgb, alerts):
        if not self.path or state.get("calibrating"):
            return state
        try:
            result = self.predict(rgb)
            if self.tracker is None:
                self.tracker = BehaviorTracker()
            self.error = None
            return fuse_state(state, self.tracker, result, alerts, self.mapping)
        except Exception as exc:
            self.error = str(exc)
            self.tracker = None
            return {**state, "behavior_error": self.error}
