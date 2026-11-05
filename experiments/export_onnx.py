"""把 train_classifier.py 训练好的权重导出为 ONNX，并生成同名 .json（边缘推理服务 EMOTION_BACKEND=onnx 时读取）。

用法：python experiments/export_onnx.py --ckpt runs/fer_mvit_xxs/best.pt --out models/emotion_mvit_xxs.onnx
"""

import argparse
import json
from pathlib import Path

import numpy as np
import timm
import torch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--opset", type=int, default=17)
    args = ap.parse_args()

    ckpt = torch.load(args.ckpt, map_location="cpu")
    meta = ckpt["meta"]
    model = timm.create_model(meta["model"], pretrained=False, num_classes=len(meta["labels"]))
    model.load_state_dict(ckpt["state_dict"])
    model.eval()

    size = meta["img_size"]
    dummy = torch.randn(1, 3, size, size)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(model, dummy, str(args.out), input_names=["input"], output_names=["logits"],
                      dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}},
                      opset_version=args.opset, dynamo=False)
    args.out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 校验：ONNX Runtime 与 PyTorch 输出一致
    import onnxruntime as ort
    sess = ort.InferenceSession(str(args.out), providers=["CPUExecutionProvider"])
    with torch.no_grad():
        ref = model(dummy).numpy()
    got = sess.run(None, {"input": dummy.numpy()})[0]
    print(f"已导出 {args.out}（{args.out.stat().st_size / 1e6:.1f} MB），与 PyTorch 最大误差 {np.abs(ref - got).max():.2e}")


if __name__ == "__main__":
    main()
