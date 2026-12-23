"""Small callback tests and checks against the published paired CSVs. Run from the repo root."""
import csv
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import arbitration_evidence as evidence
import arbitration_timing as timing

DATA = HERE / "results" / "arbitration_evidence"


def read(name):
    with (DATA / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_budget_reaches_every_recipient_and_resets():
    case = next(timing.inputs())
    for budget in (300, 500, 700, 1000):
        with timing.parameters(timing.Config(budget=budget)):
            row = timing.replay(case, "fast", 1)
            assert row["submit"] and row["ms"] <= budget
    assert timing.P.NEGOTIATION_BUDGET_MS == 500
    assert timing.coordination.MAX_ATTEMPTS == 3


def test_collection_boundary_and_phase_timeout():
    case = next(timing.inputs())
    assert timing.replay(case, "fast", 1, stall=299)["submit"]
    late = timing.replay(case, "fast", 1, stall=300)
    assert late["started"] == 0 and late["timeout"] and not late["submit"]
    with timing.parameters(timing.Config(phase=20)):
        late = timing.replay(case, "slow", 1)
        assert late["timeout"] and not late["submit"]


def test_concession_timing_and_no_solution():
    c = next(c for c in timing.inputs() if c["scene"] == "fan_drop")
    for early in (True, False):
        assert timing.replay(c, "fast", 1, early=early)["joint"] == int(early)
        assert timing.replay(c, "fast", 1, early=early, drop_before=True)["joint"]
        assert not timing.replay(c, "fast", 1, early=early, upper=65)["joint"]
        assert timing.replay(c, "fast", 1, early=early, upper=80)["joint"]


def test_round_limit_is_independent_of_linear_concession_schedule():
    c = next(c for c in timing.inputs() if c["scene"] == "fan_drop")
    for limit in range(1, 6):
        with timing.parameters(timing.Config(rounds=limit)):
            row = timing.replay(c, "fast", 1)
            assert row["started"] == min(limit, 3)
            assert row["joint"] == int(limit >= 3)


def test_grid_and_target_controls():
    data = read("targets")
    for mode, expected in (("priority", [200, 200, 500, 100, 100, 0, 0]),
                           ("protected", [500]*7)):
        assert [round(float(r["joint"])*600) for r in data if r["mode"] == mode] == expected
    rows = read("ranges")
    outcomes = {(r["retry_protected"], r["lower"]): float(r["joint"])
                for r in rows if r["upper"] == "70"}
    assert outcomes["0", "60"] == .75 and outcomes["0", "70"] == 1
    assert outcomes["1", "60"] == outcomes["1", "70"] == 1


def test_timing_denominators_and_counts():
    keys = "axis window phase budget rounds collect_limit reserve profile".split()
    groups = {}
    for row in read("timing_raw"):
        key = tuple(row[k] for k in keys)
        cases = groups.setdefault(key, {})
        case = row["scene"], row["trial"]
        assert case not in cases
        cases[case] = row
    for summary in read("timing"):
        rows = groups.pop(tuple(summary[k] for k in keys))
        assert len(rows) == int(summary["n"]) == 600
        full = [r for r in rows.values() if r["reason"] != "split"]
        assert len(full) == int(summary["collected"])
        for k in ("timeout", "submit", "joint"):
            assert sum(int(r[k]) for r in full) == int(summary[k])
        assert all(int(r["started"]) <= int(r["rounds"]) for r in full)
    assert not groups


def test_protection_counts_and_fair_comparison():
    rows = read("guard_raw")
    assert len(rows) == 12000
    assert Counter(r["scene"] for r in rows if int(r["protected"])) == {"rest": 87, "air": 226}
    assert all(float(r["selected_error"]) <= float(r["fixed_error"]) for r in rows)


def test_thermal_tradeoff_and_restore():
    before = evidence.passenger.FEEL_STEP, evidence.passenger.FEEL_HOLD_S
    rows = [evidence.thermal(step, 30, "hot_sun") for step in (1, 2)]
    assert rows[0]["overshoot_c"] < rows[1]["overshoot_c"]
    assert rows[0]["setting_tv"] < rows[1]["setting_tv"]
    assert before == (evidence.passenger.FEEL_STEP, evidence.passenger.FEEL_HOLD_S)
    assert [float(r["discomfort_s"]) for r in read("temperature")
            if r["hold"] == "30"] == [135, 132]
