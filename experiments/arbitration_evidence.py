"""Reproducible counterexamples for chapters 09-12. No MQTT connection or persistent DB."""
import argparse
import csv
import json
from itertools import product
from pathlib import Path
from statistics import mean
from unittest.mock import patch

import arbitration_timing as timing
import lighting_targets
import negotiation_followup as followup
import negotiation_study as study
import proactive_vs_passive as pv
from cockpit import coordinator
from cockpit.agents import passenger


def retry_pairs():
    """Freeze protocol, input and delay draws, switch only full_range and fan-event placement."""
    for i, c in enumerate(study.inputs()):
        for upper, early in product((65, 70, 75, 80), (False, True)):
            for before in ([False, True] if c["scene"] == "fan_drop" else [False]):
                result = timing.replay(c, "fast", timing.SEED+i, upper=upper, early=early,
                                       drop_before=before)
                assert result["timeout"] == 0
                yield dict(**c, upper=upper, early=int(early), before_second=int(before), **result)


def ranges():
    """Historical four-scene subset vs the same four scenes using current protected retry."""
    for c in study.inputs():
        if c["scene"] not in study.SCENES[:4] or c["trial"] >= 25:
            continue
        for lower, upper in product(study.GRID, repeat=2):
            for retry in (False, True):
                group = study.requests(c, lower, upper)
                v, agreed, _ = study.distributed(c, group, False, retry=retry, protect=retry)
                tight = c["final_fan"] < 4 or c["level"] == "asleep"
                floor = max(lower, 70 if tight else 0)
                errors = [abs(v-r["value"]) for r in group]
                yield dict(**c, retry_protected=int(retry), lower=lower, upper=upper,
                           output=v, agreed=int(agreed), joint=int(floor <= v <= upper),
                           reference=int((70 if tight else 60) <= v <= 70),
                           choices=max(0, upper-floor+1), driver_mae=errors[0],
                           passenger_mae=errors[1], env_mae=errors[2], mae=mean(errors))


def guard():
    """Recreate 12,000 paired solver inputs and audit each protected result."""
    group = study.requests(dict(level="tired", lux=70, scene="stable"), 60, 70)
    bounds = {"wide": (40, 80), "narrow": (60, 70), "point": (70, 70)}
    for row in followup.weights():
        lo, hi = bounds[row["band"]]
        targets = [row[k] for k in ("driver", "passenger", "env")]
        for req, target, limits in zip(group, targets, ([lo, 100], [10, hi], [0, 80])):
            req.update(value=target, acceptable=limits, concession=limits)
        x, info = coordinator.compare_candidates(group, row["scene"], None, row["current"], lo, hi)
        assert info["fixed"] == row["fixed"] and info["dynamic"] == row["dynamic"]
        assert lo <= x <= hi
        role = info["role"]
        error = abs(x-targets[role]) if role is not None else row["fixed_error"]
        assert error <= row["fixed_error"]
        yield dict(**row, selected=x, protected=int(info["policy"] == "protected"),
                   selected_error=error, selected_gain=row["fixed_error"]-error,
                   selected_better=int(error < row["fixed_error"]),
                   selected_worse=int(error > row["fixed_error"]))


def thermal(step, hold, scenario, *, band=1., settle=.3):
    """Use the unmodified proactive controller and log actual passenger-zone trajectory."""
    temps, settings = [], [study.P.DEFAULT_DEVICE_STATE["hvac.set_temp_passenger"]]

    class TrackedCabin(pv.Cabin):
        def step(self, dt):
            temps.append(self.temp_p)
            settings.append(self.device["hvac.set_temp_passenger"])
            super().step(dt)

    def variation(values):
        return sum(abs(b-a) for a, b in zip(values, values[1:]))

    policy = pv.EnvironmentPolicy
    db = pv.open_db(":memory:")
    try:
        with patch.object(passenger, "FEEL_STEP", step), patch.object(passenger, "FEEL_HOLD_S", hold), \
                patch.object(pv, "Cabin", TrackedCabin), \
                patch.object(pv, "EnvironmentPolicy", lambda target: policy(target, band, settle)):
            pv.run(db, "trial", scenario, "proactive", 300, 30)
        metrics = pv.summarize(db, "trial")
        events = [json.loads(x[0]) for x in db.execute(
            "SELECT payload FROM event_log WHERE topic='trial/discomfort_end'")]
    finally:
        db.close()
    # Overshoot past the target, measured opposite to the initial temperature error.
    direction = 1 if temps[0] > pv.TARGET else -1 if temps[0] < pv.TARGET else 0
    overshoot = max(0, max(direction*(pv.TARGET-t) for t in temps))
    return dict(step=step, hold=hold, band=band, settle=settle, scene=scenario,
                discomfort_s=metrics["discomfort_s"], passenger_ops=metrics["passenger_ops"],
                environment_changes=metrics["setpoint_changes"],
                cold_s=sum(e["duration_s"] for e in events if e["kind"] == "cold"),
                overshoot_c=round(overshoot, 5), temp_tv=round(variation(temps), 5),
                setting_tv=round(variation(settings), 5),
                seat_min=round(min(temps), 5), seat_max=round(max(temps), 5))


THERMAL_GRID = tuple(product((1, 2), (20, 25, 30, 60, 120)))


def store(out, name, rows, keys, metrics):
    timing.save(out, name, followup.summary(rows, keys.split(), metrics.split()))


def main(out):
    out.mkdir(exist_ok=True, parents=True)
    rows = list(lighting_targets.sweep())
    assert len(rows) == 16800
    # Raw paired records already shipped with the project. Verify the new run against them.
    with (lighting_targets.OUT/"raw.csv").open(encoding="utf-8-sig") as stream:
        for current, old in zip(rows, csv.DictReader(stream), strict=True):
            for k in ("scene", "trial", "mode", "target", "output", "joint", "driver_breach"):
                assert str(current[k]) == old[k], (k, current, old)
    timing.save(out, "targets", lighting_targets.summary(rows, ("mode", "target")))
    rows = list(retry_pairs())
    timing.save(out, "retry_raw", rows)
    store(out, "retry", [r for r in rows if not r["before_second"]],
          "upper early", "joint submit started")
    store(out, "fan_drop", [r for r in rows if r["scene"] == "fan_drop"],
          "upper early before_second", "joint submit started value")
    rows = list(ranges())
    timing.save(out, "ranges_raw", rows)
    store(out, "ranges", rows, "retry_protected lower upper",
          "agreed joint reference choices driver_mae passenger_mae env_mae mae")
    rows = list(guard())
    timing.save(out, "guard_raw", rows)
    store(out, "guard", rows, "band scene",
          "improved worse protected selected_better selected_worse fixed_error dynamic_error selected_error")
    rows = [thermal(step, hold, scene) for step, hold in THERMAL_GRID for scene in pv.SCENARIOS]
    timing.save(out, "temperature_raw", rows)
    totals = []
    for step, hold in THERMAL_GRID:
        items = [r for r in rows if (r["step"], r["hold"]) == (step, hold)]
        totals.append(dict(step=step, hold=hold, max_overshoot_c=max(x["overshoot_c"] for x in items),
                           **{k: round(sum(x[k] for x in items), 5) for k in
                              ("discomfort_s", "passenger_ops", "environment_changes",
                               "cold_s", "temp_tv", "setting_tv")}))
    timing.save(out, "temperature", totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=timing.OUT)
    parser.add_argument("--skip-timing", action="store_true", help="Run only the non-timing comparisons")
    args = parser.parse_args()
    if not args.skip_timing:
        timing.main(args.out)
    main(args.out)
    print("Results:", args.out)
