"""ONNX Runtime 动态 int8 量化线性层（权重 int8），不需要校准数据。

用法：python experiments/quantize.py --model models/emotion_mvit_xxs.onnx
输出：models/emotion_mvit_xxs.int8.onnx 和同名 .json
"""

import argparse
import shutil
from pathlib import Path

from onnxruntime.quantization import QuantType, quant_pre_process, quantize_dynamic


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--per-channel", action="store_true")
    args = ap.parse_args()

    out = args.out or args.model.with_name(args.model.stem + ".int8.onnx")
    pre = args.model.with_name(args.model.stem + ".pre.onnx")
    try:
        quant_pre_process(str(args.model), str(pre), skip_symbolic_shape=True)  # 形状推断、常量折叠
        src = pre
    except Exception as e:  # 预处理失败时直接量化原模型
        print(f"预处理跳过：{e}")
        src = args.model
    # MobileViT 的动态 Conv 量化在当前 CPU Runtime 上造成严重精度退化；
    # 仅量化线性层，并用保留测试集检查精度和时延。
    quantize_dynamic(str(src), str(out), weight_type=QuantType.QInt8, per_channel=args.per_channel,
                     op_types_to_quantize=["MatMul", "Gemm"])
    if pre.exists():
        pre.unlink()
    meta = args.model.with_suffix(".json")
    if meta.exists():
        shutil.copy(meta, out.with_suffix(".json"))
    a, b = args.model.stat().st_size / 1e6, out.stat().st_size / 1e6
    print(f"fp32 {a:.1f} MB → int8 {b:.1f} MB（{b / a:.0%}），输出 {out}")


if __name__ == "__main__":
    main()
