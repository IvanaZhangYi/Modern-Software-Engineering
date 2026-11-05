"""乘客偏好：从推荐反馈和乘客明确指令中学习，存在 SQLite 的 preference 表。

- target_temp / target_temp_passenger：主驾 / 副驾温区的偏好温度，指数滑动平均（新值权重 ALPHA），
  限制在 18–28 ℃；环境智能体用它替代固定 24 ℃
- playlist：最近一次接受的音乐类型
- accept.<kind> / reject.<kind>：各类推荐被接受 / 拒绝的次数

只有记录器写这张表；其他进程只读。
"""

import json
import sqlite3
import time
from pathlib import Path

ALPHA = 0.3
ZONE_PREF = {"set_temp": "target_temp", "set_temp_passenger": "target_temp_passenger"}
TEMP_RANGE = (18.0, 28.0)


def ema(old: float | None, new: float, alpha: float = ALPHA) -> float:
    return new if old is None else round(old * (1 - alpha) + new * alpha, 2)


def _temp(prefs: dict, value, key: str = "target_temp") -> float:
    lo, hi = TEMP_RANGE
    return min(hi, max(lo, ema(prefs.get(key), float(value))))


def from_feedback(prefs: dict, rec: dict, accepted: bool) -> dict:
    """返回需要更新的偏好项。"""
    kind = rec.get("kind", "unknown")
    key = f"{'accept' if accepted else 'reject'}.{kind}"
    changes = {key: int(prefs.get(key, 0)) + 1}
    if accepted:
        for a in rec.get("actions", []):
            if a["device"] == "hvac" and a["action"] in ZONE_PREF:
                key = ZONE_PREF[a["action"]]
                changes[key] = _temp(prefs, a["value"], key)
            elif (a["device"], a["action"]) == ("media", "playlist") and a["value"] != "off":
                changes["playlist"] = a["value"]
    return changes


def from_decision(prefs: dict, d: dict) -> dict:
    """乘客明确调温并被执行，也说明了偏好温度。"""
    if (d.get("outcome") == "executed" and d.get("priority") == "passenger_explicit"
            and d.get("device") == "hvac" and d.get("action") in ZONE_PREF):
        key = ZONE_PREF[d["action"]]
        return {key: _temp(prefs, d["value"], key)}
    return {}


def load_all(conn: sqlite3.Connection) -> dict:
    return {k: json.loads(v) for k, v in conn.execute("SELECT key, value FROM preference")}


def save(conn: sqlite3.Connection, changes: dict):
    now = int(time.time() * 1000)
    conn.executemany("INSERT OR REPLACE INTO preference(key, value, updated_ts) VALUES (?,?,?)",
                     [(k, json.dumps(v, ensure_ascii=False), now) for k, v in changes.items()])
    conn.commit()


def read_value(db_path: str | Path, key: str, default=None):
    """其他进程只读访问（数据库还没建好时返回默认值）。"""
    if not Path(db_path).exists():
        return default
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
        try:
            row = conn.execute("SELECT value FROM preference WHERE key=?", (key,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return default
    return json.loads(row[0]) if row else default
