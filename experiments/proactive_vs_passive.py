"""主动模式与被动模式对比实验（快于实时的离线仿真，不需要 MQTT broker）。

- 主动模式：环境智能体按传感器自动调节；仿真乘客在不适持续 N 秒后仍会自己下指令
- 被动模式：关闭环境智能体，只有仿真乘客在不适持续 N 秒后下指令（之后冷却 60 秒再说下一句）
两种模式使用同一套车舱物理模型（cockpit.simulator.Cabin，主驾 / 副驾双温区）、仲裁器和乘客指令解析器。
仿真乘客坐在副驾，按副驾温区的温度判断冷热，指令也只调副驾温区。
每次运行的决策和事件写入 SQLite（与 recorder 同样的表结构），统计也从 SQLite 读出：
- 不适总时长、首次响应时间（不适开始 → 第一次针对性的执行决策）、恢复舒适用时
- 乘客操作次数（仿真乘客说话次数）、环境智能体改设定温度的次数（衡量是否来回调）

用法：python experiments/proactive_vs_passive.py [--patience 30] [--duration 300] [--db results/pvp.db]
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from cockpit import protocol as P  # noqa: E402
from cockpit.agents.environment import EnvironmentPolicy  # noqa: E402
from cockpit.agents.passenger import parse  # noqa: E402
from cockpit.arbiter import Arbiter, make_request  # noqa: E402
from cockpit.recorder import open_db  # noqa: E402
from cockpit.simulator import Cabin  # noqa: E402

DT = 0.1
TARGET = 24.0
COMFORT_BAND = 1.5   # 乘客觉得冷/热的阈值（偏离目标多少度）
CO2_STUFFY = 1000

# 不适类型 -> (乘客说的话, 针对这种不适的设置项)
COMPLAINTS = {
    "hot": ("有点热", {"hvac.set_temp_passenger", "hvac.fan"}),
    "cold": ("有点冷", {"hvac.set_temp_passenger", "hvac.fan", "seat_heater.level"}),
    "stuffy": ("开一下外循环", {"hvac.air_mode"}),
}


def setup_hot(c):
    c.heat_source, c.temp, c.temp_p, c.seats = 40.0, 30.0, 30.0, [True, True, False, False]


def setup_cold(c):
    c.heat_source, c.temp, c.temp_p, c.seats = 8.0, 12.0, 12.0, [True, True, False, False]


def setup_air(c):
    c.seats, c.co2 = [True] * 4, 900.0


def setup_mixed(c):
    setup_hot(c)
    c.seats, c.co2 = [True] * 4, 850.0


SCENARIOS = {"hot_sun": setup_hot, "cold_morning": setup_cold, "air_quality": setup_air, "hot_crowded": setup_mixed}


def discomforts(c: Cabin) -> set[str]:
    out = set()
    if c.temp_p > TARGET + COMFORT_BAND:
        out.add("hot")
    if c.temp_p < TARGET - COMFORT_BAND:
        out.add("cold")
    if c.co2 > CO2_STUFFY:
        out.add("stuffy")
    return out


def run(conn, run_id: str, scenario: str, mode: str, duration_s: float, patience_s: float, cooldown_s: float = 60, *, arbiter_factory=Arbiter):
    cabin = Cabin()
    SCENARIOS[scenario](cabin)
    arb = arbiter_factory(request_ttl_ms=10**9)
    policy = EnvironmentPolicy(TARGET)
    last_sent: dict = {}
    since: dict[str, float] = {}      # 不适类型 -> 开始时间
    next_complain: dict[str, float] = {}
    t, step = 0.0, 0

    def ms(x):
        return int(x * 1000)

    def event(kind, payload):
        conn.execute("INSERT INTO event_log(ts, topic, payload) VALUES (?,?,?)",
                     (ms(t), f"{run_id}/{kind}", json.dumps(payload, ensure_ascii=False)))

    def submit(source, priority, device, action, value, reason, hold_s=None):
        req = make_request(source, priority, device, action, value, reason, hold_s)
        req["ts"] = ms(t)
        d = arb.decide(req, now=ms(t))
        conn.execute("INSERT INTO decision_log(decision_id, ts, request_ts, request_id, source, priority, device, "
                     "action, requested_value, value, outcome, reason, note, hold_s) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            f"{run_id}-{d['decision_id']}", d["ts"], d["request_ts"], run_id, d["source"], d["priority"],
            d["device"], d["action"], json.dumps(d["requested_value"]), json.dumps(d["value"]), d["outcome"],
            d["reason"], d["note"], d["hold_s"]))
        if d["outcome"] == "executed":
            cabin.device[P.setting_key(device, action)] = d["value"]

    while t < duration_s:
        if step % int(1 / DT) == 0:  # 每秒：传感器 + 乘客感受
            policy.sensors = {"cabin_temp": {"value": (cabin.temp + cabin.temp_p) / 2, "driver": cabin.temp,
                                             "passenger": cabin.temp_p}, "co2": {"value": cabin.co2},
                              "ambient_light": {"value": cabin.lux}, "seat_occupancy": {"count": sum(cabin.seats)}}
            now = discomforts(cabin)
            for k in now - since.keys():
                since[k] = t
                event("discomfort_start", {"kind": k})
            for k in set(since) - now:
                event("discomfort_end", {"kind": k, "duration_s": round(t - since.pop(k), 1)})
            for k, start in since.items():
                if t - start >= patience_s and t >= next_complain.get(k, 0):
                    text = COMPLAINTS[k][0]
                    event("utterance", {"kind": k, "text": text})
                    parsed = parse(text, arb.state, seat="front_passenger")
                    for device, action, value in parsed["actions"]:
                        submit("passenger", "passenger_explicit", device, action, value, f"乘客：「{text}」",
                               parsed["hold_s"])
                    next_complain[k] = t + cooldown_s
        if mode == "proactive" and step % int(2 / DT) == 0:  # 环境智能体每 2 秒评估一次
            for device, action, value, priority, reason in policy.desired():
                key = P.setting_key(device, action)
                if arb.state.get(key) == value:
                    continue
                prev = last_sent.get(key)
                if prev and prev[0] == value and t - prev[1] < 15:
                    continue
                last_sent[key] = (value, t)
                submit("environment", priority, device, action, value, reason)
        cabin.step(DT)
        t += DT
        step += 1
    for k, start in since.items():
        event("discomfort_end", {"kind": k, "duration_s": round(t - start, 1), "unresolved": True})
    conn.commit()


def summarize(conn, run_id: str) -> dict:
    """从 SQLite 统计一次运行的指标。"""
    ev = [(ts, topic.split("/")[-1], json.loads(p)) for ts, topic, p in conn.execute(
        "SELECT ts, topic, payload FROM event_log WHERE topic LIKE ? ORDER BY ts, id", (f"{run_id}/%",))]
    dec = list(conn.execute("SELECT ts, device, action, source FROM decision_log WHERE request_id=? "
                            "AND outcome='executed' ORDER BY ts", (run_id,)))
    discomfort_s = sum(p["duration_s"] for _, k, p in ev if k == "discomfort_end")
    unresolved = sum(1 for _, k, p in ev if k == "discomfort_end" and p.get("unresolved"))
    responses, recoveries = [], []
    for ts, k, p in ev:
        if k != "discomfort_start":
            continue
        keys = COMPLAINTS[p["kind"]][1]
        first = next((d_ts for d_ts, dev, act, _ in dec if d_ts >= ts and f"{dev}.{act}" in keys), None)
        if first is not None:
            responses.append((first - ts) / 1000)
        end = next((e_ts for e_ts, ek, ep in ev if ek == "discomfort_end" and ep["kind"] == p["kind"] and e_ts >= ts), None)
        if end is not None:
            recoveries.append((end - ts) / 1000)
    return {
        "discomfort_s": round(discomfort_s, 1),
        "unresolved": unresolved,
        "first_response_s": round(sum(responses) / len(responses), 1) if responses else None,
        "time_to_comfort_s": round(sum(recoveries) / len(recoveries), 1) if recoveries else None,
        "passenger_ops": sum(1 for _, k, _ in ev if k == "utterance"),
        "agent_actions": sum(1 for *_, src in dec if src == "environment"),
        "setpoint_changes": sum(1 for _, dev, act, src in dec
                                if src == "environment" and dev == "hvac" and act in P.TEMP_ZONES),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--patience", type=float, default=30, help="乘客不适持续多少秒后开口")
    ap.add_argument("--duration", type=float, default=300)
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parent / "results" / "proactive_vs_passive.db")
    ap.add_argument("--scenarios", nargs="*", default=list(SCENARIOS))
    args = ap.parse_args()

    if args.db.exists():
        args.db.unlink()
    conn = open_db(args.db)
    rows = []
    for sc in args.scenarios:
        for mode in ("proactive", "passive"):
            run_id = f"{sc}:{mode}"
            run(conn, run_id, sc, mode, args.duration, args.patience)
            rows.append({"scenario": sc, "mode": mode, **summarize(conn, run_id)})
    conn.close()

    head = f"{'场景':14s} {'模式':10s} {'不适总时长s':>10s} {'首次响应s':>9s} {'恢复舒适s':>9s} {'乘客操作':>8s} {'智能体操作':>9s} {'改设定温度':>9s} {'未解决':>6s}"
    print(head)
    fmt = lambda v: "—" if v is None else str(v)
    for r in rows:
        print(f"{r['scenario']:14s} {r['mode']:10s} {r['discomfort_s']:>10} {fmt(r['first_response_s']):>9s} "
              f"{fmt(r['time_to_comfort_s']):>9s} {r['passenger_ops']:>8} {r['agent_actions']:>9} {r['setpoint_changes']:>9} {r['unresolved']:>6}")
    out = args.db.with_suffix(".json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细：{args.db}，汇总：{out}")


if __name__ == "__main__":
    main()
