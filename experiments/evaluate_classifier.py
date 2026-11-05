"""Evaluate a selected image classifier once on its held-out test split."""

import argparse
import json
from pathlib import Path

import timm
import torch
from torch.utils.data import DataLoader
from torchvision.datasets import ImageFolder

from train_classifier import build_transforms, device_auto


def metrics(matrix: list[list[int]], labels: list[str]) -> dict:
    total = sum(map(sum, matrix))
    per_class = {}
    for i, label in enumerate(labels):
        tp = matrix[i][i]
        support = sum(matrix[i])
        predicted = sum(row[i] for row in matrix)
        precision = tp / predicted if predicted else 0.0
        recall = tp / support if support else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"precision": precision, "recall": recall, "f1": f1, "support": support}
    return {
        "accuracy": sum(matrix[i][i] for i in range(len(labels))) / total if total else 0.0,
        "macro_f1": sum(row["f1"] for row in per_class.values()) / len(labels),
        "labels": labels, "confusion_matrix": matrix, "per_class": per_class,
        "n": total,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ckpt", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path, help="包含 test/<类别>/图片的数据目录")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    checkpoint = torch.load(args.ckpt, map_location="cpu", weights_only=True)
    meta = checkpoint["meta"]
    _, transform = build_transforms(meta["img_size"], meta.get("grayscale", False))
    dataset = ImageFolder(args.data / "test", transform)
    if dataset.classes != meta["labels"]:
        parser.error(f"测试类别 {dataset.classes} 与模型类别 {meta['labels']} 不一致")
    loader = DataLoader(dataset, batch_size=args.batch_size, num_workers=args.workers)
    device = device_auto()
    model = timm.create_model(meta["model"], pretrained=False, num_classes=len(dataset.classes)).to(device)
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    matrix = [[0] * len(dataset.classes) for _ in dataset.classes]
    with torch.inference_mode():
        for inputs, labels in loader:
            guesses = model(inputs.to(device)).argmax(1).cpu().tolist()
            for truth, guess in zip(labels.tolist(), guesses):
                matrix[truth][guess] += 1
    result = metrics(matrix, dataset.classes)
    output = args.out or args.ckpt.parent / "test_metrics.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(f"测试 {result['n']} 张，accuracy={result['accuracy']:.4f}，macro-F1={result['macro_f1']:.4f}；{output}")


if __name__ == "__main__":
    main()
