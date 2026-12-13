from datetime import date, timedelta

import numpy as np
import pytest

from app import db
from app.metrics import estimates as E


def test_cp_fit_recovers_model():
    cp, wp = 250.0, 20000.0
    pts = [(t, cp + wp / t) for t in E.CP_DURATIONS]
    fit = E.fit_cp(pts)
    assert fit["cp"] == pytest.approx(250) and fit["w_prime"] == pytest.approx(20000) and fit["r2"] > 0.999
    assert E.fit_cp([(180, 400), (300, 350)]) is None              # too few points
    assert E.fit_cp([(600, 300), (900, 280), (1200, 270)]) is None  # no short efforts


def _ride(conn, rid, day, curve=None, hr=None, max_hr=None):
    conn.execute("""INSERT INTO activities (id, name, sport_type, category, start_date, start_date_local, start_ts, raw_json)
                    VALUES (?, ?, 'Ride', 'road', ?, ?, ?, '{}')""",
                 (rid, f"ride {rid}", day + "T08:00:00Z", day + "T09:00:00", rid * 1000))
    conn.execute("INSERT INTO activity_metrics (activity_id, max_hr_filtered) VALUES (?, ?)", (rid, max_hr))
    for d, w in (curve or {}).items():
        conn.execute("INSERT INTO power_curve VALUES (?, ?, ?)", (rid, d, w))
    for d, b in (hr or {}).items():
        conn.execute("INSERT INTO hr_curve VALUES (?, ?, ?)", (rid, d, b))


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "e.db")
    db.migrate(c)
    return c


def test_estimates_history_and_suggestions(conn):
    today = date(2026, 6, 30)
    cp, wp = 260.0, 18000.0
    model = {d: cp + wp / d for d in E.CP_DURATIONS}
    _ride(conn, 1, "2026-06-01", model, {1200: 172, 3600: 165}, 190)
    _ride(conn, 2, "2026-06-10", {d: w * 0.9 for d, w in model.items()}, {1200: 160}, 188)
    for i, mh in enumerate((185, 180, 178), start=3):
        _ride(conn, i, f"2026-05-0{i}", None, None, mh)
    _ride(conn, 9, "2026-05-20", None, None, 230)                 # strap artifact, seen once
    conn.commit()
    assert E.rebuild_estimates(conn, today) > 0
    cur = E.current(conn)
    assert cur["eftp"]["value"] == pytest.approx(260, abs=1) and cur["eftp"]["confidence"] == "high"
    assert cur["w_prime"]["value"] == pytest.approx(18000, rel=0.01)
    assert cur["ftp_20min"]["value"] == pytest.approx(0.95 * (260 + 18000 / 1200))
    assert cur["max_hr"]["value"] == 190 and "seen only once" in cur["max_hr"]["reason"]
    assert cur["lthr"]["value"] == 165                              # best 60 min beats 0.95 × 172 = 163.4
    fields = {s["field"]: s["value"] for s in cur["suggestions"]}
    assert fields["ftp"] == 260 and fields["max_hr"] == 190

    # 100 days later without hard efforts: no power estimate any more
    E.rebuild_estimates(conn, today + timedelta(days=100))
    hist = E.history(conn)["series"]["eftp"]
    assert hist[-1][0] < (today + timedelta(days=100)).isoformat()


def test_apply_history_respects_manual_values(conn):
    model = {d: 250 + 20000 / d for d in E.CP_DURATIONS}
    _ride(conn, 1, "2026-01-05", model, None, None)
    _ride(conn, 2, "2026-04-05", {d: w * 1.1 for d, w in model.items()}, None, None)
    conn.execute("INSERT INTO athlete_settings (effective_from, ftp) VALUES ('2026-05-01', 300)")
    conn.commit()
    E.rebuild_estimates(conn, date(2026, 6, 1))
    assert E.apply_history(conn) >= 2
    rows = conn.execute("SELECT effective_from, ftp, source FROM athlete_settings ORDER BY 1").fetchall()
    est = [r for r in rows if r["source"] == "estimate"]
    assert est[0]["ftp"] == 250 and all(r["effective_from"] < "2026-05-01" for r in est)
    assert any(r["ftp"] == 275 for r in est)                       # the April jump
    assert rows[-1]["ftp"] == 300 and rows[-1]["source"] == "manual"
    n = len(rows)
    E.apply_history(conn)                                         # idempotent
    assert len(conn.execute("SELECT * FROM athlete_settings").fetchall()) == n
