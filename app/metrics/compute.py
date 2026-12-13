"""Compute and store per-ride metrics, power/HR curves and the daily training load.

TSS source, in order of preference: power (needs FTP) → heart rate (needs LTHR) →
estimated from moving time (as if ridden at IF 0.70). The source is stored with the value.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Callable

import numpy as np

from app.importer.streams import load_streams
from app.metrics import heartrate as hrm
from app.metrics import power as pw
from app.metrics.athlete import AthleteValues, SettingsResolver
from app.metrics.climbs import ride_climbs, store_climbs
from app.metrics.load import rebuild_daily_load
from app.metrics.routes import store_track, track_polyline
from app.metrics.series import resample

ESTIMATED_IF = 0.70
_compute_lock = threading.Lock()


def ride_metrics(streams: dict[str, np.ndarray], athlete: AthleteValues, moving_time_s: int | None) -> dict:
    """All metrics for one ride (pure function: streams + athlete values in, numbers out)."""
    m: dict = {"settings_id": athlete.settings_id, "ftp_used": athlete.ftp, "lthr_used": athlete.lthr,
               "power_curve": {}, "hr_curve": {}}
    r = resample(streams) if streams else None
    if r is None:
        secs = moving_time_s or 0
        m["tss"] = secs / 3600 * ESTIMATED_IF ** 2 * 100 if secs else None
        m["tss_source"] = "estimated" if secs else None
        return m

    active = r.active
    m["active_s"] = r.active_seconds
    w_act = r.watts[active] if r.watts is not None else None
    hr_act = r.heartrate[active] if r.heartrate is not None else None
    if hr_act is not None and np.all(np.isnan(hr_act)):
        hr_act = None

    if w_act is not None:
        m["np"] = pw.normalized_power(w_act)
        m["avg_watts"] = float(w_act.mean())
        m["work_kj"] = float(w_act.sum() / 1000)
        m["variability_index"] = m["np"] / m["avg_watts"] if m["np"] and m["avg_watts"] else None
        m["intensity_factor"] = pw.intensity_factor(m["np"], athlete.ftp)
        m["power_zone_s"] = pw.power_zone_seconds(w_act, athlete.ftp)
        m["power_curve"] = pw.best_efforts(r.watts)
        if athlete.weight:
            m["watts_per_kg"] = m["avg_watts"] / athlete.weight
            m["np_per_kg"] = m["np"] / athlete.weight if m["np"] else None

    if hr_act is not None:
        m["avg_hr"] = float(np.nanmean(hr_act))
        m["max_hr_filtered"] = hrm.filtered_max_hr(r.heartrate)
        bounds = hrm.hr_zone_bounds(athlete.hr_zone_model, athlete.lthr, athlete.max_hr)
        if bounds:
            m["hr_zone_s"] = pw.zone_seconds(hr_act[~np.isnan(hr_act)], bounds)
        m["hr_curve"] = pw.best_efforts(r.heartrate, durations=[d for d in pw.CURVE_DURATIONS if d >= 5])
        m["efficiency_factor"] = hrm.efficiency_factor(m.get("np"), hr_act)
        m["decoupling_pct"] = hrm.decoupling(w_act, hr_act)

    tss = pw.tss_from_power(r.active_seconds, m.get("np"), athlete.ftp)
    source = "power"
    if tss is None and hr_act is not None:
        tss, source = hrm.hr_tss(hr_act, athlete.lthr), "hr"
    if tss is None:
        secs = r.active_seconds or moving_time_s or 0
        tss, source = (secs / 3600 * ESTIMATED_IF ** 2 * 100, "estimated") if secs else (None, None)
    m["tss"], m["tss_source"] = tss, source
    return m


def _f(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else v


def store_metrics(conn: sqlite3.Connection, activity_id: int, m: dict) -> None:
    with conn:
        conn.execute("DELETE FROM activity_metrics WHERE activity_id = ?", (activity_id,))
        conn.execute("DELETE FROM power_curve WHERE activity_id = ?", (activity_id,))
        conn.execute("DELETE FROM hr_curve WHERE activity_id = ?", (activity_id,))
        conn.execute(
            """INSERT INTO activity_metrics (
                activity_id, settings_id, np, intensity_factor, tss, tss_source, variability_index,
                efficiency_factor, decoupling_pct, work_kj, watts_per_kg, np_per_kg, max_hr_filtered,
                power_zone_s_json, hr_zone_s_json, active_s, avg_watts, avg_hr, ftp_used, lthr_used
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (activity_id, m.get("settings_id"), _f(m.get("np")), _f(m.get("intensity_factor")), _f(m.get("tss")),
             m.get("tss_source"), _f(m.get("variability_index")), _f(m.get("efficiency_factor")),
             _f(m.get("decoupling_pct")), _f(m.get("work_kj")), _f(m.get("watts_per_kg")), _f(m.get("np_per_kg")),
             _f(m.get("max_hr_filtered")),
             json.dumps(m["power_zone_s"]) if m.get("power_zone_s") else None,
             json.dumps(m["hr_zone_s"]) if m.get("hr_zone_s") else None,
             m.get("active_s"), _f(m.get("avg_watts")), _f(m.get("avg_hr")), m.get("ftp_used"), m.get("lthr_used")),
        )
        conn.executemany("INSERT INTO power_curve (activity_id, duration_s, watts) VALUES (?, ?, ?)",
                         [(activity_id, d, w) for d, w in m["power_curve"].items()])
        conn.executemany("INSERT INTO hr_curve (activity_id, duration_s, bpm) VALUES (?, ?, ?)",
                         [(activity_id, d, b) for d, b in m["hr_curve"].items()])
        conn.execute("UPDATE activities SET metrics_computed_at = datetime('now'), has_heartrate = "
                     "CASE WHEN ? THEN has_heartrate AND ? ELSE has_heartrate END WHERE id = ?",
                     (m.get("active_s") is not None, m.get("avg_hr") is not None, activity_id))


def compute_activity(conn: sqlite3.Connection, activity_id: int, resolver: SettingsResolver | None = None) -> dict | None:
    row = conn.execute("SELECT start_date_local, moving_time_s FROM activities WHERE id = ?", (activity_id,)).fetchone()
    if row is None:
        return None
    resolver = resolver or SettingsResolver(conn)
    athlete = resolver.at(row["start_date_local"][:10])
    streams = load_streams(conn, activity_id)
    m = ride_metrics(streams, athlete, row["moving_time_s"])
    with conn:
        store_metrics(conn, activity_id, m)
        store_climbs(conn, activity_id, ride_climbs(streams, athlete.weight))
        store_track(conn, activity_id, track_polyline(streams.get("latlng")))
    return m


def compute_all(conn: sqlite3.Connection, only_missing: bool = False,
                progress: Callable[[int, int], None] | None = None) -> dict:
    """(Re)compute metrics for all rides (or those without metrics), then rebuild the daily load."""
    with _compute_lock:
        started = time.time()
        where = "WHERE metrics_computed_at IS NULL" if only_missing else ""
        ids = [r[0] for r in conn.execute(f"SELECT id FROM activities {where} ORDER BY start_ts DESC")]
        resolver = SettingsResolver(conn)
        for i, aid in enumerate(ids, 1):
            compute_activity(conn, aid, resolver)
            if progress and (i % 25 == 0 or i == len(ids)):
                progress(i, len(ids))
        days, _ = refresh_aggregates(conn)
        return {"rides": len(ids), "days": days, "seconds": round(time.time() - started, 1)}


def refresh_aggregates(conn: sqlite3.Connection) -> tuple[int, int]:
    """Rebuild what is derived from all rides together: daily load and the estimate history."""
    from app.metrics.estimates import rebuild_estimates
    return rebuild_daily_load(conn), rebuild_estimates(conn)


def after_change(conn: sqlite3.Connection) -> dict:
    """Call after rides were added or deleted: compute what's missing and refresh the load."""
    return compute_all(conn, only_missing=True)
