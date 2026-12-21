"""记录器：订阅总线，把传感器数据、状态事件和仲裁决策写入 SQLite。

数据库只有这一个写入者，避免多进程同时写 SQLite。
"""

import json
import os
import sqlite3
import time
from pathlib import Path

from . import preference
from . import protocol as P
from .bus import AgentNode, setup_logging

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "cockpit.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sensor_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    sensor TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    topic TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decision_log (
    decision_id TEXT PRIMARY KEY,
    ts INTEGER NOT NULL,
    request_ts INTEGER,
    request_id TEXT,
    source TEXT,
    priority TEXT,
    device TEXT,
    action TEXT,
    requested_value TEXT,
    value TEXT,
    outcome TEXT NOT NULL,
    reason TEXT,
    note TEXT,
    blocked_by TEXT,
    overrides TEXT,
    hold_s REAL
);
CREATE TABLE IF NOT EXISTS user_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    recommendation_id TEXT,
    accepted INTEGER NOT NULL,
    payload TEXT
);
CREATE TABLE IF NOT EXISTS preference (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_ts INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sensor_ts ON sensor_log(ts);
CREATE INDEX IF NOT EXISTS idx_decision_ts ON decision_log(ts);
"""


def open_db(path: str | Path) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(decision_log)")}
    if "hold_s" not in cols:  # 旧数据库补上实际占用时长一列
        conn.execute("ALTER TABLE decision_log ADD COLUMN hold_s REAL")
    return conn


def _j(v):
    return None if v is None else json.dumps(v, ensure_ascii=False)


def main():
    setup_logging()
    db_path = os.environ.get("COCKPIT_DB", DEFAULT_DB)
    conn = open_db(db_path)
    node = AgentNode("recorder")
    pending = {"n": 0}

    @node.on(P.SENSOR_ALL)
    def on_sensor(topic, payload):
        conn.execute("INSERT INTO sensor_log(ts, sensor, payload) VALUES (?,?,?)",
                     (payload.get("ts"), topic.rsplit("/", 1)[-1], _j(payload)))
        pending["n"] += 1

    for t in (P.NEG_TRACE, P.JOINT_PLAN, P.DRIVER_STATE, P.PASSENGER_STATE, P.SAFETY_ALERT, P.UTTERANCE, P.SIM_STATUS,
              P.PASSENGER_EMOTION, P.HMI_RECOMMEND, P.HMI_NOTICE, P.AGENT_ASK, P.AGENT_TRACE):
        @node.on(t)
        def on_event(topic, payload):
            conn.execute("INSERT INTO event_log(ts, topic, payload) VALUES (?,?,?)",
                         (payload.get("ts"), topic, _j(payload)))
            pending["n"] += 1

    prefs = preference.load_all(conn)
    recommendations: dict[str, dict] = {}  # 推荐 id -> 推荐内容，反馈到达时用来更新偏好

    def publish_prefs():
        node.publish(P.PREFERENCE, {"preferences": prefs}, retain=True)

    def update_prefs(changes: dict):
        if changes:
            prefs.update(changes)
            preference.save(conn, changes)
            publish_prefs()

    @node.on(P.HMI_RECOMMEND)
    def on_recommend(topic, rec):
        recommendations[rec["recommendation_id"]] = rec
        if len(recommendations) > 200:
            recommendations.pop(next(iter(recommendations)))

    @node.on(P.HMI_FEEDBACK)
    def on_feedback(topic, fb):
        rid = fb.get("recommendation_id")
        if not rid:  # 撤销自动执行的操作，只记在 event_log
            conn.execute("INSERT INTO event_log(ts, topic, payload) VALUES (?,?,?)", (fb.get("ts"), topic, _j(fb)))
            conn.commit()
            return
        rec = recommendations.pop(rid, {})
        if conn.execute("SELECT 1 FROM user_feedback WHERE recommendation_id=?", (rid,)).fetchone():
            return
        accepted = bool(fb.get("accepted"))
        conn.execute("INSERT INTO user_feedback(ts, recommendation_id, accepted, payload) VALUES (?,?,?,?)",
                     (fb.get("ts"), rid, int(accepted), _j({"recommendation": rec, "feedback": fb})))
        update_prefs(preference.from_feedback(prefs, rec, accepted))
        conn.commit()

    @node.on(P.DECISION)
    def on_decision(topic, d):
        result = conn.execute(
            "INSERT OR IGNORE INTO decision_log(decision_id, ts, request_ts, request_id, source, priority, device, "
            "action, requested_value, value, outcome, reason, note, blocked_by, overrides, hold_s) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (d["decision_id"], d["ts"], d.get("request_ts"), d.get("request_id"), d.get("source"),
             d.get("priority"), d.get("device"), d.get("action"), _j(d.get("requested_value")),
             _j(d.get("value")), d["outcome"], d.get("reason"), d.get("note"),
             _j(d.get("blocked_by")), _j(d.get("overrides")), d.get("hold_s")),
        )
        if result.rowcount:
            update_prefs(preference.from_decision(prefs, d))
        conn.commit()

    def flush():
        if pending["n"]:
            conn.commit()
            pending["n"] = 0

    node.every(1.0, flush)
    node.every(30.0, publish_prefs)
    try:
        node.run()
    finally:
        conn.commit()
        conn.close()


if __name__ == "__main__":
    main()
