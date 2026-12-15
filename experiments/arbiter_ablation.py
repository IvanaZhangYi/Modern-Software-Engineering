"""Compare arbitration policies offline without changing runtime priorities or the demo DB."""
import json
import tempfile
from pathlib import Path
from time import perf_counter_ns

from proactive_vs_passive import Arbiter, P, SCENARIOS, make_request, open_db, run, summarize


class ExperimentArbiter(Arbiter):
    def __init__(self, mode, **kwargs):
        super().__init__(**kwargs)
        self.mode = mode
        self.explicit = {}
        self.conflicts = self.overrides = self.changes = 0
        self.elapsed = []

    def decide(self, req, now):
        key = P.setting_key(req["device"], req["action"])
        start = perf_counter_ns()
        if self.mode == "arrival":
            self.holds.clear()
        elif self.mode == "same_tick":
            # Only compare priorities for requests at this exact simulation tick.
            if now != getattr(self, "last_tick", None):
                self.holds.clear()
            self.last_tick = now
        d = super().decide(req, now)
        self.elapsed.append(perf_counter_ns() - start)
        if req["source"] == "passenger" and d["outcome"] != "rejected":
            self.explicit[key] = (d["value"], now + 30000)
        elif req["source"] == "environment" and key in self.explicit:
            target, until = self.explicit[key]
            if now < until and req["value"] != target:
                self.conflicts += 1
                self.overrides += int(d["outcome"] == "executed")
        self.changes += int(d["outcome"] == "executed")
        return d


def probe(mode):
    arb = ExperimentArbiter(mode)
    rows = []
    for sec, source, target in [(0, "passenger", 26), (0, "environment", 21),
                                (10, "environment", 22), (20, "environment", 23),
                                (30, "environment", 24)]:
        priority = "passenger_explicit" if source == "passenger" else "comfort_auto"
        req = make_request(source, priority, "hvac", "set_temp_passenger", target, "probe", 30)
        req["ts"] = sec * 1000
        d = arb.decide(req, req["ts"])
        rows.append([sec, target, d["outcome"], arb.state["hvac.set_temp_passenger"]])
    return dict(trace=rows, conflicts=arb.conflicts, overrides=arb.overrides, changes=arb.changes)


def main():
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        conn = open_db(Path(tmp) / "runs.db")
        for mode in ("arrival", "same_tick", "hold"):
            scenarios = {}
            for name in SCENARIOS:
                arb = ExperimentArbiter(mode, request_ttl_ms=10**9)
                rid = mode + ":" + name
                run(conn, rid, name, "proactive", 300, 30, arbiter_factory=lambda **kwargs: arb)
                scenarios[name] = dict(**summarize(conn, rid), conflicts=arb.conflicts,
                                       overrides=arb.overrides, changes=arb.changes,
                                       decisions=len(arb.elapsed), elapsed_ns=sum(arb.elapsed))
            sums = {k: sum(row[k] for row in scenarios.values()) for k in
                    ("conflicts", "overrides", "changes", "discomfort_s", "passenger_ops")}
            sums["mean_decide_us"] = round(sum(r["elapsed_ns"] for r in scenarios.values()) /
                                          sum(r["decisions"] for r in scenarios.values()) / 1000, 2)
            results[mode] = dict(probe=probe(mode), scenarios=scenarios, totals=sums)
            print(mode, results[mode]["probe"]["overrides"], sums)
        conn.close()
    out = Path(__file__).parent / "results" / "arbiter_ablation.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
