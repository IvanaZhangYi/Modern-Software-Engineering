"""训练轻量图像分类模型（timm MobileViT），用于分心 / 疲劳 / 表情识别。

数据集按 ImageFolder 组织（每个类别一个子目录），见 README「第六步」：
  data/<任务>/train/<类别>/*.jpg
  data/<任务>/val/<类别>/*.jpg     （没有 val 时自动从 train 中按 --val-split 划分）

用法：
  python experiments/train_classifier.py --data experiments/data/fer2013_clean --model mobilevit_xxs --grayscale --epochs 15 --out experiments/runs/fer_xxs
  python experiments/train_classifier.py --data experiments/data/revitsone --model mobilevit_xxs --epochs 15 --out experiments/runs/revitsone_xxs
输出：<out>/best.pt（最佳验证精度的权重）、<out>/meta.json（类别、输入尺寸、归一化参数）、<out>/history.json。
独立测试：python experiments/evaluate_classifier.py --ckpt <out>/best.pt --data <数据集目录>
"""

import argparse
import json
import random
import time
from pathlib import Path

import torch
import timm
from torch import nn
from torch.utils.data import DataLoader, Subset
from torchvision import datasets, transforms

MEAN, STD = [0.485, 0.456, 0.406], [0.229, 0.224, 0.225]


def build_transforms(img_size: int, grayscale: bool = False):
    gray = [transforms.Grayscale(num_output_channels=3)] if grayscale else []
    train = transforms.Compose(gray + [
        transforms.RandomResizedCrop(img_size, scale=(0.75, 1.0)),
        transforms.RandomHorizontalFlip(),
        transforms.ColorJitter(0.3, 0.3),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    val = transforms.Compose(gray + [
        transforms.Resize((img_size, img_size)),
        transforms.ToTensor(),
        transforms.Normalize(MEAN, STD),
    ])
    return train, val


def load_data(root: Path, img_size: int, val_split: float, seed: int, grayscale: bool = False):
    tf_train, tf_val = build_transforms(img_size, grayscale)
    if (root / "val").exists():
        train = datasets.ImageFolder(root / "train", tf_train)
        val = datasets.ImageFolder(root / "val", tf_val)
        assert train.classes == val.classes, "train 和 val 的类别目录不一致"
        return train, val, train.classes
    base = root / "train" if (root / "train").exists() else root
    full_train = datasets.ImageFolder(base, tf_train)
    full_val = datasets.ImageFolder(base, tf_val)
    idx = list(range(len(full_train)))
    random.Random(seed).shuffle(idx)
    n_val = max(1, int(len(idx) * val_split))
    return Subset(full_train, idx[n_val:]), Subset(full_val, idx[:n_val]), full_train.classes


def device_auto() -> torch.device:
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


@torch.no_grad()
def evaluate(model, loader, device) -> tuple[float, float]:
    model.eval()
    correct = total = 0
    loss_sum = 0.0
    crit = nn.CrossEntropyLoss(reduction="sum")
    for x, y in loader:
        x, y = x.to(device), y.to(device)
        out = model(x)
        loss_sum += crit(out, y).item()
        correct += (out.argmax(1) == y).sum().item()
        total += y.numel()
    return correct / max(1, total), loss_sum / max(1, total)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--model", default="mobilevit_xxs", help="timm 模型名，如 mobilevit_xxs / mobilevit_xs / mobilevit_s")
    ap.add_argument("--img-size", type=int, default=256)
    ap.add_argument("--epochs", type=int, default=15)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--val-split", type=float, default=0.15)
    ap.add_argument("--no-pretrained", action="store_true", help="不下载 ImageNet 预训练权重（离线或冒烟测试）")
    ap.add_argument("--grayscale", action="store_true", help="将输入转为三通道灰度图（FER2013 使用）")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=Path("runs/classifier"))
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    train_ds, val_ds, classes = load_data(args.data, args.img_size, args.val_split, args.seed, args.grayscale)
    print(f"类别 {classes}，训练 {len(train_ds)} 张，验证 {len(val_ds)} 张")
    dl_kw = dict(batch_size=args.batch_size, num_workers=args.workers, persistent_workers=args.workers > 0)
    train_dl = DataLoader(train_ds, shuffle=True, drop_last=len(train_ds) > args.batch_size, **dl_kw)
    val_dl = DataLoader(val_ds, shuffle=False, **dl_kw)

    device = device_auto()
    model = timm.create_model(args.model, pretrained=not args.no_pretrained, num_classes=len(classes)).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=0.05)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=args.lr, total_steps=args.epochs * len(train_dl))
    crit = nn.CrossEntropyLoss(label_smoothing=0.1)

    args.out.mkdir(parents=True, exist_ok=True)
    meta = {"model": args.model, "labels": [c.lower() for c in classes], "img_size": args.img_size,
            "mean": MEAN, "std": STD, "grayscale": args.grayscale}
    (args.out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    best, history = 0.0, []
    for epoch in range(1, args.epochs + 1):
        model.train()
        t0, seen, loss_sum = time.time(), 0, 0.0
        for x, y in train_dl:
            x, y = x.to(device), y.to(device)
            loss = crit(model(x), y)
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            loss_sum += loss.item() * y.numel()
            seen += y.numel()
        acc, val_loss = evaluate(model, val_dl, device)
        history.append({"epoch": epoch, "train_loss": loss_sum / max(1, seen), "val_loss": val_loss, "val_acc": acc,
                        "seconds": round(time.time() - t0, 1)})
        print(f"epoch {epoch:3d}  train_loss {history[-1]['train_loss']:.4f}  val_loss {val_loss:.4f}  "
              f"val_acc {acc:.4f}  ({history[-1]['seconds']}s, {device})")
        if acc >= best:
            best = acc
            torch.save({"state_dict": model.state_dict(), "meta": meta}, args.out / "best.pt")
    (args.out / "history.json").write_text(json.dumps(history, indent=2), encoding="utf-8")
    print(f"最佳验证精度 {best:.4f}，权重保存在 {args.out / 'best.pt'}")


if __name__ == "__main__":
    main()
