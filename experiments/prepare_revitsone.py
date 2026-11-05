"""Create a visual-group split for Revitsone while retaining the downloaded data.

Groups combine exact/near perceptual hashes with a thumbnail similarity check.
This reduces adjacent-frame leakage but cannot establish driver identity when the
source dataset lacks driver or video IDs.
"""

import argparse
import json
import os
import random
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np


SPLITS = ("train", "val", "test")
RATIOS = (0.70, 0.15, 0.15)
EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def image_features(path: Path):
    image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError(f"无法读取图片：{path}")
    small = cv2.resize(image, (9, 8), interpolation=cv2.INTER_AREA)
    dhash = sum(int(small[y, x] > small[y, x + 1]) << (y * 8 + x)
                for y in range(8) for x in range(8))
    dct = cv2.dct(cv2.resize(image, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32))
    low = dct[:8, :8].copy()
    median = np.median(low.flat[1:])
    phash = sum(int(value > median) << i for i, value in enumerate(low.flat))
    thumb = cv2.resize(image, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    thumb -= thumb.mean()
    thumb /= max(float(np.linalg.norm(thumb)), 1e-6)
    return dhash, phash, thumb


def prepare(source: Path, output: Path, seed: int = 20261104):
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"输出目录非空：{output}")
    paths = sorted(p for split in SPLITS for p in (source / split).rglob("*")
                   if p.is_file() and p.suffix.lower() in EXTENSIONS)
    if not paths:
        raise ValueError(f"没有找到图片：{source}")
    features = [image_features(p) for p in paths]
    parent = list(range(len(paths)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[b] = a

    # Four 16-bit bands catch every pair with pHash Hamming distance <= 3.
    buckets = defaultdict(list)
    candidates = set()
    for i, (_, phash, _) in enumerate(features):
        for band in range(4):
            key = (band, (phash >> (16 * band)) & 0xffff)
            for j in buckets[key]:
                candidates.add((j, i))
            buckets[key].append(i)
    exact_dhash = defaultdict(list)
    for i, (dhash, _, _) in enumerate(features):
        for j in exact_dhash[dhash]:
            candidates.add((j, i))
        exact_dhash[dhash].append(i)
    for a, b in candidates:
        dh_a, ph_a, thumb_a = features[a]
        dh_b, ph_b, thumb_b = features[b]
        if (ph_a ^ ph_b).bit_count() > 3 and dh_a != dh_b:
            continue
        similarity = float(np.dot(thumb_a, thumb_b))
        threshold = .985 if paths[a].parent.name != paths[b].parent.name else .96
        if similarity >= threshold:
            join(a, b)

    groups = defaultdict(list)
    for i in range(len(paths)):
        groups[find(i)].append(i)
    clean = defaultdict(list)
    conflicts = 0
    for group in groups.values():
        labels = {paths[i].parent.name for i in group}
        if len(labels) != 1:
            conflicts += len(group)
            continue
        clean[next(iter(labels))].append(group)

    rng = random.Random(seed)
    counts = {split: Counter() for split in SPLITS}
    for label, class_groups in clean.items():
        rng.shuffle(class_groups)
        class_groups.sort(key=len, reverse=True)
        target = [sum(map(len, class_groups)) * ratio for ratio in RATIOS]
        assigned = [0, 0, 0]
        for group in class_groups:
            split_idx = max(range(3), key=lambda i: (target[i] - assigned[i], -i))
            split = SPLITS[split_idx]
            for index in group:
                path = paths[index]
                dest = output / split / label / path.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or dest.is_symlink():
                    raise ValueError(f"目标文件名冲突：{dest}")
                dest.symlink_to(os.path.relpath(path.resolve(), dest.parent.resolve()))
            assigned[split_idx] += len(group)
            counts[split][label] += len(group)
    report = {
        "source": str(source.resolve()), "output": str(output.resolve()), "seed": seed,
        "method": "pHash distance <=3 or identical dHash; thumbnail cosine >=0.96 (cross-label >=0.985); groups kept in one split",
        "limitations": "No driver/video IDs; subject independence cannot be verified.",
        "source_images": len(paths), "visual_groups": len(groups),
        "conflicting_label_images_excluded": conflicts,
        "largest_group": max(map(len, groups.values())),
        "split_counts": {split: dict(counts[split]) for split in SPLITS},
    }
    (output / "preparation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("experiments/data/revitsone"))
    parser.add_argument("--out", type=Path, default=Path("experiments/data/revitsone_grouped"))
    parser.add_argument("--seed", type=int, default=20261104)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.out, args.seed), ensure_ascii=False, indent=2))
