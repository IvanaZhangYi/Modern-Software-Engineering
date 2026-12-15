"""Run each simulated scenario on its own temporary MQTT broker and database."""
import json
import time
from concurrent.futures import ThreadPoolExecutor

from e2e_notice_local import P, isolated, until

DURATIONS = dict(fatigue=28, cold_conflict=32, air_quality=40, collision=14, distracted_collision=14)


def run(name):
    events = []
    with isolated(events) as client:
        client.publish(P.SIM_CONTROL, json.dumps({"scenario": name}), qos=1).wait_for_publish(timeout=2)
        until(lambda: any(k == P.SIM_STATUS and d["scenario"] == name and d["t"] >= DURATIONS[name]
                          for k, d in reversed(events)), DURATIONS[name] + 8)
    start = next(i for i, (k, d) in enumerate(events) if k == P.SIM_RESET and d["scenario"] == name)
    rows = events[start:]
    levels = sorted({d["level"] for k, d in rows if k == P.DRIVER_STATE})
    decisions = [(d["source"], d["action"], d["value"], d["outcome"]) for k, d in rows if k == P.DECISION]
    alerts = {}
    for k, d in rows:
        if k == P.SAFETY_ALERT:
            alerts.setdefault(d["level"], [d["driver_level"], d["ttc_s"], d["warn_ttc_s"]])
    if name == "fatigue":
        ok = {"tired", "asleep", "normal"} <= set(levels)
    elif name == "cold_conflict":
        ok = any(a == "set_temp_passenger" and o == "rejected" and s == "environment" for s,a,v,o in decisions)
    elif name == "air_quality":
        ok = any(a == "air_mode" and v == "fresh" and o == "executed" for s,a,v,o in decisions)
    else:
        ok = {"warning","critical","none"} <= alerts.keys() and alerts["warning"][0] == (
            "distracted" if name == "distracted_collision" else "normal")
    return dict(scenario=name, passed=ok, duration_s=DURATIONS[name], levels=levels, alerts=alerts, decisions=decisions)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(run, DURATIONS))
    print(json.dumps(results, ensure_ascii=False, indent=2))
    raise SystemExit(int(not all(row["passed"] for row in results)))
