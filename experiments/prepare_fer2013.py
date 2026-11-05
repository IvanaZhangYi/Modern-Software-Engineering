"""Create a deduplicated FER2013 view without changing the downloaded images.

Exact duplicates with conflicting labels are excluded. For the remaining hashes,
test takes precedence over validation, then training. One image per hash is kept.
The output uses relative symlinks and normalized emotion class names.
"""

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict
from pathlib import Path


LABELS = {"angry": "anger", "happy": "happiness", "sad": "sadness"}
SPLITS = ("test", "val", "train")
EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp"}


def prepare(source: Path, output: Path) -> dict:
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"输出目录非空：{output}")
    groups = defaultdict(list)
    original = Counter()
    for split in SPLITS:
        folder = source / split
        if not folder.is_dir():
            raise ValueError(f"缺少数据目录：{folder}")
        for path in sorted(folder.rglob("*")):
            if path.suffix.lower() not in EXTENSIONS or not path.is_file():
                continue
            label = LABELS.get(path.parent.name, path.parent.name)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            groups[digest].append((split, label, path))
            original[split] += 1

    kept, conflicting, repeated = Counter(), 0, 0
    for rows in groups.values():
        if len({label for _, label, _ in rows}) != 1:
            conflicting += 1
            continue
        split, label, path = min(rows, key=lambda row: (SPLITS.index(row[0]), str(row[2])))
        target = output / split / label / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            raise ValueError(f"目标文件名冲突：{target}")
        target.symlink_to(os.path.relpath(path.resolve(), target.parent.resolve()))
        kept[split] += 1
        repeated += len(rows) - 1
    report = {
        "source": str(source.resolve()), "output": str(output.resolve()),
        "policy": "conflicting labels excluded; exact duplicates kept once with test > val > train priority",
        "original": dict(original), "kept": dict(kept),
        "conflicting_hash_groups": conflicting, "duplicate_files_excluded": repeated,
    }
    (output / "preparation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("experiments/data/fer2013"))
    parser.add_argument("--out", type=Path, default=Path("experiments/data/fer2013_clean"))
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.out), ensure_ascii=False, indent=2))
