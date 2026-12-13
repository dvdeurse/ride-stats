import numpy as np
import pytest

from app.metrics import climbs as C
from app.metrics import routes as R


def profile(segments, step_m=5.0, speed=5.0):
    """segments: [(length_m, grade)] → time/distance/altitude streams."""
    d, a = [0.0], [10.0]
    for length, grade in segments:
        n = int(length / step_m)
        for _ in range(n):
            d.append(d[-1] + step_m)
            a.append(a[-1] + step_m * grade)
    d, a = np.array(d), np.array(a)
    t = d / speed
    return {"time": t, "distance": d, "altitude": a}


def test_detects_short_steep_and_long_climbs():
    s = profile([(2000, 0), (400, 0.12), (1500, -0.02), (3000, 0.06), (2000, 0)])
    found = C.ride_climbs(s, weight=70)
    assert len(found) == 2
    berg, col = found
    assert berg["length_m"] == pytest.approx(400, abs=40) and berg["gain_m"] == pytest.approx(48, abs=5)
    assert berg["avg_grade"] == pytest.approx(0.12, abs=0.015)
    assert col["length_m"] == pytest.approx(3000, abs=80) and col["max_grade"] == pytest.approx(0.06, abs=0.01)
    assert col["vam"] == pytest.approx(180 / (3000 / 5) * 3600, rel=0.05)


def test_ignores_false_flats_and_bumps():
    assert C.ride_climbs(profile([(5000, 0.015)]), None) == []          # too shallow
    assert C.ride_climbs(profile([(150, 0.10), (1000, 0)]), None) == []  # too short / too little gain


def test_small_dip_does_not_split_a_climb():
    found = C.ride_climbs(profile([(1000, 0), (800, 0.07), (60, -0.05), (800, 0.07), (1000, 0)]), None)
    assert len(found) == 1 and found[0]["length_m"] == pytest.approx(1660, abs=80)


def test_polyline_roundtrip():
    pts = np.array([[50.85045, 4.34878], [50.85, 4.35], [50.9, 4.2], [-33.9, 151.2]])
    assert R.decode_polyline(R.encode_polyline(pts)) == pytest.approx(pts, abs=1e-5)
    assert R.encode_polyline(np.array([[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]])) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"


def loop(lat0=50.9, lng0=3.6, r=0.05, n=400, phase=0.0):
    ang = np.linspace(0, 2 * np.pi, n) + phase
    return np.column_stack([lat0 + r * np.sin(ang), lng0 + r * 1.6 * (1 - np.cos(ang))])


def test_shape_distance():
    a = loop()
    assert R.shape_distance(a, a + 0.0003) < 50                         # same loop, ~30 m off
    reverse = a[::-1]
    assert R.shape_distance(a, reverse) > 1000                          # other direction
    other = np.column_stack([a[:, 0] + 0.02 * np.sin(np.linspace(0, np.pi, len(a))), a[:, 1]])
    assert R.shape_distance(a, other) > R.MATCH_SHAPE_M                 # detour


def test_matched_rides_and_passes(tmp_path):
    from app import db
    conn = db.connect(tmp_path / "m.db")
    db.migrate(conn)
    track = loop()
    for rid, (offset, dist) in enumerate([(0, 30000), (0.0002, 30500), (0.0001, 36000), (0.03, 30000)], start=1):
        tr = track + offset
        conn.execute("""INSERT INTO activities (id, name, sport_type, category, start_date, start_date_local, start_ts,
                        distance_m, moving_time_s, start_lat, start_lng, end_lat, end_lng, raw_json)
                        VALUES (?, ?, 'Ride', 'road', '', ?, ?, ?, 3600, ?, ?, ?, ?, '{}')""",
                     (rid, f"r{rid}", f"2026-0{rid}-01T10:00:00", rid, dist, *tr[0], *tr[-1]))
        R.store_track(conn, rid, R.track_polyline(tr))
        conn.execute("""INSERT INTO climbs (activity_id, seq, start_s, end_s, length_m, gain_m, duration_s,
                        start_lat, start_lng, end_lat, end_lng) VALUES (?, 1, 0, 100, 1000, 60, ?, ?, ?, ?, ?)""",
                     (rid, 200 + rid, *tr[10], *tr[30]))
    conn.commit()
    m = R.matched_rides(conn, 1)
    assert [r["id"] for r in m] == [1, 2] and m[0]["this"]           # 3: too long, 4: elsewhere
    c = conn.execute("SELECT * FROM climbs WHERE activity_id = 1").fetchone()
    ps = C.passes(conn, c)
    assert [p["activity_id"] for p in ps] == [1, 2, 3]                 # fastest first; 4 is 3 km away


def test_tiny_bumps_and_noise_do_not_crash():
    rng = np.random.default_rng(1)
    s = profile([(3000, 0)] + [(20, 0.3), (20, -0.3)] * 30 + [(500, 0.08)])
    s["altitude"] = s["altitude"] + rng.normal(0, 1.5, len(s["altitude"]))
    found = C.ride_climbs(s, None)
    assert all(c["length_m"] > 0 for c in found)
