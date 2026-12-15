"""Read-only statistics for MQTT request generation to arbitration start."""
import argparse
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[1] / "backend/data/cockpit.db")
    parser.add_argument("--start", type=int, default=1792631067719, help="Inclusive timestamp, ms")
    parser.add_argument("--end", type=int, default=1793768940189, help="Inclusive timestamp, ms")
    args = parser.parse_args()
    sql = """SELECT ts - request_ts FROM decision_log
             WHERE request_ts IS NOT NULL AND ts BETWEEN ? AND ? ORDER BY 1"""
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        values = [ms for ms, in db.execute(sql, (args.start, args.end))]
    n = len(values)
    if not n:
        parser.error("No records in this interval")
    print(json.dumps(dict(n=n, min_ms=values[0], mean_ms=round(sum(values)/n, 3),
                          p50_ms=values[math.ceil(n*.5)-1], p95_ms=values[math.ceil(n*.95)-1],
                          max_ms=values[-1], histogram_ms=Counter(values)), indent=2))


if __name__ == "__main__":
    main()
