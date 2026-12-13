from datetime import date

import numpy as np
import pytest

from app import db
from app.metrics import heartrate as hrm
from app.metrics import power as pw
from app.metrics.athlete import AthleteValues, SettingsResolver
from app.metrics.compute import compute_all, ride_metrics
from app.metrics.load import compute_load
from app.metrics.records import power_curve, records
from app.metrics.series import fill_short_gaps, resample


def streams(watts=None, hr=None, step=1, t=None):
    n = len(watts if watts is not None else hr)
    s = {"time": np.asarray(t if t is not None else np.arange(n) * step, dtype=np.int32)}
    if watts is not None:
        s["watts"] = np.asarray(watts, dtype=np.float32)
    if hr is not None:
        s["heartrate"] = np.asarray(hr, dtype=np.float32)
    return s


ATH = AthleteValues(settings_id=1, ftp=250, lthr=170, max_hr=190, weight=70)


# ---------------------------------------------------------------- power

def test_steady_hour_at_fixed_power():
    m = ride_metrics(streams(np.full(3600, 200.0)), ATH, None)
    assert m["np"] == pytest.approx(200)
    assert m["avg_watts"] == pytest.approx(200) and m["variability_index"] == pytest.approx(1)
    assert m["intensity_factor"] == pytest.approx(0.8)
    assert m["tss"] == pytest.approx(64) and m["tss_source"] == "power"   # 1 h × 0.8² × 100
    assert m["work_kj"] == pytest.approx(720)
    assert m["watts_per_kg"] == pytest.approx(200 / 70)


def test_hour_at_ftp_is_100_tss():
    assert ride_metrics(streams(np.full(3600, 250.0)), ATH, None)["tss"] == pytest.approx(100)


def test_np_rewards_variability():
    w = np.tile(np.r_[np.full(60, 100.0), np.full(60, 300.0)], 30)  # 1 h of 1-min on/off
    m = ride_metrics(streams(w), ATH, None)
    assert m["avg_watts"] == pytest.approx(200)
    assert m["np"] > 230 and m["variability_index"] > 1.15


def test_zones_and_best_efforts():
    w = np.r_[np.full(600, 125.0), np.full(600, 180.0), np.full(600, 250.0), np.full(5, 1000.0), np.full(595, 0.0)]
    m = ride_metrics(streams(w), ATH, None)
    z = m["power_zone_s"]
    assert len(z) == 7 and sum(z) == 2400
    assert z[0] == 600 + 595 and z[1] == 600 and z[3] == 600 and z[6] == 5   # 50 %, 72 %, 100 %, 400 % of FTP
    assert m["power_curve"][5] == pytest.approx(1000)
    assert m["power_curve"][600] == pytest.approx((595 * 250 + 5 * 1000) / 600)  # 256.25
    assert 1 in m["power_curve"] and 3600 not in m["power_curve"]


def test_smart_recording_and_pauses():
    # every 3 s for 30 min, then a 30 min café stop (no samples), then 30 min more
    t = np.r_[np.arange(0, 1800, 3), np.arange(3600, 5400, 3)]
    m = ride_metrics(streams(np.full(len(t), 200.0), t=t), ATH, None)
    assert m["active_s"] == pytest.approx(3600, abs=5)   # pause excluded, 3 s gaps filled
    assert m["np"] == pytest.approx(200, abs=1)
    assert m["power_curve"][1800] == pytest.approx(200, abs=1)
    assert m["power_curve"][3600] < 120   # an hour can't bridge the stop: zeros in the pause


def test_fill_short_gaps():
    x = np.array([1, np.nan, np.nan, 4] + [np.nan] * 20 + [5.0])
    y = fill_short_gaps(x, max_gap=10)
    assert list(y[:4]) == [1, 1, 1, 4] and np.isnan(y[10])


def test_ride_without_power_meter():
    r = resample(streams(np.zeros(100)))
    assert r.watts is None


# ---------------------------------------------------------------- heart rate

def test_filtered_max_hr_ignores_spikes():
    hr = np.full(600, 150.0)
    hr[100] = 250   # strap glitch
    hr[300:310] = 182
    assert hrm.filtered_max_hr(hr) == 182


def test_hr_tss_and_fallback():
    m = ride_metrics(streams(hr=np.full(3600, 170.0)), ATH, None)
    assert m["tss_source"] == "hr" and m["tss"] == pytest.approx(100)
    no_lthr = AthleteValues(ftp=250)
    m = ride_metrics(streams(hr=np.full(3600, 150.0)), no_lthr, None)
    assert m["tss_source"] == "estimated" and m["tss"] == pytest.approx(49)  # 1 h at IF 0.70


def test_hr_zones_friel_and_max():
    m = ride_metrics(streams(np.full(600, 200.0), hr=np.r_[np.full(300, 175.0), np.full(300, 130.0)]), ATH, None)
    z = m["hr_zone_s"]
    assert len(z) == 7 and z[0] == 300 and z[4] == 300        # 130 < 81 % LTHR; 175 = 102.9 % → Z5a
    pct = AthleteValues(ftp=250, max_hr=200, hr_zone_model="pct_max_hr")
    z = ride_metrics(streams(np.full(600, 200.0), hr=np.full(600, 150.0)), pct, None)["hr_zone_s"]
    assert len(z) == 5 and z[2] == 600                       # 75 % of max


def test_ef_and_decoupling():
    hr = np.linspace(140, 154, 3600)
    m = ride_metrics(streams(np.full(3600, 200.0), hr=hr), ATH, None)
    assert m["efficiency_factor"] == pytest.approx(200 / 147, rel=1e-3)
    assert 3 < m["decoupling_pct"] < 6
    short = ride_metrics(streams(np.full(600, 200.0), hr=np.full(600, 140.0)), ATH, None)
    assert short["decoupling_pct"] is None   # < 20 min


def test_manual_ride_gets_estimated_tss():
    m = ride_metrics({}, ATH, 7200)
    assert m["tss_source"] == "estimated" and m["tss"] == pytest.approx(98)


# ---------------------------------------------------------------- settings history

def test_settings_resolver(tmp_path):
    conn = db.connect(tmp_path / "s.db")
    db.migrate(conn)
    conn.execute("INSERT INTO athlete (id, weight, raw_json) VALUES (1, 72, '{}')")
    conn.execute("INSERT INTO athlete_settings (effective_from, ftp) VALUES ('2020-01-01', 250)")
    conn.execute("INSERT INTO athlete_settings (effective_from, ftp, lthr) VALUES ('2024-01-01', 280, 170)")
    conn.execute("INSERT INTO athlete_settings (effective_from, weight) VALUES ('2025-06-01', 69)")  # profile: 72
    conn.commit()
    r = SettingsResolver(conn)
    assert (r.at("2019-05-01").ftp, r.at("2019-05-01").lthr) == (250, 170)   # before first row: earliest values
    assert r.at("2022-01-01").ftp == 250 and r.at("2024-01-01").ftp == 280
    assert r.at("2025-07-01").weight == 69 and r.at("2019-01-01").weight == 69   # own value, also backwards
    assert r.at("2025-07-01").ftp == 280                                          # partial row keeps FTP
    conn.execute("DELETE FROM athlete_settings WHERE weight IS NOT NULL")
    conn.commit()
    assert SettingsResolver(conn).at("2025-07-01").weight == 72                   # no own weight: profile


# ---------------------------------------------------------------- load

def test_ctl_atl_tsb():
    days = {f"2026-01-{d:02d}": 100.0 for d in range(1, 32)}
    series = compute_load(days, until=date(2026, 1, 31))
    first = series[0]
    assert first[1] == 100 and first[2] == pytest.approx(100 / 42) and first[3] == pytest.approx(100 / 7)
    assert first[4] == 0                                    # form of day 1 = yesterday's (0)
    last = series[-1]
    assert 50 < last[2] < 60 and last[3] > 98               # CTL builds slowly, ATL fast
    assert last[4] == pytest.approx(series[-2][2] - series[-2][3])

    rest = compute_load({"2026-01-01": 100.0}, until=date(2026, 1, 30))
    assert len(rest) == 30 and rest[-1][1] == 0
    assert rest[5][4] < 0 < rest[-1][4]                      # tired after the hard day, fresh after rest


# ---------------------------------------------------------------- end to end

def test_compute_all_on_imported_rides(tmp_path):
    from app.config import Settings
    from app.importer.export import run_import
    from tests.test_import import build_export

    settings = Settings(database_path=tmp_path / "e.db", watch_dir=tmp_path / "in", files_dir=tmp_path / "f")
    conn = db.connect(settings.database_path)
    db.migrate(conn)
    run_import(conn, build_export(tmp_path), settings, workers=1)
    conn.execute("INSERT INTO athlete_settings (effective_from, ftp, lthr) VALUES ('2026-01-01', 250, 165)")
    conn.commit()

    result = compute_all(conn)
    assert result["rides"] == 6 and result["days"] > 0
    rows = {r["name"]: dict(r) for r in conn.execute(
        "SELECT a.name, m.* FROM activities a JOIN activity_metrics m ON m.activity_id = a.id")}
    assert rows["Morning Ride"]["tss_source"] == "power" and rows["Morning Ride"]["ftp_used"] == 250
    assert rows["Manual ride"]["tss_source"] == "estimated"
    assert rows["TCX ride"]["np"] == pytest.approx(250)
    assert conn.execute("SELECT COUNT(*) FROM power_curve").fetchone()[0] > 0

    rec = records(conn)
    assert rec["power"][5]["value"] == pytest.approx(250) and rec["longest_distance_m"]["name"] == "Manual ride"
    curve = power_curve(conn)
    assert curve[0]["duration_s"] == 1 and curve[0]["watts"] == pytest.approx(250)
    load = conn.execute("SELECT * FROM daily_load ORDER BY date DESC LIMIT 1").fetchone()
    assert load["date"] == date.today().isoformat()


def test_hr_cleaning():
    from app.metrics.heartrate import clean_hr
    hr = np.r_[np.full(60, 150.0), [0, 0], np.full(30, 152.0),
               [212, 222, 231, 239, 239, 233], np.full(20, 236.0),   # strap artifact
               np.full(30, 155.0)]
    c = clean_hr(hr)
    assert np.isnan(c[60]) and np.isnan(c[95]) and np.nanmax(c) == 155
    assert hrm.filtered_max_hr(c) == 155
    zwift = ride_metrics(streams(np.full(600, 200.0), hr=np.zeros(600)), ATH, None)
    assert zwift.get("avg_hr") is None and zwift["tss_source"] == "power"
