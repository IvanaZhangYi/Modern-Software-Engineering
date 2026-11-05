from cockpit import preference
from cockpit.recorder import open_db


def test_ema_and_feedback():
    prefs = {}
    rec = {"kind": "cloud", "actions": [{"device": "hvac", "action": "set_temp", "value": 26},
                                        {"device": "media", "action": "playlist", "value": "light"}]}
    ch = preference.from_feedback(prefs, rec, True)
    assert ch == {"accept.cloud": 1, "target_temp": 26.0, "playlist": "light"}
    prefs.update(ch)
    ch = preference.from_feedback(prefs, {**rec, "actions": [{"device": "hvac", "action": "set_temp", "value": 22}]}, True)
    assert ch["target_temp"] == 24.8 and ch["accept.cloud"] == 2   # 26 * 0.7 + 22 * 0.3
    assert preference.from_feedback(prefs, rec, False) == {"reject.cloud": 1}


def test_explicit_decision_updates_target_with_clamp():
    d = {"outcome": "executed", "priority": "passenger_explicit", "device": "hvac", "action": "set_temp", "value": 30}
    assert preference.from_decision({}, d) == {"target_temp": 28.0}
    assert preference.from_decision({}, {**d, "priority": "comfort_auto"}) == {}
    assert preference.from_decision({}, {**d, "outcome": "rejected"}) == {}


def test_save_and_read_back(tmp_path):
    db = tmp_path / "c.db"
    conn = open_db(db)
    preference.save(conn, {"target_temp": 25.5, "accept.emotion": 3})
    assert preference.load_all(conn) == {"target_temp": 25.5, "accept.emotion": 3}
    assert preference.read_value(db, "target_temp") == 25.5
    assert preference.read_value(db, "missing", 24.0) == 24.0
    assert preference.read_value(tmp_path / "none.db", "target_temp", 24.0) == 24.0
    conn.close()
