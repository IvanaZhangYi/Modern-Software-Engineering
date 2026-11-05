# 2026-11-04 数据实验结果

本轮不使用 UTA-RLDD。原始数据保留在 `experiments/data/`；清理后的 FER2013 和视觉分组后的 Revitsone 是软链接副本，处理规则分别记录在各自的 `preparation.json`。

| 任务 | 划分与模型 | 保留测试集 | 准确率 | macro-F1 |
|---|---|---:|---:|---:|
| FER2013 表情 | 去除完全重复及标签冲突图片；MobileViT XXS，128 像素，15 轮 | 7,065 张 | 63.21% | 54.71% |
| Revitsone 驾驶行为 | 按视觉近似组重划分；MobileViT XXS，128 像素，15 轮 | 1,611 张 | 93.54% | 93.62% |
| RAVDESS 语音情绪 | 演员 01–16 / 17–20 / 21–24 分别训练 / 验证 / 测试；Wav2Vec2，10 轮 | 240 条 | 74.58% | 73.61% |

模型与逐类指标：

- FER2013：`experiments/runs/fer_xxs_128/`；`backend/models/emotion_mvit_xxs_128.onnx`。`disgust` 召回率仅 10.2%，`fear` 为 34.0%，不宜仅用整体准确率判断效果。
- Revitsone：`experiments/runs/revitsone_grouped_xxs_128/`；`backend/models/driver_behavior_mvit_xxs_128.onnx`。原随机划分的诊断模型存于 `experiments/runs/revitsone_xxs_128_leaky_diagnostic/`，不作为正式结果。
- RAVDESS：`experiments/runs/ravdess_wav2vec2/best/` 可直接设置为 `SPEECH_EMOTION_MODEL`。该数据为英语表演式语音，成绩不代表中文车内噪声场景。

Revitsone 源数据缺少驾驶员和源视频 ID。视觉分组将 10,751 张图片组成 3,976 组，同组只进入一个集合；这减少了相似帧跨集合，仍不能证明测试驾驶员与训练驾驶员互斥。随机划分的验证准确率为 98.26%，视觉分组后的最佳验证准确率为 94.24%。

FER2013 原划分有 875 组完全相同图片跨集合，另有 57 组完全相同图片带冲突标签。清理时冲突组全部排除，其余重复组只保留一张，优先保留测试集，再是验证集。原始目录未修改。

## ONNX 与量化

两款模型均导出为 ONNX，随机输入与 PyTorch 输出的最大绝对差分别为 `2.15e-06` 和 `4.05e-06`。动态 int8 仅量化线性层；卷积层动态量化曾导致 FER2013 500 张抽样准确率降至约 20%，因此已从量化脚本中排除。基准测试在本机 CPU、4 线程、保留测试集随机 1,000 张上按 batch=1 运行；原始记录追加在 `experiments/results/bench.jsonl`，以下为预处理统一后的独立运行：

| 模型 | FP32 / int8 大小 | FP32 / int8 抽样准确率 | FP32 / int8 平均时延 |
|---|---:|---:|---:|
| FER2013 | 4.01 / 2.61 MB | 63.0% / 62.6% | 1.73 / 1.99 ms |
| Revitsone | 4.01 / 2.61 MB | 92.9% / 93.0% | 1.77 / 2.07 ms |

量化减少约 35% 文件大小，但本机 CPU 上平均时延略增加；部署时优先使用 FP32 ONNX，除非目标硬件另测证明 int8 更合适。图片预处理现由训练验证、基准与在线推理一致地采用 PIL 双线性缩放。

## 尚未完成的数据工作

- DDD 仅作为静态疲劳图片的辅助检查；尚未建立可追溯到源视频的独立评估。
- YawDD 原视频没有逐事件哈欠标注，尚不能报告事件 precision / recall。
- MAC-SLU 的文本与测试音频已就位，指令适配和测试脚本尚未实现。
