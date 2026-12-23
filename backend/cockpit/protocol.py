"""MQTT 主题、优先级和设备定义：所有智能体共用的消息协议。"""

# 归一化仿真控制量。沿用最初版本的对照点，未做实车光度或人体标定。
LIGHT_REFERENCE = 80
LIGHT_TARGETS = (70, 75, 80, 85, 90)


def demo_light_target(value):
    return value if type(value) is int and value in LIGHT_TARGETS else LIGHT_REFERENCE


# ---- 主题 ----
SENSOR = "cabin/sensor/{name}"            # 仿真器/真实传感器 -> 各智能体
SENSOR_ALL = "cabin/sensor/+"
DRIVER_STATE = "cabin/state/driver"       # 驾驶员状态监测智能体发布
DMS_STATUS = "cabin/dms/status"           # 浏览器 DMS 生命周期 / 心跳；仿真器据此让出驾驶员数据源
PASSENGER_STATE = "cabin/state/passenger" # 乘客需求理解智能体发布
SAFETY_ALERT = "cabin/alert/safety"       # 安全预警智能体发布
UTTERANCE = "cabin/input/utterance"       # 乘客语音转写后的文本（第一步由 HMI 输入框模拟）
CMD_REQUEST = "cabin/cmd/request/{device}"  # 智能体 -> 仲裁器：操作请求
CMD_REQUEST_ALL = "cabin/cmd/request/+"
CMD_EXEC = "cabin/cmd/exec/{device}"      # 仲裁器 -> 执行器 / HMI：最终执行
CMD_EXEC_ALL = "cabin/cmd/exec/+"
EXEC_ACK = "cabin/actuator/ack"          # 执行器回报 decision_id、设备、动作、实际值及 ok
EXEC_STATE = "cabin/actuator/state"      # 执行器定期回读，重启或丢失回执后校准状态
DEVICE_STATE = "cabin/device/state"       # 仲裁器发布的设备当前状态（retained）
JOINT_PLAN = "cabin/coordination/plan"   # 每批候选动作、来源、权重与协商结果
DECISION = "cabin/decision"               # 仲裁器每次裁决的记录
AGENT_STATUS = "cabin/agent/status/{name}"  # 智能体在线状态（retained + 遗嘱消息）
AGENT_STATUS_ALL = "cabin/agent/status/+"
SIM_CONTROL = "cabin/sim/control"         # HMI -> 仿真器：切换场景
SIM_STATUS = "cabin/sim/status"           # 仿真器 -> HMI：当前场景与旁白
SIM_RESET = "cabin/sim/reset"             # 仿真器 -> 仲裁器：场景重置，清空占用（仅演示用）
PASSENGER_EMOTION = "cabin/state/passenger_emotion"  # 边缘推理服务发布的乘客表情
PASSENGER_SPEECH_EMOTION = "cabin/state/passenger_speech_emotion"  # RAVDESS 语音情绪（含 calm）
DRIVER_BEHAVIOR = "cabin/state/driver_behavior"  # 边缘推理服务：驾驶行为图像分类（Revitsone MobileViT）
PREFERENCE = "cabin/state/preference"     # 记录器发布的乘客偏好（retained）
AGENT_ASK = "cabin/agent/ask"             # HMI 或乘客需求 -> 独立智能助手：提问 {text, seat}
AGENT_TRACE = "cabin/agent/trace"         # 智能助手每一轮的工具调用、观察结果和最终回复
AGENT_CANCEL = "cabin/agent/cancel"       # HMI -> 取消正在进行的对话
HMI_RECOMMEND = "cabin/hmi/recommend"     # 需乘客确认的推荐卡片
HMI_FEEDBACK = "cabin/hmi/feedback"       # 乘客确认/拒绝推荐
HMI_NOTICE = "cabin/hmi/notice"           # 已自动执行的低风险操作，在 HMI 上提示
EMOTION_SERVICE_CONTROL = "cabin/emotion_service/control"  # HMI -> 表情主动服务模式 / 重置
EMOTION_SERVICE_STATUS = "cabin/emotion_service/status"    # 乘客智能体 -> 当前模式与触发进度

# ---- 优先级（数值越大越优先）----
PRIORITY = {
    "safety": 4,              # 安全预警
    "driver_state": 3,        # 驾驶员疲劳/分心引起的调节
    "passenger_explicit": 2,  # 乘客明确指令
    "comfort_auto": 1,        # 舒适性自动调节
}

# 某优先级的请求被执行后，对同一设备设置项"占用"多少秒：
# 占用期内更低优先级的请求会被拒绝，同级或更高优先级的请求可以覆盖（同级按时间新者优先）。
HOLD_SECONDS = {
    "safety": 30,
    "driver_state": 60,
    "passenger_explicit": 120,
    "comfort_auto": 0,
}

# ---- 设备与可执行动作 ----
# 数值型: (最小值, 最大值)；枚举型: 取值集合；布尔型: bool
DEVICES = {
    "hvac": {
        "set_temp": (16.0, 30.0),            # 主驾温区
        "set_temp_passenger": (16.0, 30.0),  # 副驾温区（后排跟随副驾温区）
        "fan": (0, 7),
        "air_mode": {"recirc", "fresh"},
    },
    "seat_heater": {"level": (0, 3)},
    "cabin_light": {"brightness": (0, 100)},
    "seatbelt": {"pretension": bool},
    "media": {
        "playlist": {"off", "light", "energetic"},
        "volume": (0, 30),
    },
}

# 给云端大模型看的设备说明（取值范围与 DEVICES 一致）
DEVICE_DOC = {
    "hvac.set_temp": "主驾温区设定温度，16–30 ℃",
    "hvac.set_temp_passenger": "副驾温区设定温度，16–30 ℃",
    "hvac.fan": "空调风量，0–7 档",
    "hvac.air_mode": "循环模式，recirc（内循环）或 fresh（外循环）",
    "seat_heater.level": "座椅加热，0–3 档",
    "cabin_light.brightness": "车内灯光亮度，0–100",
    "media.playlist": "音乐，off（关闭）/ light（轻音乐）/ energetic（动感音乐）",
    "media.volume": "媒体音量，0–30",
}

# 主动服务时可以直接执行、只需在 HMI 提示的低风险设置项；其余设置项先发推荐卡片等乘客确认
LOW_RISK_SETTINGS = {"cabin_light.brightness"}

DEFAULT_DEVICE_STATE = {
    "hvac.set_temp": 24.0,
    "hvac.set_temp_passenger": 24.0,
    "hvac.fan": 3,
    "hvac.air_mode": "recirc",
    "seat_heater.level": 0,
    "cabin_light.brightness": 20,
    "seatbelt.pretension": False,
    "media.playlist": "off",
    "media.volume": 12,
}

DRIVER_LEVELS = ("normal", "distracted", "tired", "asleep")
EMOTIONS = ("anger", "contempt", "disgust", "fear", "happiness", "neutral", "sadness", "surprise")
FATIGUE_LEVELS = {"tired", "asleep"}
INATTENTIVE_LEVELS = {"distracted", "tired", "asleep"}


TEMP_ZONES = ("set_temp", "set_temp_passenger")
# 涉及乘客偏好的设置项：智能助手只有在乘客明确说出时才能直接执行，否则只能发推荐卡片
PREFERENCE_SETTINGS = {"hvac.set_temp", "hvac.set_temp_passenger", "media.playlist", "media.volume"}

# 驾驶员疲劳分级（DMS 和仿真器共用）
FATIGUE_GRADES = ("正常", "轻度疲劳", "中度疲劳", "重度疲劳 / 闭眼")


def setting_key(device: str, action: str) -> str:
    return f"{device}.{action}"


def temp_action(seat: str | None) -> str:
    """座位 → 对应温区的空调动作：主驾用 set_temp，其余座位用副驾温区。"""
    return "set_temp" if seat == "driver" else "set_temp_passenger"


def fatigue_grade(level: str, score: float | None = 0.0, eyes_closed_s: float = 0.0, yawns: int = 0) -> int:
    """四级疲劳：0 正常 / 1 轻度 / 2 中度 / 3 重度或闭眼。
    重度：连续闭眼（asleep）或评分 ≥ 0.7；中度：评分 ≥ 0.4（即 tired）；轻度：评分 ≥ 0.2 或窗口内打过哈欠。"""
    score = score or 0.0
    if level == "asleep" or eyes_closed_s >= 1.5 or score >= 0.7:
        return 3
    if level == "tired" or score >= 0.4:
        return 2
    if score >= 0.2 or yawns >= 1:
        return 1
    return 0

# 实时协商。最终控制权只在仲裁器，协商消息不作为设备指令。
ASSIST_RECOMMEND = "cabin/agent/recommend"
# 仲裁端总预算与接收方校验使用同一上限，包含收集窗口。
NEGOTIATION_BUDGET_MS = 500
NEG_START = "cabin/negotiation/propose"
NEG_CFP = "cabin/negotiation/cfp"
NEG_COUNTER = "cabin/negotiation/counter"
NEG_CANDIDATE = "cabin/negotiation/candidate"
NEG_VOTE = "cabin/negotiation/vote"
NEG_RESULT = "cabin/negotiation/result"
NEG_CANCEL = "cabin/negotiation/cancel"
NEG_TRACE = "cabin/negotiation/trace"
