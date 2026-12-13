import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import db
from app.api.ride_detail import Ride1HzFull, km_splits, range_stats
from app.config import Settings
from app.importer.export import run_import
from app.metrics.compute import compute_all
from tests.test_import import build_export


def synthetic(n=1200, watts=200.0):
    t = np.arange(n)
    return {
        "time": t.astype(np.int32),
        "distance": (t * 10.0).astype(np.float32),            # 36 km/h
        "altitude": (t * 0.05).astype(np.float32),            # steady 0.5 % climb
        "watts": np.full(n, watts, dtype=np.float32),
        "heartrate": np.full(n, 150, dtype=np.float32),
        "latlng": np.column_stack([50 + t * 1e-5, 3 + t * 1e-5]).astype(np.float64),
    }


def test_range_stats():
    r = Ride1HzFull(synthetic())
    s = range_stats(r, 100, 699, ftp=250, weight=70)
    assert s["elapsed_s"] == 600 and s["moving_s"] == 600
    assert s["distance_m"] == pytest.approx(5990)
    assert s["avg_speed_kmh"] == pytest.approx(35.9, abs=0.1)
    assert s["np"] == pytest.approx(200) and s["intensity_factor"] == pytest.approx(0.8)
    assert s["avg_hr"] == 150 and s["watts_per_kg"] == pytest.approx(200 / 70)
    assert s["elevation_change_m"] == pytest.approx(29.95)


def test_splits_per_km():
    sp = km_splits(Ride1HzFull(synthetic()))
    assert [x["km"] for x in sp] == list(range(1, 13))
    assert sp[0]["moving_s"] == 101 and sp[0]["avg_speed_kmh"] == pytest.approx(36, abs=0.5)


def test_pause_is_not_moving():
    s = synthetic(1200)
    keep = (s["time"] < 400) | (s["time"] >= 1000)       # 10 min stop
    s = {k: v[keep] for k, v in s.items()}
    r = Ride1HzFull(s)
    st = range_stats(r, 0, 1199, None, None)
    assert st["elapsed_s"] == 1200 and st["moving_s"] == 600


@pytest.fixture
def client(tmp_path, monkeypatch):
    settings = Settings(database_path=tmp_path / "d.db", watch_dir=tmp_path / "in", files_dir=tmp_path / "f")
    conn = db.connect(settings.database_path)
    db.migrate(conn)
    run_import(conn, build_export(tmp_path), settings, workers=1)
    conn.execute("INSERT INTO athlete_settings (effective_from, ftp, lthr) VALUES ('2010-01-01', 250, 165)")
    conn.commit()
    compute_all(conn)
    conn.close()
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    from app.main import app
    with TestClient(app) as c:
        yield c, settings


def test_ride_detail_api(client):
    c, settings = client
    conn = db.connect(settings.database_path)
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM activities")}
    d = c.get(f"/api/rides/{ids['Morning Ride']}").json()
    assert d["ride"]["name"] == "Morning Ride" and d["track"] and d["series"]["watts"]
    assert len(d["power_zones"]) == 7 and d["power_curve"]["ride"]
    assert d["best_efforts"][0]["badge"] == "year"   # the 2016 TCX ride (250 W) holds the all-time best
    zwift = c.get(f"/api/rides/{ids['Zwift - Watopia']}").json()
    assert zwift["track"] is None and "latlng" not in zwift["series"]       # no fake map for indoor
    manual = c.get(f"/api/rides/{ids['Manual ride']}").json()
    assert "series" not in manual and manual["metrics"]["tss_source"] == "estimated"
    rng = c.get(f"/api/rides/{ids['Morning Ride']}/range?start=60&end=359").json()
    assert rng["elapsed_s"] == 300 and rng["np"] > 0
    assert c.get("/api/rides/999999").status_code == 404


def test_overview_api(client):
    c, settings = client
    d = c.get("/api/overview").json()
    assert d["totals"]["total"]["rides"] == 6
    cats = {r["category"]: r["rides"] for r in d["totals"]["by_category"]}
    assert cats["indoor"] == 1 and cats["gravel"] == 1
    assert d["bikes"][0]["id"] == "Canyon Ultimate" and len(d["weekly"]) == 12 and d["load"]["ctl"] >= 0
    curve = c.get("/api/power-curve").json()["curve"]
    assert curve[0]["duration_s"] == 1 and curve[0]["watts"] == pytest.approx(250)
    wkg = c.get("/api/power-curve?per_kg=true").json()["curve"]
    assert wkg[0]["wkg"] == pytest.approx(250 / 72.5)              # profile weight
    since = c.get("/api/power-curve?since=2026-01-01").json()["curve"]
    assert all(r["start_date_local"] >= "2026" for r in since)
    rec = c.get("/api/records").json()
    assert rec["longest_distance_m"]["name"] == "Manual ride"


def test_weekly_and_log_dates():
    from datetime import date

    from app.api.overview import week_start
    assert week_start(date(2026, 12, 13)) == date(2026, 12, 7)     # Sunday → Monday before
    assert week_start(date(2026, 12, 7)) == date(2026, 12, 7)


def test_periods_and_goals(client):
    c, _ = client
    d = c.get("/api/periods/2026?month=5").json()
    assert d["current"]["total"]["rides"] == 3 and d["since"] == "2026-05-01" and d["until"] == "2026-06-01"
    assert d["cumulative"]["series"][0]["year"] == 2026 and len(d["cumulative"]["series"][0]["values"]) == 31
    assert c.put("/api/goals", json={"period_type": "month", "period": "2026-05", "metric": "distance_km",
                                      "target": 10}).json()["ok"]
    assert c.put("/api/goals", json={"period_type": "year", "period": "26", "metric": "hours",
                                      "target": 1}).status_code == 400
    g = c.get("/api/periods/2026?month=5").json()["goals"]
    assert len(g) == 1 and g[0]["status"] in ("done", "missed")
    c.put("/api/goals", json={"period_type": "month", "period": "2026-05", "metric": "distance_km", "target": 0})
    assert c.get("/api/periods/2026?month=5").json()["goals"] == []
    rides = c.get("/api/rides?since=2026-05-01&until=2026-06-01&category=gravel").json()
    assert rides["total"] == 1


def test_goal_status_math(tmp_path):
    from datetime import date

    from app.api.periods import goals_for
    conn = db.connect(tmp_path / "g.db")
    db.migrate(conn)
    conn.execute("INSERT INTO goals (period_type, period, metric, target) VALUES ('year', '2026', 'distance_km', 1000)")
    conn.execute("""INSERT INTO activities (id, name, sport_type, category, start_date, start_date_local, start_ts,
                    distance_m, moving_time_s, raw_json) VALUES (1, 'r', 'Ride', 'road', '2026-01-10T08:00:00Z',
                    '2026-01-10T09:00:00', 1768032000, 300000, 36000, '{}')""")
    conn.commit()
    [g] = goals_for(conn, 2026, None, today=date(2026, 4, 1))       # 25 % of the year gone, 30 % done
    assert g["status"] == "on_track" and g["projected"] > 1000
    [g] = goals_for(conn, 2026, None, today=date(2026, 7, 1))       # 50 % gone, 30 % done
    assert g["status"] == "behind" and g["remaining_per_week"] == pytest.approx(700 / (184 / 7), rel=0.01)
