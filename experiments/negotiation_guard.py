"""Replay the paired synthetic weight experiment against the live selection rule."""
import csv
from collections import Counter
from pathlib import Path
from negotiation_study import coordinator, requests

bands = {"wide": (40, 80), "narrow": (60, 70), "point": (70, 70)}


def replay():
    counts = Counter()
    group = requests(dict(level="tired", lux=70, scene="stable"), 60, 70)
    path = Path(__file__).parent / "results/negotiation_followup/weights_raw.csv"
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            lo, hi = bands[row["band"]]
            targets = [int(row[k]) for k in ("driver", "passenger", "env")]
            for r, v, bounds in zip(group, targets, ([lo, 100], [10, hi], [0, 80])):
                r.update(value=v, acceptable=bounds, concession=bounds)
            x, info = coordinator.compare_candidates(group, row["scene"], None, int(row["current"]), lo, hi)
            assert lo <= x <= hi
            for k in ("fixed", "dynamic"):
                assert info[k] == int(row[k])
            counts["rows"] += 1
            role = info["role"]
            if role is None:
                continue
            err = abs(x - targets[role])
            assert err <= float(row["fixed_error"])
            counts["improved_vs_fixed"] += err < float(row["fixed_error"])
            if x != info["dynamic"]:
                counts["protected"] += 1
                counts[row["scene"]] += 1
                delta = sum(abs(x-t) - abs(info["dynamic"]-t) for i, t in enumerate(targets) if i != role)
                counts["other_error_increased"] += delta > 0
                counts["other_error_decreased"] += delta < 0
    print(dict(counts))


if __name__ == "__main__":
    replay()
