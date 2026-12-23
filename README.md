# 智能座舱主动服务系统 MVP

消息链路"传感器 → 智能体 → 仲裁器 → 执行器 / HMI"已经跑通，并接入了摄像头驾驶员监测、语音转写、乘客表情识别、云端大模型和主动服务。车内环境传感器和雷达仍由仿真器产生；驾驶员状态可以用仿真数据，也可以在网页中开启摄像头，或通过命令行 `--dms` 接入。

![首页](docs/screenshots/home.png)

## 功能一览

| 方向 | 功能 |
|---|---|
| 多智能体协同 | 环境调节、安全预警、乘客需求、驾驶员监测、智能助手各自独立运行，只通过 MQTT 发请求；仲裁器按 安全 > 驾驶员状态 > 乘客指令 > 舒适调节 统一裁决，按设置项占用（可用 `hold_s` 缩短），每次裁决写入 SQLite |
| 智能助手（ReAct） | 多轮"模型判断 → 调用工具 → 执行 → 观察结果 → 再判断"，最多 4 轮；工具的观察结果里带有仲裁器的裁决（已执行 / 被谁占用而拒绝 / 需要乘客确认），模型据此调整做法；云端大模型不可用时用本地规则走同样的链路 |
| 边云混合 | 边缘：MediaPipe 驾驶员监测、faster-whisper 语音转写、ONNX 表情识别；云端：OpenAI 兼容大模型（DeepSeek / 通义千问），超时 5 秒、断网自动降级 |
| 主动服务 | 环境智能体自动调温（双温区、带滞回）、换气；乘客表情触发主动推荐；低风险操作直接执行可撤销，偏好类操作发推荐卡片；从确认执行的乘客调温指令中学习偏好温度 |
| 驾驶员安全 | 四级疲劳（正常 / 轻度 / 中度 / 重度或闭眼），结合连续闭眼时长、PERCLOS、哈欠次数、握力；中文语音播报（同一级别有冷却）；分心时碰撞预警阈值放大 1.2 倍 |
| HMI | 车机风格：左侧导航、顶部状态栏、底部常驻双温区空调条；首页 / 座舱环境 / 智能助手 / 安全与驾驶员 / 协同决策 / 数据日志六个页面，1280×720 不滚动，窄屏降级为单列 |

界面的布局思路（左侧导航栏、底部常驻空调条、助手页"对话 + 工具调用轨迹"）参考了 [DrivePilot-Cockpit](https://github.com/WaitsKid/DrivePilot-Cockpit)。该项目是非商业许可，本项目没有使用它的任何代码、图片、图标或音频，界面、图标和交互都是自己实现的。

## 目录结构

```
cockpit-mvp/
├── docker-compose.yml        # Mosquitto broker（1883 给 Python，9001 WebSocket 给 HMI）
├── mosquitto/mosquitto.conf
├── backend/
│   ├── requirements.txt       # 基础依赖（消息链路 + 仿真）
│   ├── requirements-dms.txt   # 第三步：MediaPipe、OpenCV
│   ├── requirements-edge.txt  # 第四步：FastAPI、faster-whisper、ONNX Runtime、EmotiEffLib
│   ├── requirements-speech-emotion.txt # 可选：Wav2Vec2 / RAVDESS 语音情绪
│   ├── models/                # 下载的模型文件（不进 git）
│   ├── cockpit/
│   │   ├── protocol.py       # MQTT 主题、优先级、设备定义（所有智能体共用）
│   │   ├── bus.py            # 智能体基类：连接、订阅分发、定时任务、在线状态
│   │   ├── arbiter.py        # 仲裁器：按优先级裁决所有设备操作请求
│   │   ├── coordinator.py    # 独立协商中心，管理反提案和投票
│   │   ├── negotiation.py    # 各参与进程的范围评估、条件核验与投票
│   │   ├── coordination.py   # 收集非紧急请求、计算可接受范围与动态权重、按项回退
│   │   ├── recorder.py       # 把传感器数据、事件、决策、推荐反馈写入 SQLite，并更新偏好
│   │   ├── preference.py     # 偏好学习（偏好温度指数滑动平均等）
│   │   ├── cloud_llm.py      # 云端大模型配置（OpenAI 兼容接口）+ 断网时的本地兜底规则
│   │   ├── agent_react.py    # 智能助手：ReAct 多轮工具调用（工具白名单、护栏、本地规则模拟）
│   │   ├── simulator.py      # 传感器仿真器 + 演示场景脚本
│   │   ├── run_all.py        # 一键启动全部进程
│   │   ├── edge/server.py    # 边缘推理服务：/dms/ws 驾驶员、/asr 语音、/emotion/face 表情
│   │   ├── edge/dms.py       # 浏览器逐帧 DMS：独立标定、复用疲劳与分心状态机
│   │   ├── edge/speech_emotion.py # 本地八类语音情绪模型加载和推理
│   │   ├── edge/audio.py     # 转写 / 情绪 / 训练共用的音频解码与裁剪
│   │   └── agents/
│   │       ├── environment.py    # 环境调节智能体（目标温度来自学到的偏好）
│   │       ├── safety.py         # 安全预警智能体（TTC）
│   │       ├── assistant.py      # 独立 ReAct 助手、工具执行器与取消机制
│   │       ├── passenger.py      # 乘客需求：本地规则、智能助手入口、表情触发的主动服务、推荐反馈
│   │       └── driver_monitor.py # 驾驶员状态监测：摄像头 + MediaPipe（EAR / PERCLOS / MAR / 头部姿态 / 视线 / 握力）
│   └── tests/                 # 单元测试（pytest）
├── hmi/                      # Vue 3 + Vite + mqtt.js 车载界面；broker.js 是无 Docker 时用的本地 MQTT broker
├── experiments/              # 第六步：训练、导出、量化、时延对比、主动 vs 被动实验
└── docs/screenshots/         # 界面截图
```

## 运行

需要 Python 3.10+、Node.js 20.19+。本机已经配置好 `backend/.venv`（Python 3.12）和 HMI 依赖（`hmi/node_modules`）。在新电脑上先按下列命令安装依赖。

**1. 启动 MQTT broker**（三选一）

```bash
cd hmi && npm run broker               # 项目自带的本地 broker（不需要 Docker，首次先 npm ci）
docker compose up -d                   # 或用 Docker 跑 Mosquitto
mosquitto -c mosquitto/mosquitto.conf  # 或本机安装的 Mosquitto
```

**2. 启动后端（所有智能体 + 仿真器）**

```bash
cd backend
# 新环境：python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements-edge.txt
source .venv/bin/activate              # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m cockpit.run_all --scenario demo
```

`--scenario` 可选 `baseline`、`fatigue`、`cold_conflict`、`air_quality`、`collision`、`distracted_collision`、`negotiation`（联合协商）、`demo`（依次播放原有场景，约 3 分钟）。也可以在 HMI 顶部点按钮切换场景。

**3. 启动边缘推理服务**（网页驾驶员摄像头、乘客表情、语音转写）

```bash
cd backend && source .venv/bin/activate
python -m cockpit.edge.server          # http://127.0.0.1:8000，接口文档在 /docs
```

**4. 启动 HMI**

```bash
cd hmi
npm run dev
```

浏览器打开 http://localhost:5173 （按 1280×720 车机屏设计）。broker 不在本机时用 `?broker=ws://<IP>:9001` 指定，边缘推理服务不在本机时用 `?edge=http://<IP>:8000`。先在页面上点一下，预警提示音才能播放（浏览器限制）。首次使用摄像头或麦克风时需要允许浏览器权限。

**在网页里使用两个摄像头功能**

- **安全与驾驶员 → 打开驾驶员摄像头**：选择设备后开启，正视镜头并保持睁眼 3 秒完成标定；随后实时显示 EAR、PERCLOS、闭眼时间、头部姿态及疲劳 / 分心状态。调整摄像头位置后点“重新标定”。
- **座舱环境 → 打开乘客摄像头**：每次识别结束后间隔 2 秒再采样，显示表情、置信度及推理耗时。首次识别可能需要下载 EmotiEffLib 模型。识别异常会显示原因并自动重试。
- 两个入口都支持选择和刷新摄像头。同一设备会共享采集，关闭其中一个不影响另一个；只有一台摄像头时，两种算法分析的是同一个画面。分别监测主驾和乘客时请选择各自的设备。
- 切换页面后监测继续运行，回到对应页面点“关闭摄像头”结束。刷新、关闭页面或设备断开时释放采集；连接中可以点“取消连接”。画面发送给 `edge` 配置的服务处理，不保存录像。
- 网页 DMS 运行时，仿真器自动暂停驾驶员状态发布；关闭时恢复，断网时最多等待约 8 秒恢复（5 秒心跳租期 + 3 秒发布间隔）。环境和雷达仿真继续运行。此模式用普通 `run_all` 启动，**不要同时加 `--dms`**，后者会在 Python 进程里另行打开摄像头。
- 摄像头页面必须通过 **localhost 或 HTTPS** 访问；直接使用局域网 HTTP IP 地址时浏览器会禁用摄像头。HTTPS 部署需要将 `edge` 配成 HTTPS（DMS 自动使用 WSS），MQTT 配成 WSS，并配置反向代理允许 WebSocket 升级。
- 未连接 MQTT 时仍可看到识别结果，并显示“当前仅显示识别结果”；此时识别结果不会触发座舱智能体联动。边缘服务未启动、没有摄像头、权限被拒或设备被占用时，页面会显示具体提示。

人脸关键点模型与依赖安装见下方。网页 DMS 接口为 `WS /dms/ws`，一条连接对应一次独立标定；每次发送一张 JPEG，收到 JSON 结果后再发下一帧。发送文本 `calibrate` 重新标定。每个边缘服务进程只接受一个驾驶员监测连接；无帧 5 秒后释放会话。`POST /emotion/face` 用于乘客表情，`GET /health` 返回 `dms_active` 和模型状态。

**接入真实摄像头的驾驶员监测（第三步）**

先下载 MediaPipe 人脸关键点模型（约 3.6 MB，边缘推理服务的人脸检测也用它）：

```bash
cd backend
mkdir -p models
curl -L -o models/face_landmarker.task \
  https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task
```

然后用 `--dms` 启动（仿真器会自动加 `--no-driver`，不再模拟驾驶员状态）：

```bash
python -m cockpit.run_all --scenario baseline --dms --dms-source 0 --dms-preview
# 单独调试：不连 MQTT，弹窗显示指标，30 秒后退出并把结果写到 JSONL
python -m cockpit.agents.driver_monitor --source 0 --no-mqtt --preview --duration 30 --log data/dms_run.jsonl
```

`--source` 可以是摄像头编号或视频文件。启动后前 3 秒请正视前方，用于标定头部姿态和睁眼时的 EAR（闭眼阈值取标定值 × 0.7）。macOS 第一次使用摄像头时，要在 系统设置 → 隐私与安全性 → 摄像头 中允许终端（或你使用的 IDE）访问。如果低头时 pitch 显示为负数，加 `--pitch-sign -1`。

判定规则（`driver_monitor.py` 里的 `DriverStateMachine`，参数在 `DmsConfig`）：

| 级别 | 条件 | 提醒 |
|---|---|---|
| asleep | 连续闭眼 ≥ 1.5 s | urgent（红色告警 + 蜂鸣） |
| tired | 疲劳评分 ≥ 0.4。评分 = 0.6 × min(1, PERCLOS/0.15) + 0.15 × 哈欠（2 分钟内 2 次记满）+ 0.1 × 点头（60 秒内 2 次记满）+ 0.15 × 双手脱离方向盘（握力 < 5 N 持续 3 s） | reminder |
| distracted | 偏头 > 30°、持续低头 > 25°、视线偏离或检测不到人脸，持续 ≥ 2 s | reminder |

级别升高立即生效，降低需要持续 3 秒，避免眨眼或短暂转头导致级别来回跳。PERCLOS 窗口为 60 秒，数据不足 10 秒时不参与评分。

**云端大模型（第四步）**

模糊请求（如"有点闷，想安静一会儿"）在后台调用 OpenAI 兼容接口，返回的动作只允许 `protocol.DEVICES` 里的设备，取值会被截断到合法范围，超时 5 秒。没有配置 key、超时或出错时自动退回本地兜底规则。结果以推荐卡片的形式出现在 HMI 右下角，标明来源（云端大模型 / 本地兜底规则），乘客确认后才执行。

```bash
export LLM_API_KEY=sk-...                                   # 默认 DeepSeek（deepseek-chat）
# 通义千问：
export LLM_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1 LLM_MODEL=qwen-plus
python -m cockpit.cloud_llm 有点闷，想安静一会儿               # 单独测试
```

**边缘推理服务的模型**

- 语音转写：faster-whisper，默认 `tiny` + `int8`（环境变量 `ASR_MODEL`、`ASR_COMPUTE_TYPE`、`ASR_PROMPT`；转写文本会经 `clean_asr_text()` 去掉汉字 / 数字之间多余的顿号和空格），首次使用时从 Hugging Face 下载。`/asr?engine=sensevoice` 可切换到 SenseVoice（需要另外 `pip install funasr torch torchaudio`）。
- 模型下载过一次后会缓存（Hugging Face 缓存在 `~/.cache/huggingface`），之后可以设 `HF_HUB_OFFLINE=1` 离线启动。如果本机代理（`https_proxy`）不通，下载前先 `env -u https_proxy -u http_proxy ...` 绕过。
- 本机实测（Tingting 合成语音，单句冒烟，不是系统评测）：faster-whisper tiny 转写一句 1.4–2.2 秒的话约 0.1 秒；FP32 与 int8、tiny / base / small 的时延、字错率和指令正确率对比见 [语音转写实验记录](experiments/results/2026-11-22-asr-experiments.md)；tiny 会把同音字认错（如"闷"→"问"），需要更准时可设 `ASR_MODEL=small`。
- 驾驶行为：`POST /behavior/driver` 上传整帧图片，由 `DRIVER_BEHAVIOR_ONNX=models/driver_behavior_mvit_xxs_128.onnx`（同名 `.json` 写 labels / img_size / mean / std）分类，结果发布到 `cabin/state/driver_behavior`；未配置时返回 503，`/health` 的 `driver_behavior` 字段给出加载状态。**配置了 `DRIVER_BEHAVIOR_ONNX` 时，行为模型会并入浏览器摄像头的 DMS 判定**（`edge/behavior_fusion.py`）：每帧同时跑行为分类，只在最近 3 秒内持续（跨度 ≥ 2 秒、≥ 70% 的帧）出现置信度 ≥ 0.6 的分心类（打电话、看手机、喝水等）时，把 DMS 判为 `normal` 的状态升级为 `distracted`（`distraction_source: behavior_model`）；`tired` / `asleep` 仍只由 MediaPipe 几何特征（EAR / PERCLOS / 头部姿态）给出，不被行为模型改动。状态里附带 `behavior`、`behavior_confidence`、`behavior_category`、`behavior_inattentive`；行为模型不可用或推理失败时 DMS 照常工作，只附带 `behavior_error`。类别按模型 json 里的 labels 用关键词归类，归错时用环境变量 `DRIVER_BEHAVIOR_MAP='{"Drinking": "safe"}'` 覆盖（取值 safe / distracted / drowsy / dangerous），置信度阈值用 `DRIVER_BEHAVIOR_MIN_CONF` 调整。该融合只在单元测试和模拟下验证过，没有在真实摄像头画面上评估，网络摄像头只拍到脸时行为模型的准确率可能明显低于数据集上的 93.5%。
- 表情识别：人脸框来自上面的 `face_landmarker.task`；分类默认用 EmotiEffLib 的 ONNX 模型（首次使用时下载到 `~/.emotiefflib`）。本轮训练好的模型可在 `backend/` 下用 `EMOTION_BACKEND=onnx EMOTION_ONNX=models/emotion_mvit_xxs_128.onnx` 加载。

**运行测试**

```bash
cd backend && source .venv/bin/activate
python -m pytest tests
# 前端摄像头共享、释放与权限恢复测试
cd ../hmi && npm test
```

**端到端检查（需要 broker、仲裁器和乘客需求智能体已在运行）**：`python experiments/e2e_notice_check.py` 用 MQTT 驱动两个场景并自动判定——灯光被驾驶员状态占用时，乘客情绪触发的主动服务必须被仲裁器拒绝且 HMI 不出现“已调到 30%”的提示；灯光空闲时，提示必须出现在仲裁器“已执行”之后，撤销恢复到执行前的亮度。结果和修复前后的对比见 [端到端验证记录](experiments/results/2026-11-23-e2e-notice.md)。

## RAVDESS 语音情绪：训练和接口

接口为 `POST /emotion/speech`，使用预训练 Wav2Vec2 在 RAVDESS 上微调，与语音转写 `/asr` 分开。八类为 `neutral / calm / happiness / sadness / anger / fear / disgust / surprise`，顺序对应 RAVDESS 文件名的 01–08；保留 calm，不与人脸表情的 contempt 混用。

**安装与训练**（以下命令均从项目根目录运行）：

```bash
backend/.venv/bin/python -m pip install -r backend/requirements-speech-emotion.txt
# 将 Audio_Speech_Actors_01-24.zip 解压到 experiments/data/ravdess/，保留 Actor_01…Actor_24 目录
backend/.venv/bin/python experiments/train_speech_emotion.py \
  --data experiments/data/ravdess \
  --out experiments/runs/ravdess_wav2vec2 \
  --epochs 10 --batch-size 4 --lr 1e-5
```

默认下载 `facebook/wav2vec2-base` 预训练编码器，冻结底层卷积特征编码器，微调 Transformer 和分类头；自动选择 CUDA / MPS / CPU，也可指定 `--device cpu`。冻结整个编码器、仅训练分类头的基线可加 `--head-only --lr 1e-3`；离线时将 `--base-model` 指向已下载的本地 Wav2Vec2 目录。输出目录非空时拒绝覆盖。

- **演员划分**：默认训练 01–16，验证 17–20，测试 21–24，同一演员不跨集合；可用 `--train-actors`、`--val-actors`、`--test-actors` 指定范围或逗号分隔编号。三个集合均需覆盖八类。重复录音编号、演员重叠或错误文件名会报错。只读取 `03-01-*.wav`（audio-only speech），排除歌曲。
- **预处理**：PyAV 解码为 16 kHz 单声道，默认最多使用居中的 8 秒。训练和推理共用裁剪代码及保存的特征提取器。`--max-seconds` 写入模型元数据；静音或短于 0.25 秒的片段会报错。
- **评估**：使用训练集类别频率加权损失，按验证集 macro-F1 保存最佳模型，模型选定后才评估保留测试演员。报告包含 accuracy、macro-F1、balanced accuracy、每类 precision / recall / F1 / support 和混淆矩阵。
- **产物**：`best/` 内有 safetensors 权重、配置、特征提取器和 `speech_emotion_meta.json`，边缘服务直接加载。`splits.json` 保存实际文件、演员与类别统计，`history.json` 保存逐轮记录，`metrics.json` 保存验证和测试指标。

**启动与调用**：

```bash
SPEECH_EMOTION_MODEL="$PWD/experiments/runs/ravdess_wav2vec2/best" \
  backend/.venv/bin/python -m uvicorn cockpit.edge.server:app --app-dir backend --port 8000

curl -X POST 'http://127.0.0.1:8000/emotion/speech?seat=front_passenger&publish_result=false' \
  -F 'audio=@experiments/data/ravdess/Actor_01/03-01-01-01-01-01-01.wav'
```

上传字段为 `audio`，支持 WAV / WebM / Ogg / MP3 等 PyAV 可解码格式；限制 10 MB、解码后 30 秒。超过模型窗口时按训练相同策略居中裁剪，响应的 `truncated`、`audio_s`、`used_audio_s` 说明实际使用范围。结果还包括八类分数、最高分类和置信度、采样率、模型来源及解码 / 加载 / 推理 / 总耗时。

`seat` 为 `driver/front_passenger/rear_left/rear_right`。默认发布到 `cabin/state/passenger_speech_emotion`；`publish_result=false` 仅返回 HTTP 结果。该主题由乘客需求智能体订阅，与表情融合后参与主动服务（规则见“主动服务”一节）；`seat=driver` 的语音不触发乘客服务。推理在线程池执行，不阻塞驾驶员摄像头；请求结束时清理临时音频。

模型按需在本地 CPU 加载，推理时不下载模型。`GET /health` 的 `speech_emotion` 字段返回配置、目录存在和加载状态。未配置模型或缺依赖返回 503；空音频、损坏 / 静音 / 过短 / 过长音频或非法 seat 返回 400，上传超限返回 413。

数据来源：[RAVDESS 官方页](https://zenodo.org/records/1188976)，只需 `Audio_Speech_Actors_01-24.zip`。这是英语表演式情绪语音；中文车内语音及真实噪声场景应另设测试集，RAVDESS 分数不等同于中文座舱效果。预训练流程参考 [Hugging Face 音频分类文档](https://huggingface.co/docs/transformers/tasks/audio_classification)。

自动测试使用极小随机模型和合成波形，只验证“训练 → 保存 → API 加载 → 推理”的产物兼容性，测试用权重不是可用的情绪模型。完整训练结果（演员 21–24 的 240 条保留测试集：准确率 74.58%，macro-F1 73.61%）见 [实验记录](experiments/results/2026-11-04-experiments.md)。

## 智能助手（ReAct 多轮工具调用）

![智能助手](docs/screenshots/assistant.png)

```
乘客："有点闷，想安静一会儿"
  → 第 1 轮 get_cabin_state            读取设备、传感器、驾驶员 / 乘客状态
  → 第 2 轮 request_action air_mode=fresh   仲裁器：无变化（已经是外循环）
           request_action fan=7            仲裁器：拒绝，被驾驶员监测（驾驶员状态）占用，剩余 51 秒
           recommend volume=4              已发推荐卡片（音量是偏好设置，乘客没明确说）
  → 最终回复："当前已经是外循环。风量调到 7 档（驾驶员状态优先，暂不能调整）。建议音量调到 4，请在推荐卡片上确认。"
```

- 代码：`backend/cockpit/agent_react.py`，入口在独立进程 `agents/assistant.py`。HMI 和乘客需求智能体均通过 `cabin/agent/ask` 提交请求，助手经 `cabin/agent/recommend` 请求乘客进程管理推荐卡片。
- 工具白名单（OpenAI tools / JSON Schema）：`get_cabin_state`、`request_action(device, action, value)`、`recommend(actions, reason)`。参数按 `protocol.DEVICES` 校验，非法参数返回 `invalid`。
- `request_action` 以 `source=assistant`、乘客指令优先级发给仲裁器，并等待同一 `request_id` 的裁决（最多 2 秒），把"已执行 / 无变化 / 被谁占用而拒绝"原样作为观察结果交回模型。智能助手调温度时按体感类指令只占用 30 秒。
- 护栏：温度、音乐、音量属于偏好设置（`protocol.PREFERENCE_SETTINGS`），只有乘客话里明确提到时才能直接执行，否则返回 `needs_confirmation`，模型要改用 `recommend` 发推荐卡片；同一次对话里同一设置项只请求一次，避免被拒后反复重试。
- 最多 4 轮、总时限 30 秒，可取消（新提问或 `cabin/agent/cancel`）；每一步发布到 `cabin/agent/trace`，只包含工具名、参数、观察结果和最终回复，不包含模型的隐藏推理。
- 配置了 `LLM_API_KEY` 时用云端大模型的 tool calling；没有 key 或云端出错时切换到 `LocalRuleLLM`，用本地规则走同样的多轮链路（读状态 → 明确指令拆句后逐条请求 / 模糊需求按兜底规则拆成直接执行和推荐 → 被护栏退回的改发推荐 → 根据观察结果总结），方便离线演示。

## 双温区空调

`hvac` 有 `set_temp`（主驾温区）和 `set_temp_passenger`（副驾温区，后排跟随副驾）两个设置项，仲裁器按设置项分别占用。仿真器里两个温区各自向设定温度靠近，之间有热交换。

- 乘客说"有点冷 / 有点热""调到 26 度"时，调说话人所在的温区；话里说了"主驾 / 副驾 / 两边"时按话里的。
- 环境智能体给两个温区各自做滞回调节，风量两区共用；驾驶员疲劳时只给主驾温区降温。
- 偏好温度分主驾 / 副驾两项（`target_temp`、`target_temp_passenger`）。

## 驾驶员分级提醒

| 级别 | 条件（`protocol.fatigue_grade`） | HMI |
|---|---|---|
| 0 正常 | 评分 < 0.2，没有哈欠 | — |
| 1 轻度疲劳 | 评分 ≥ 0.2，或窗口内打过哈欠 | 蓝色提示条，语音"您有些疲劳了，请注意休息" |
| 2 中度疲劳 | 评分 ≥ 0.4（PERCLOS、哈欠、点头、脱手加权） | 黄色提示条，语音建议休息；环境智能体降主驾温度、加大风量、调亮灯光 |
| 3 重度 / 闭眼 | 连续闭眼 ≥ 1.5 s，或评分 ≥ 0.7 | 红色浮层 + 屏幕红框 + 蜂鸣，紧急语音（会打断其他播报） |

语音用浏览器 `speechSynthesis`（中文），同一条提醒 20 秒内不重复（重度 8 秒），顶部"播报开 / 关"可以关闭。分心时提示"请注意前方道路"。DMS 和仿真器都会发布 `fatigue_grade`。

![安全与驾驶员](docs/screenshots/safety.png)

## 界面截图

| 座舱环境 | 数据日志 |
|---|---|
| ![座舱环境](docs/screenshots/cabin.png) | ![数据日志](docs/screenshots/logs.png) |

截图在本机 1280×720 下用无头 Chrome 截取，场景为"疲劳驾驶"，加上模拟的乘客表情和两次智能助手提问。

## 消息协议

| 主题 | 发布者 → 订阅者 | 内容 |
|---|---|---|
| `cabin/sensor/<name>` | 仿真器 → 各智能体 | `cabin_temp`（`{value, driver, passenger}` 双温区）、`humidity`、`co2`、`ambient_light`、`seat_occupancy`、`steering_grip`、`front_radar` |
| `cabin/state/driver` | 驾驶员监测（或仿真器）→ 环境、安全、HMI | `{level: normal/distracted/tired/asleep, fatigue_grade: 0–3, fatigue_label, score, perclos, ear, mar, yaw, pitch, infer_ms, alert, simulated}` |
| `cabin/dms/status` | 网页驾驶员监测 → 仿真器、HMI | `{active, calibrating, source: browser, session_id}`；有效帧心跳，暂停 / 恢复仿真驾驶员 |
| `cabin/state/passenger` | 乘客需求 → HMI | `{text, intent, actions, needs_cloud}` |
| `cabin/alert/safety` | 安全预警 → HMI | `{level: none/warning/critical, ttc_s, warn_ttc_s, critical_ttc_s}` |
| `cabin/input/utterance` | HMI 输入框 / 边缘推理服务 /asr → 乘客需求 | `{text, source}` |
| `cabin/state/passenger_emotion` | 边缘推理服务 /emotion/face → 乘客需求、HMI | `{emotion, confidence, scores, face, infer_ms}` |
| `cabin/state/passenger_speech_emotion` | 边缘推理服务 /emotion/speech → 语音情绪订阅方 | `{emotion, confidence, scores, modality: speech, seat, audio_s, infer_ms}`；保留 calm 类别；乘客需求智能体订阅并与表情融合 |
| `cabin/agent/ask` | HMI 或乘客需求 → 智能助手 | `{text, seat}` |
| `cabin/agent/trace` | 智能助手 → HMI、记录器 | 每一步：`{session_id, type: user/tool_call/observation/fallback/final, round, tool, args, observation, text, source}` |
| `cabin/agent/cancel` | HMI → 乘客需求 | 取消正在进行的对话 |
| `cabin/hmi/recommend` | 乘客需求 → HMI、记录器 | 推荐卡片 `{recommendation_id, kind, title, text, actions, source: cloud/fallback/rules}` |
| `cabin/hmi/notice` | 乘客需求 → HMI | 已自动执行的低风险操作 `{notice_id, title, text, undo_s}` |
| `cabin/hmi/feedback` | HMI → 乘客需求、记录器 | `{recommendation_id, accepted}` 或 `{notice_id, undo}` |
| `cabin/state/preference` | 记录器（retained） | 学到的偏好 `{preferences: {target_temp, playlist, accept.*, reject.*}}` |
| `cabin/cmd/request/<device>` | 各智能体 → 仲裁器 | `{request_id, source, priority, device, action, value, reason, ts}` |
| `cabin/cmd/exec/<device>` | 仲裁器 → 执行器 | 待执行指令，携带 decision_id 和 expires_ms |
| `cabin/actuator/ack` | 执行器 → 仲裁器 | 回报 decision_id、device、action、ok 和实际 value |
| `cabin/actuator/state` | 执行器 → 仲裁器 | 每秒回读设备状态，用于重启或回执丢失后的校准 |
| `cabin/decision` | 仲裁器 → 记录器、HMI | 每次裁决的结果、原因、被谁拦截或覆盖了谁 |
| `cabin/device/state` | 仲裁器（retained） | 设备当前状态和占用情况 |
| `cabin/agent/status/<name>` | 各智能体（retained + 遗嘱） | 在线状态 |
| `cabin/sim/control`、`cabin/sim/status` | HMI ↔ 仿真器 | 切换场景、场景旁白 |
| `cabin/sim/reset` | 仿真器 → 仲裁器 | 场景重置时清空占用，避免上一个场景影响下一个（仅演示用） |

智能体之间**不直接控制设备**，一律发请求给仲裁器，由仲裁器统一下发。

在线执行需要配套启动新版仲裁器和仿真器。只有在 1 秒内收到匹配的成功回执并核对实际值后，仲裁器才发布 `executed`。无需改变设备值的请求仍可按原规则更新占用。失败或值不符记为 `failed`，超时记为 `timeout`。超时后的回读仅校准状态，不补记成功。离线实验的 `Arbiter.decide` 仍使用同步仿真假设。

推荐反馈按推荐 ID 统计一次。主副驾温度仅通过已执行的乘客明确指令学习，按裁决 ID 去重。接受推荐后调温失败或设定值未变化时，偏好温度保持原值。

## 五个智能体和实时协商

启动 MQTT、后端与 HMI 后，在左侧「协同决策」中点击「运行协商演示」。也可在 backend 目录运行 `python -m cockpit.run_all --scenario negotiation`。请使用仿真驾驶状态。网页摄像头或命令行 DMS 接管时，仿真器会停止发布驾驶员状态。页面仅展示连接后收到的消息，切换场景可重放。

驾驶员亮度 80% 沿用初版仿真对照，未经实车标定。「疲劳调光」和「强冲突」支持在运行前选择 70%–90% 的目标值。详见[亮度参数依据及七档配对实验](experiments/results/lighting_targets/README.md)。

第 09–12 章的[六组补充实验与反例](experiments/results/arbitration_evidence/README.md)覆盖延时与轮数、固定优先级、提前让步、亮度范围、调温过冲和动态权重保护。运行 `python experiments/arbitration_evidence.py` 可在独立目录复现。计时数据使用虚拟时钟，真实 MQTT 联调单独统计。

「协同决策」顶部选择场景后，点击「运行协商演示」。场景切换会重置仿真座舱。点击历史记录可回放，不会重复下发指令。

| 演示 | 场景参数 | 观察重点 |
|---|---|---|
| 一键重协商 | `neg_retry` | 乘客在首轮投票时将亮度上限收紧至 40%，第二轮放宽至 55% 仍无交集，第三轮放宽至 70%。点击流程图任一轮查看报价，点击「回放全程」重看。 |
| 疲劳调光 | `negotiation` | 三方提案、亮度共同范围、投票和设备确认 |
| 乘客休息 | `neg_rest` | 乘客希望调暗，环境智能体复核照明 |
| 空气质量 | `neg_air` | 高 CO₂ 下乘客要求增大风量，环境智能体复核换气及温控要求 |
| 一键回退（强冲突） | `neg_conflict` | 关灯操作对应固定 10% 亮度，与驾驶员要求无交集，显示仲裁回退原因 |

统计使用页面最近收到的最多 20 次协商。达成率和回退率以提交与回退次数之和为分母，重协商按独立会话计。驾驶员约束按每个已仲裁会话的驾驶员数值反提案核对。提案违反率统计其他参与方至少有一个原始目标越界的会话，缺少其他数值提案时跳过。仲裁后违反率单独核对最终仲裁值。点击「一键回退」可观察乘客的 10% 亮度目标越界，仲裁器回退到驾驶员目标后再检查是否合规。平均耗时只计有耗时记录的提交或回退。上述指标不代表执行成功率、实际驾驶风险或实验总体结论。切换场景保留页面记录，刷新页面会清空统计。

默认启动五个独立智能体进程（环境调节、安全预警、驾驶员监测、乘客需求、智能助手），另外启动协商中心、仲裁器、记录器和仿真器。进程退出后，启动器单独重启该进程，自动重启不恢复已中断的对话。驾驶员监测进程默认以 `--state-only` 订阅仿真或网页 DMS 状态并提出疲劳干预需求。开启 `--dms` 时在同一进程内采集摄像头。环境进程负责舒适与空气质量目标，安全进程发布风险和 P4 请求。

### 每轮协商的三个 MQTT 阶段

1. 仲裁器按设置项收集提案。跨来源请求使用 `cabin/negotiation/propose` 提交给独立协商中心，保留原始请求和每项的 `negotiation_id`。同批次各设置项共享 `plan_id`。
2. 协商中心广播 `cfp`。参与方复核设备和感知状态，通过 `counter` 返回当前约束。例如驾驶员疲劳时，若风量不足 4 档或处于闭眼状态，驾驶员进程将示例中的亮度下限提高到 70%。中控屏的手动目标由乘客进程代为确认，原始来源仍为 hmi。
3. 协商中心广播 `candidate`。各方再次核验并通过 `vote` 投票。所有参与方接受后，通过 `result` 返回仲裁器。仲裁器复核原始范围和占用，最终设备操作仍需回执。协调进程不能直接下发设备指令。

协议主题均以 `cabin/negotiation/` 为前缀。`trace` 提供逐轮记录，记录器将其写入 SQLite 的 `event_log`。任一参与方明确拒绝，或当前无交集但预授权让步后可能达成一致时，若原请求仍有效且剩余超过 50 ms，仲裁器可重新征询，最多三轮。每轮沿用原方案和截止时间，用新的 `negotiation_id` 隔离迟到消息，通过 `retry_of` 关联上一轮。`attempt` 表示协商轮次，`round` 表示轮内阶段。

数值提案默认依次释放 0%、50%、100% 的预授权让步空间，整数边界向内取整。灯光亮度有一个例外。若首轮反提案没有交集，但最大授权范围相交，且满足重协商条件，第二轮就启用完整预授权范围，第三轮可用于状态改变后的复核。若首轮已有候选但投票被拒，继续逐轮让步。每轮重新核验设备与感知约束。演示场景首轮模拟乘客临时改变意愿，先报出最大范围，再在投票时按初始范围复核。明确指定的数值和开关不自动放宽。最终拒绝、无交集、参与方离线或超时均回退到固定优先级。严重风险和场景重置通过 `cancel` 取消协商，迟到结果不再采用。每轮反提案与投票各等待最多 150 ms，总预算从收集开始计算为 500 ms。时间为本机原型参数，受事件循环调度影响。

「协同决策」在候选阶段展示固定权重和动态权重的计算结果。跨来源数值协商对两种方案使用同一反提案交集。疲劳、休息、换气分别关注驾驶员、乘客、环境目标。若重点方缺席，或动态方案增大了重点方的平均绝对偏差，就用常规权重计算的候选值参加投票。固定优先级则直接选最高优先级提案，两者含义不同。运行 `backend/.venv/bin/python experiments/negotiation_guard.py` 可回放原始权重实验。原消融脚本关闭这项保护以保留基线。

「温度对照」展示双区即时实测、设定和学习偏好。默认观察区间为 22–26℃，点击其他区间只改变显示。超过约 5 秒未更新时隐藏实测值。离线比例来自 [AutoTherm 分析](experiments/results/autotherm/README.md)，不能据此推断个人接受度。

当前支持依据已确认的设备状态调整让步范围。各项独立提交，不保证多个设备原子执行。MQTT 开发配置未提供身份认证，适合本机模拟验证。

在项目根目录运行 `backend/.venv/bin/python experiments/e2e_negotiation.py` 可用隔离代理、临时数据库与本地规则测试智能助手、三方协商及执行回执。

## 双层仲裁与联合决策

默认使用 `COCKPIT_ARBITRATION=distributed`。设为 `joint` 可使用旧版进程内范围协商。可在 backend 目录使用 `COCKPIT_ARBITRATION=fixed python -m cockpit.run_all --scenario demo` 对比原有逐条仲裁。单独启动进程时，环境智能体和仲裁器应使用相同模式。离线 `Arbiter.decide` 仍走固定优先级。

### 联合决策

- P4 安全请求到达后直接进入最终仲裁，不等待协商，仍需设备回执。安全带操作限安全通道。对来源字段的校验不能代替 MQTT 身份认证。
- 其他请求由仲裁器进程内的协调模块按 100 ms 窗口收集，用同一个 `plan_id` 标识，按设备设置项分别处理。不同温区的动作各自保留来源和优先级。
- 数值请求可携带 `acceptable: [下限, 上限]`，无交集时再尝试预先声明的 `concession` 让步范围。两轮均为本地计算。未声明范围的请求按精确值处理，开关和枚举值不做数值折中。环境智能体同时提交疲劳、空气质量、常规舒适目标。表情触发的自动调灯用 P1，手动调节和确认推荐用 P2。
- 每项只在共同允许的范围内选择加权平方偏差最小的值。同类目标共享该类权重，温区可使用已学习的对应温度。整数档位等距时优先减少改变。没有交集、收集阶段延迟超过 300 ms 或批次达到 64 条时，按固定优先级及同级最新请求选取。时间参数为仿真配置，受事件循环调度影响。
- 选择优先级最高的参与请求负责下发。精确 P2 目标已经满足 P3 约束且等于选定值时，保留 P2。各项单独复核占用和过期时间。安全抢占可使尚未确认的联合操作失效。
- 只有主请求收到成功确认或已符合目标时，其他参与请求才记为 `merged`，不重复执行、占用或学习。主请求失败、被拒或超时会同步给合并请求。日志页显示实际值，`cabin/coordination/plan` 和 SQLite 的 `event_log` 记录方案、权重、阶段与请求 ID。方案只表示选择结果，执行结果看 `cabin/decision`。

| 情境（由上至下匹配） | 驾驶员 | 乘客 | 环境 | 历史偏好 |
|---|---:|---:|---:|---:|
| 疲劳或闭眼 | 55% | 15% | 20% | 10% |
| CO₂ 超过 1000 ppm | 20% | 15% | 55% | 10% |
| 乘客表达休息意愿 | 20% | 45% | 20% | 15% |
| 常规 | 20% | 35% | 25% | 20% |

驾驶员状态和空气情境有效期 6 秒，休息意愿最长 60 秒。权重只作用于可协商目标，不能突破允许范围。当前按设置项计算，允许依据已确认风量调整亮度约束，未实现任意跨设备替代和整批原子提交。

### 最终仲裁

优先级从高到低：安全（safety）> 驾驶员状态（driver_state）> 乘客指令（passenger_explicit）> 舒适调节（comfort_auto）。

1. 请求不合法（未知设备、动作或优先级，或取值类型不对）或超过 5 秒才到达，直接拒绝。
2. 一个请求执行后，会在一段时间内"占用"这个设置项（安全 30 秒、驾驶员状态 60 秒、乘客指令 120 秒、舒适调节不占用）。占用期间，更低优先级的请求会被拒绝，同级或更高优先级的请求可以覆盖，同级时以新请求为准。疲劳解除后，环境智能体可以主动恢复其 P3 占用的设置项。
3. 请求可以带可选字段 `hold_s`，把占用时长缩短到 min(hold_s, 该优先级默认值)，不能延长；实际占用秒数写进决策记录（`decision_log.hold_s`）。乘客说"有点冷 / 有点热"这类体感指令时每次只调 1℃，并带 `hold_s=30`；"调到 26 度""调高两度"这类明确数值的指令仍占用 120 秒。云端 / 兜底规则的推荐被确认后，其中的温度调整也按体感类处理（30 秒）。
4. 数值超出设备范围时截断到合法范围（如空调 16–30℃）。
5. 每次裁决都会记录来源、优先级、原因、实际占用时长，以及被谁拦截或覆盖了谁，写入 SQLite 的 `decision_log` 表。

占用是按设置项计算的：乘客调了空调温度，不影响环境智能体切换内外循环。

## 演示场景

| 场景 | 现象 |
|---|---|
| 疲劳驾驶 | 驾驶员状态变为疲劳 → 环境智能体以"驾驶员状态"优先级降温 2℃、加大风量、调亮灯光 → HMI 弹出疲劳提醒 |
| 冲突仲裁 | 车内晒热，环境智能体降温；副驾说"有点冷"→ 乘客指令升温 1℃ 并占用 30 秒（体感指令）→ 这 30 秒内环境智能体的降温请求被拒绝，日志里能看到被谁拦截；30 秒后环境智能体重新接手 |
| 空气质量 | 四人乘车、内循环，CO₂ 超过 1000 ppm → 切外循环并加大风量，CO₂ 回落后恢复内循环 |
| 雷达异常 | 距离非正、字段缺失、数值无效、时间戳过期或连续 1 秒未收到新帧时提示雷达异常。异常期间不发释放预紧指令，恢复有效数据后重新判断 |
| 碰撞预警 | 前车急刹，TTC ≤ 4 s 时预警，≤ 3.0 s 时红色告警并预紧安全带，风险解除后释放 |
| 分心 + 碰撞 | 驾驶员分心时阈值放大 1.2 倍（4.8 s / 3.6 s），预警明显提前 |

HMI 右上角的输入框可以随时输入乘客的话（如"空调调高两度""风太大了""打开座椅加热"），由乘客需求智能体在本地解析执行。"有点闷，想安静一会儿"这类模糊请求会标记为需要云端理解，第四步接入大模型后处理。

**主动服务（第五步）**

| 情况 | 处理 |
|---|---|
| 乘客表情（与语音情绪融合后）持续 6 秒为生气 / 烦躁 / 不耐烦 | 灯光是低风险操作，直接请求调暗到 30%；**仲裁器返回 executed 后**才在 HMI 右下角提示，可在 2 分钟内撤销（撤销恢复到执行前的值）；被拒绝（例如被驾驶员状态占用）、无变化或 3 秒内没有裁决时不提示；轻音乐和音量涉及偏好，发推荐卡片 |
| 语音情绪与表情融合规则（`fuse_emotion`） | 语音结果 10 秒内有效、置信度 ≥ 0.5 才参与。没检测到人脸 → 用语音（calm 视为 neutral）；表情为负面而语音以 ≥ 0.7 判为平静 / 中性 / 开心 → 视为 neutral（FER2013 的 disgust 召回率仅约 10%，用第二个模态交叉验证）；表情为 neutral 而语音以 ≥ 0.7 判为负面 → 采用语音；其余以表情为准。融合状态在 `cabin/emotion_service/status` 的 `fusion` 字段 |
| 乘客表情持续低落 | 推荐轻音乐 |
| 模糊请求经云端理解后 | 推荐卡片，确认后以乘客指令（passenger_explicit）执行 |
| 乘客确认 / 拒绝推荐 | 写入 `user_feedback`；推荐调温和直接调温均在执行器确认更改后按指数滑动平均更新一次（新值权重 0.3）；环境智能体每 30 秒读取偏好温度替代固定 24℃ |

同一种情绪触发后冷却 5 分钟，被拒绝后冷却 10 分钟。低风险设置项在 `protocol.LOW_RISK_SETTINGS` 里配置。

**现场演示**：在「座舱环境 → 乘客表情 → 主动服务」选择「演示模式」。8 秒内最近 3 次识别中，2 次属于生气 / 烦躁 / 不耐烦 / 低落即可触发，允许不同负面表情切换，以及中间一次中性或未检测到人脸；当前这次仍须为负面情绪。每次识别结束后间隔 2 秒采样，通常两次负面识别即可看到推荐。演示模式统一冷却 10 秒，拒绝后 20 秒，界面显示识别计数与剩余冷却。

演示模式下点击「重置演示」，会清空识别计数、冷却以及本轮情绪推荐 / 提示卡片，并通过仲裁器关闭音乐、将灯光恢复到 70%。设备完成复位后重新采集表情，即可再次演示调暗灯光和音乐推荐，无需手动关闭音乐或处理旧卡片；复位失败会在界面显示原因，点击按钮可重试。其他来源的推荐不受影响。常规模式的「重置触发」只清空计数与冷却。切回「常规模式」恢复原规则；后端重启后默认使用常规模式。

## SQLite 数据

默认写到 `backend/data/cockpit.db`，可用环境变量 `COCKPIT_DB` 改路径。

| 表 | 内容 |
|---|---|
| `sensor_log` | 全部传感器数据 |
| `event_log` | 驾驶员状态、乘客意图和表情、安全预警、语音输入、场景切换、推荐和提示 |
| `decision_log` | 每次仲裁决策（含请求时间和裁决时间，可以统计时延） |
| `user_feedback` | 每次推荐的确认 / 拒绝（含推荐内容） |
| `preference` | 学到的偏好：`target_temp`、`playlist`、各类推荐的接受 / 拒绝次数 |

## 第六步：实验

依赖：`pip install -r experiments/requirements.txt`（PyTorch、timm、onnx）。以下命令都在项目根目录、激活 `backend/.venv` 后执行。

**数据集规划（2026-11-02 确定，七个数据集）**

数据统一放在 `experiments/data/`，不进 git。下表是待执行的数据整理和评估方案，不表示已经下载、标注或训练完成。Kaggle 数据集使用自己的账号下载。

| 数据集及入口 | 本项目用途 | 训练 / 验证 / 测试安排 | 规划目录 |
|---|---|---|---|
| [Revitsone-5class](https://www.kaggle.com/datasets/robinreni/revitsone-5class) | MobileViT 五类驾驶员行为分类 | 约 70% 训练、15% 验证、15% 测试；优先按驾驶员或源视频分组 | `experiments/data/revitsone/{train,val,test}/<类别>/` |
| [RAVDESS](https://zenodo.org/records/1188976) | Wav2Vec2 八类语音情绪；只需 Audio_Speech 包 | 演员 01–16 训练（960 条）、17–20 验证（240 条）、21–24 测试（240 条）；已写入语音训练脚本 | `experiments/data/ravdess/Actor_01/` 至 `Actor_24/` |
| [Driver Drowsiness Dataset（DDD）](https://www.kaggle.com/datasets/ismailnasri20/driver-drowsiness-dataset-ddd) | 疲劳静态图片的辅助检查和演示 | 目前不训练疲劳分类模型；来源无法追溯的图片不参与正式阈值选择或测试 | `experiments/data/ddd/raw/` |
| [FER2013 图片文件夹版](https://www.kaggle.com/datasets/msambare/fer2013) | MobileViT 七类人脸表情分类 | 保留下载包的 test；从 train 按类别分层划出 20% 作为 val，其余训练 | `experiments/data/fer2013/{train,val,test}/<类别>/` |
| [MAC-SLU 下载](#mac-slu-下载) | 中文座舱指令理解和语音链路测试 | 保留原有 train/dev/test；train 用于开发或微调，dev 调规则 / 提示词，test 最终评估 | `experiments/data/mac_slu/label/`、`experiments/data/mac_slu/audio_test/` |
| [UTA-RLDD](https://sites.google.com/view/utarldd/home) | EAR / PERCLOS / 连续闭眼等疲劳规则的主评估视频 | 不训练神经网络；按官方五折受试者分组，先固定 4 折校准、1 折测试 | `experiments/data/uta_rldd/raw/`，另保存受试者划分清单 |
| [YawDD（可用 DOI 入口）](https://doi.org/10.21227/e1qm-hb90) | 哈欠检测专项：MAR 与持续张口时间的校准、误报和漏报评估 | 当前规则方案不训练模型；人工标注后按受试者约 70% 校准、30% 测试，保持说话 / 普通张嘴等负例 | `experiments/data/yawdd/raw/`，另规划 `annotations.csv` 和 `splits.json` |

### MAC-SLU 下载

- 测试中文指令理解时，将约 442 KB 的测试文本和意图标注放入 `experiments/data/mac_slu/label/`。[下载 test_set.jsonl](https://huggingface.co/datasets/Gatsby1984/MAC_SLU/resolve/main/label/test_set.jsonl?download=true)
- 测试语音转写到指令理解的完整链路时，再下载约 105 MB 的测试音频，解压到 `experiments/data/mac_slu/audio_test/`。[下载 audio_test.tar.gz](https://huggingface.co/datasets/Gatsby1984/MAC_SLU/resolve/main/audio_test.tar.gz?download=true)
- 开发规则、调提示词或微调时，可另取训练与验证标注，放入 `experiments/data/mac_slu/label/`。[下载 train_set.jsonl](https://huggingface.co/datasets/Gatsby1984/MAC_SLU/resolve/main/label/train_set.jsonl?download=true)、[下载 dev_set.jsonl](https://huggingface.co/datasets/Gatsby1984/MAC_SLU/resolve/main/label/dev_set.jsonl?download=true)

**YawDD 获取与使用**

优先使用已确认可打开的 [DOI 入口](https://doi.org/10.21227/e1qm-hb90)，跳过学校介绍页。实际文件托管在 IEEE DataPort；免费 IEEE 账号登录后下载 `YawDD.rar.gz`（页面列示约 4.94 GB），同时保留 `Participants Information`。报告中使用人脸截图前，检查该表对应受试者的公开展示许可。

原始 YawDD 没有逐帧哈欠标注，不能直接把视频文件名当作每帧真值。正式评估前，人工标注哈欠起止时间，并标出正常、说话 / 唱歌区间；无法确定的区间标为 unknown，不按负例计入评估。建议标注清单字段为 `video,subject_id,start_s,end_s,label`，其中 label 为 `yawn/normal/talking/unknown`。这些标注和划分文件目前是规划项，尚未生成。

先按受试者固定校准和测试划分，再调 MAR 和持续张口阈值；同一人的不同视频、同一段视频的全部帧必须留在同一集合。YawDD 单独报告哈欠事件 precision / recall / F1、漏检数及每分钟误报数，明确预测与真值的事件匹配规则；它的哈欠标签不直接等同于完整疲劳状态标签。

**统一的数据划分约束**

- DDD 的说明称其由 RLDD 视频抽帧并裁剪得到，应与 UTA-RLDD 按同源风险管理。能追溯到源受试者 / 视频的图片必须跟随对应视频进入同一集合；无法追溯时只作辅助演示，避免用 DDD 调参后把 UTA-RLDD 当成完全独立的测试。
- Revitsone 若没有可用的身份或视频来源信息，用 `prepare_revitsone.py` 按画面近似组重划分，再按类别分层分配；这能减少相邻帧跨集合，但无法保证驾驶员身份互斥。增强、抽帧和裁剪都在划分之后进行，衍生样本继承原集合。
- 验证集 / 校准集用于选择模型或阈值；测试集只在方案确定后评估，不用测试标签改规则。在线的三秒个体标定应保持统一流程，并与使用标注调整全局阈值分开记录。
- FER2013 整理后的目录名与服务标签保持一致：`anger/disgust/fear/happiness/neutral/sadness/surprise`，将原来的 angry/happy/sad 改名。没有 contempt 样本时不额外制造该类别。
- MAC-SLU 先筛选当前支持的空调、风量、灯光和音乐指令；不支持的功能单独评估拒绝行为。自录中文指令可作为额外真实场景测试，RAVDESS 的英语情绪成绩不代替中文效果。
- 语音脚本和图像分类脚本均支持独立测试评估。YawDD 标注与事件评估、MAC-SLU 适配仍为后续实现项；本轮实验不使用 UTA-RLDD。

**训练 → 导出 → 量化 → 对比**

2026-11-04 已完成 FER2013、Revitsone、RAVDESS 的训练与保留集评估，结果及局限见 [实验记录](experiments/results/2026-11-04-experiments.md)。下列图像命令使用本轮实际运行的 128 像素配置。

```bash
python experiments/prepare_fer2013.py                 # 生成去重软链接副本；保留原数据
python experiments/train_classifier.py --data experiments/data/fer2013_clean --model mobilevit_xxs --img-size 128 --grayscale --epochs 15 --batch-size 64 --lr 0.0001 --out experiments/runs/fer_xxs_128
python experiments/evaluate_classifier.py --ckpt experiments/runs/fer_xxs_128/best.pt --data experiments/data/fer2013_clean
python experiments/export_onnx.py --ckpt experiments/runs/fer_xxs_128/best.pt --out backend/models/emotion_mvit_xxs_128.onnx
python experiments/quantize.py --model backend/models/emotion_mvit_xxs_128.onnx      # 线性层动态 int8
python experiments/bench_latency.py image --fp32 backend/models/emotion_mvit_xxs_128.onnx \
    --int8 backend/models/emotion_mvit_xxs_128.int8.onnx --data experiments/data/fer2013_clean/test
python experiments/prepare_revitsone.py                # 生成按视觉近似组划分的软链接副本
python experiments/train_classifier.py --data experiments/data/revitsone_grouped --model mobilevit_xxs --img-size 128 --epochs 15 --batch-size 64 --lr 0.0001 --out experiments/runs/revitsone_grouped_xxs_128
python experiments/evaluate_classifier.py --ckpt experiments/runs/revitsone_grouped_xxs_128/best.pt --data experiments/data/revitsone_grouped
python experiments/bench_latency.py asr --audio experiments/data/asr_zh --model tiny  # whisper fp32 vs int8
```

`--model` 可换 `mobilevit_xs`、`mobilevit_s`；离线时加 `--no-pretrained`（不下载 ImageNet 预训练权重）。语音对比的目录里放若干 wav 和 `transcripts.txt`（每行"文件名<Tab>参考文本"），输出平均时延、实时率和字错率。结果都追加写入 `experiments/results/bench.jsonl`。

**量化结论**：线性层动态 int8 使两个 MobileViT 模型的文件从 4.01 MB 降到 2.61 MB（约 35%），抽样准确率基本不变，但在本机 CPU 上平均时延略增（FER2013 1.73 → 1.99 ms，Revitsone 1.77 → 2.07 ms）。因此部署默认用 FP32 ONNX，int8 需在目标硬件上另测。`bench.jsonl` 里早期带并发噪声的记录和 `emo.onnx` 的 36 张烟雾测试不用于结论，以实验记录中统一预处理后的独立运行为准。

**语音转写评测集**：`python experiments/prepare_asr_zh.py --pairs <tsv> --out experiments/data/asr_zh`（自录音频或从 MAC-SLU 测试集整理出的“wav<Tab>文本”对），或在 macOS 上加 `--synthesize` 用 Tingting 合成 20 条座舱指令做快速冒烟（合成语音不代表真实乘客，报告中必须注明）。再运行上面的 `bench_latency.py asr`，结果追加到 `bench.jsonl`。

**主动模式 vs 被动模式**

```bash
python experiments/proactive_vs_passive.py --patience 30 --duration 300
```

离线快速仿真，不需要 broker：被动模式关闭环境智能体，由仿真乘客在不适（偏离 24℃ 超过 1.5℃ 或 CO₂ > 1000 ppm）持续 N 秒后下指令；主动模式下乘客也会在不适持续时开口。决策和事件写入 `experiments/results/proactive_vs_passive.db`，统计不适总时长、首次响应时间、恢复舒适用时、乘客操作次数和环境智能体改设定温度的次数。本机一次运行的结果（patience 30 s，每个场景 300 s，双温区，已加温度滞回和体感指令短占用；仿真乘客坐副驾，按副驾温区判断冷热）：

| 场景 | 模式 | 不适总时长 s | 首次响应 s | 恢复舒适 s | 乘客操作 | 智能体操作 | 改设定温度 |
|---|---|---|---|---|---|---|---|
| 暴晒（2 人） | 主动 | 36 | 0.0 | 6.0 | 1 | 26 | 6 |
| | 被动 | 147 | 30.0 | 73.5 | 3 | 0 | 0 |
| 冬天早晨（2 人） | 主动 | 55 | 0.0 | 9.2 | 1 | 30 | 7 |
| | 被动 | 340 | 30.0 | 170.0 | 6 | 0 | 0 |
| 空气质量（4 人） | 主动 | 4 | 1.0 | 4.0 | 0 | 4 | 0 |
| | 被动 | 75 | 30.0 | 75.0 | 1 | 0 | 0 |
| 暴晒 + 4 人 | 主动 | 40 | 0.8 | 8.0 | 0 | 16 | 6 |
| | 被动 | 166 | 30.0 | 83.0 | 3 | 0 | 0 |

改成双温区后数字的变化及原因：
- "改设定温度"现在把两个温区的改动都算上，所以主动模式的次数变多（暴晒 4 → 6，冬天 4 → 7，暴晒 + 4 人 3 → 6），单个温区的改动次数和之前相当。
- 冬天早晨场景原来只有主驾一人，现在仿真乘客坐在副驾，场景改成 2 人，和之前的数字不能直接比。按类型拆开：被动模式冷 286 秒、闷 54 秒（两种不适同时计时，所以合计 340 秒超过了 300 秒的场景时长），乘客要开口 6 次；主动模式冷 50 秒，另有 5 次 CO₂ 刚过 1000 ppm 的 1 秒短暂不适。
- 暴晒（2 人）被动模式的 147 秒里，热 98 秒、闷 49 秒：被动模式没有环境智能体切外循环，2 人时 CO₂ 也会超标。

首次响应 0.0 s 表示不适开始的那一秒环境智能体已经在调节。

**温度滞回（已修复）**：之前环境智能体每 2 秒按当前偏差重新计算设定温度，偏差一变就改设定，回到 ±1.0℃ 以内立刻恢复目标温度。现在进入"调节"状态需要偏离 ±1.0℃，调节期间保持设定（只在偏离加大时加码），回到 ±0.3℃ 以内才恢复目标温度。主动模式下修复前后对比：

| 场景 | 改设定温度次数（前 → 后） | 智能体操作（前 → 后） | 不适总时长 s（前 → 后） | 乘客操作（前 → 后） |
|---|---|---|---|---|
| 暴晒（2 人） | 7 → 4 | 23 → 20 | 76 → 92 | 2 → 2 |
| 冬天早晨 | 4 → 4 | 20 → 20 | 66 → 65 | 1 → 1 |
| 空气质量（4 人） | 0 → 0 | 4 → 4 | 4 → 4 | 0 → 0 |
| 暴晒 + 4 人 | 12 → 3 | 29 → 13 | 75 → 40 | 2 → 0 |

逐条查看决策日志后发现，暴晒（2 人）场景主动模式里反复出现的不适并不是温度来回振荡：第 30 秒车内 25.6℃（刚超过乘客的 25.5℃ 阈值），仿真乘客说"有点热"，乘客指令把空调一次降 2℃ 到 19℃ 并占用 120 秒，车内被吹到 22℃ 以下变成"冷"，环境智能体的回调请求在占用期内都被仲裁器拒绝，冷了 56 秒后乘客自己又说"有点冷"。加滞回后这个场景的时间点略有变化，不适总时长从 76 秒变成 92 秒。这个问题由下面的"占用时长调整"解决。

**占用时长调整（已修复）**：体感类指令（"有点冷 / 有点热"）从一次调 2℃、占用 120 秒改为一次调 1℃、占用 30 秒（`hold_s=30`），明确数值的指令不变。对比（都已加温度滞回）：

| 场景 | 模式 | 不适总时长 s（前 → 后） | 恢复舒适 s（前 → 后） | 乘客操作（前 → 后） |
|---|---|---|---|---|
| 暴晒（2 人） | 主动 | **92 → 36** | 13.1 → 6.0 | 2 → 1 |
| | 被动 | 119 → 144 | 59.5 → 72.0 | 2 → 3 |
| 冬天早晨 | 主动 | 65 → 65 | 13.0 → 16.2 | 1 → 1 |
| | 被动 | 189 → 275 | 94.5 → 137.5 | 3 → 5 |
| 空气质量（4 人） | 主动 / 被动 | 不变 | 不变 | 不变 |
| 暴晒 + 4 人 | 主动 | 40 → 40 | 8.0 → 8.0 | 0 → 0 |
| | 被动 | 138 → 163 | 69.0 → 81.5 | 2 → 3 |

两人 + 强日晒场景：乘客说"有点热"后只降 1℃、占用 30 秒，不再过冲到冷，环境智能体 30 秒后就能接手，不适总时长从 92 秒降到 36 秒，乘客只需开口一次。代价是被动模式（没有环境智能体兜底）下，每句话只调 1℃，乘客要多说几次才能达到舒适，不适时间也更长。这反过来说明体感指令的小步长需要主动调节配合；如果要兼顾纯被动的场景，可以让体感指令的步长随车内温度偏离程度变化（偏离大时一次调 2℃）。## 本机验证与复现

在项目根目录启动，使用已有后端虚拟环境及 hmi 的 Node.js 依赖。联调脚本自动启动独立的本机代理、仿真器、乘客与环境智能体和仲裁器，使用临时数据库，不需要预先启动系统。

```sh
(cd backend && .venv/bin/python -m pytest -q)
(cd hmi && npm test)
backend/.venv/bin/python experiments/e2e_notice_local.py
backend/.venv/bin/python experiments/scenario_check.py
backend/.venv/bin/python experiments/bench_mqtt_latency.py
backend/.venv/bin/python experiments/arbiter_ablation.py
```

- 灯光请求按请求编号跟踪，3 秒超时。拒绝、无变化、超时、复位后的迟到结果不显示成功提示。撤销使用仲裁器记录的执行前亮度，撤销本身也要重新接受仲裁。联调结果见 [通知与撤销检查](experiments/results/notice_check.txt)。
- [仲裁策略实验](experiments/results/arbiter_ablation.json)对比到达顺序、同一时刻优先级、优先级加占用机制。实验只在临时库运行。四个场景都使用主动模式，统计乘客指令生效后 30 秒内同一设置项的冲突和实际改写。固定序列另测第 30 秒到期行为。重跑会更新汇总文件，微秒级计时随负载波动。
- 浏览器 DMS 可在 backend 目录用 `DRIVER_BEHAVIOR_ONNX=models/driver_behavior_mvit_xxs_128.onnx .venv/bin/python -m cockpit.edge.server` 启用全帧行为模型。同名 JSON 提供预处理参数和类别。`DRIVER_BEHAVIOR_MIN_CONF` 默认 0.6，`DRIVER_BEHAVIOR_MAP` 可传如 `{"turning":"unknown"}` 的 JSON。仅在几何状态为 normal 且 3 秒窗口已有至少 2 秒样本、分心占比达到 70% 时升级，低于 40% 解除。推理失败时本帧保留几何判定。仅作原型验证，未评估真实车内画面。
- 语音评测可用 `ASR_PROMPT` 指定词汇提示。准备独立的录音与 transcripts.txt 后运行 `backend/.venv/bin/python experiments/bench_latency.py asr --audio experiments/data/asr_zh --model tiny --repeat 3`。重复推理只增加时延观测次数。[历史记录](experiments/results/2026-11-22-asr-experiments.md)含 24 条录音的分组统计，Windows CPU 时延单独列示。原始录音未入库。

本地补充的 [五场景检查](experiments/scenario_check.py) 在独立代理和临时数据库中运行，输出 JSON，见[场景记录](experiments/results/scenarios-1215.json)。[时延统计](experiments/bench_mqtt_latency.py) 默认只读查询报告附录指定时间段，支持 --db、--start、--end（毫秒），见[时延分布](experiments/results/mqtt-latency-1215.json)。若使用已有演示系统并需要暂停截图，使用上游脚本 `python experiments/e2e_notice_check.py --pause`。
