"""Data for the ride detail page."""

from __future__ import annotations

import json
import sqlite3
import warnings
from datetime import date, timedelta

import numpy as np

from app.importer.streams import load_streams
from app.metrics import heartrate as hrm
from app.metrics import power as pw
from app.metrics.athlete import SettingsResolver
from app.metrics.heartrate import clean_hr
from app.metrics.series import fill_short_gaps

MAX_CHART_POINTS = 3000
MAX_MAP_POINTS = 2500
BEST_EFFORT_DURATIONS = (5, 15, 30, 60, 300, 600, 1200, 3600)


# ---------------------------------------------------------------- 1 Hz series

class Ride1HzFull:
    """All streams of a ride on a 1 Hz grid (seconds since start)."""

    def __init__(self, streams: dict[str, np.ndarray]):
        t = streams["time"].astype(np.int64)
        t = t - t.min()
        self.n = n = int(t.max()) + 1

        def place(v: np.ndarray) -> np.ndarray:
            out = np.full(n, np.nan)
            ok = ~np.isnan(v)
            out[t[ok]] = v[ok]
            return fill_short_gaps(out)

        self.active = place(np.ones(len(t))) == 1
        self.data: dict[str, np.ndarray] = {}
        for key in ("altitude", "distance", "velocity", "heartrate", "cadence", "watts", "temp"):
            if key in streams:
                x = place(streams[key].astype(np.float64))
                x[~self.active] = np.nan
                if key == "heartrate":
                    x = clean_hr(x)
                if key == "watts":
                    x = np.where(self.active, np.nan_to_num(x), np.nan)
                if not np.all(np.isnan(x)):
                    self.data[key] = x
        if "watts" in self.data and not np.nanmax(self.data["watts"]) > 0:
            del self.data["watts"]
        if "distance" in self.data:  # distance is cumulative: carry it through pauses
            d = self.data["distance"]
            self.data["distance"] = np.fmax.accumulate(np.where(np.isnan(d), -np.inf, d))
            self.data["distance"][np.isinf(self.data["distance"])] = np.nan
        self.latlng = None
        if "latlng" in streams:
            ll = streams["latlng"]
            lat, lng = place(ll[:, 0].astype(np.float64)), place(ll[:, 1].astype(np.float64))
            if not np.all(np.isnan(lat)):
                self.latlng = np.column_stack([lat, lng])


def _bucket_mean(x: np.ndarray, step: int) -> list:
    if step == 1:
        vals = x
    else:
        pad = (-len(x)) % step
        xp = np.concatenate([x, np.full(pad, np.nan)]).reshape(-1, step)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN buckets (pauses) → NaN
            vals = np.nanmean(xp, axis=1)
    return [None if np.isnan(v) else round(float(v), 1) for v in vals]


def chart_series(r: Ride1HzFull) -> dict:
    step = max(1, int(np.ceil(r.n / MAX_CHART_POINTS)))
    out = {"step": step, "t": list(range(0, r.n, step))}
    for key, x in r.data.items():
        if key == "velocity":
            x = x * 3.6  # km/h
        if key == "distance":
            out["distance"] = [None if np.isnan(v) else round(float(v) / 1000, 3) for v in x[::step]]
            continue
        out[key] = _bucket_mean(x, step)
    if r.latlng is not None:
        out["latlng"] = [None if np.isnan(a) else [round(float(a), 6), round(float(b), 6)]
                         for a, b in r.latlng[::step]]
    return out


def map_track(r: Ride1HzFull) -> list[list[float]] | None:
    if r.latlng is None:
        return None
    ll = r.latlng[~np.isnan(r.latlng).any(axis=1)]
    step = max(1, int(np.ceil(len(ll) / MAX_MAP_POINTS)))
    pts = ll[::step]
    if len(ll) and (len(ll) - 1) % step:
        pts = np.vstack([pts, ll[-1]])
    return [[round(float(a), 6), round(float(b), 6)] for a, b in pts]


# ---------------------------------------------------------------- range stats

def range_stats(r: Ride1HzFull, start: int, end: int, ftp: float | None, weight: float | None) -> dict:
    start, end = max(0, int(start)), min(r.n, int(end) + 1)
    if end - start < 2:
        return {}
    act = r.active[start:end]
    out = {"start": start, "end": end - 1, "elapsed_s": end - start, "moving_s": int(act.sum())}
    d = r.data.get("distance")
    if d is not None:
        seg = d[start:end]
        if not np.all(np.isnan(seg)):
            out["distance_m"] = float(np.nanmax(seg) - np.nanmin(seg))
            if out["moving_s"]:
                out["avg_speed_kmh"] = out["distance_m"] / out["moving_s"] * 3.6
    alt = r.data.get("altitude")
    if alt is not None:
        seg = alt[start:end]
        seg = seg[~np.isnan(seg)]
        if seg.size > 1:
            from app.importer.files import elevation_gain
            out["elevation_gain_m"] = float(elevation_gain(seg))
            out["elevation_change_m"] = float(seg[-1] - seg[0])
            if out.get("distance_m"):
                out["avg_grade_pct"] = out["elevation_change_m"] / out["distance_m"] * 100
    w = r.data.get("watts")
    if w is not None:
        seg = np.nan_to_num(w[start:end])[act]
        if seg.size:
            out["avg_watts"] = float(seg.mean())
            out["max_watts"] = float(seg.max())
            out["np"] = pw.normalized_power(seg)
            out["work_kj"] = float(seg.sum() / 1000)
            if ftp and out["np"]:
                out["intensity_factor"] = out["np"] / ftp
            if weight:
                out["watts_per_kg"] = out["avg_watts"] / weight
            if out.get("elevation_gain_m") and out["moving_s"]:
                out["vam"] = out["elevation_gain_m"] / out["moving_s"] * 3600
    for key, name in (("heartrate", "hr"), ("cadence", "cadence"), ("temp", "temp")):
        x = r.data.get(key)
        if x is not None:
            seg = x[start:end]
            if key == "cadence":
                seg = seg[seg > 0]
            if seg.size and not np.all(np.isnan(seg)):
                out[f"avg_{name}"] = float(np.nanmean(seg))
                out[f"max_{name}"] = float(np.nanmax(seg))
    return out


# ---------------------------------------------------------------- splits

def km_splits(r: Ride1HzFull) -> list[dict]:
    d = r.data.get("distance")
    if d is None:
        return []
    total = np.nanmax(d)
    if not total or total < 1000:
        return []
    idx = [0]
    for k in range(1, int(total // 1000) + 1):
        hit = np.nonzero(d >= k * 1000)[0]
        if hit.size:
            idx.append(int(hit[0]))
    if idx[-1] < r.n - 1 and total - (len(idx) - 1) * 1000 > 100:
        idx.append(r.n - 1)
    out = []
    for i in range(1, len(idx)):
        s = range_stats(r, idx[i - 1], idx[i], None, None)
        out.append({"km": i, "distance_m": s.get("distance_m"), "moving_s": s.get("moving_s"),
                    "avg_speed_kmh": s.get("avg_speed_kmh"), "avg_watts": s.get("avg_watts"),
                    "avg_hr": s.get("avg_hr"), "elevation_change_m": s.get("elevation_change_m"),
                    "start": idx[i - 1], "end": idx[i]})
    return out


# ---------------------------------------------------------------- comparisons

def _best_curve(conn: sqlite3.Connection, where: str, args: tuple) -> dict[int, float]:
    return {r[0]: r[1] for r in conn.execute(
        f"""SELECT pc.duration_s, MAX(pc.watts) FROM power_curve pc JOIN activities a ON a.id = pc.activity_id
            WHERE {where} GROUP BY pc.duration_s""", args)}


def best_efforts(conn: sqlite3.Connection, ride: sqlite3.Row, curve: dict[int, float]) -> list[dict]:
    """This ride's bests, with a badge when it beat everything before it (all time / that year)."""
    before_all = _best_curve(conn, "a.start_ts < ?", (ride["start_ts"],))
    year = ride["start_date_local"][:4]
    before_year = _best_curve(conn, "a.start_ts < ? AND substr(a.start_date_local, 1, 4) = ?",
                              (ride["start_ts"], year))
    best_now = _best_curve(conn, "1", ())
    out = []
    for d in BEST_EFFORT_DURATIONS:
        v = curve.get(d)
        if v is None:
            continue
        badge = None
        if v >= best_now.get(d, 0) - 1e-6:
            badge = "best"            # still the best ever
        elif v > before_all.get(d, 0):
            badge = "pr"              # was a PR when ridden
        elif v > before_year.get(d, 0):
            badge = "year"            # best of that year so far
        out.append({"duration_s": d, "watts": v, "badge": badge, "year": year})
    return out


def detail(conn: sqlite3.Connection, ride_id: int) -> dict | None:
    ride = conn.execute(
        """SELECT a.*, d.description, d.private_note, d.calories, d.device_name, d.laps_json,
                  g.brand_name, g.model_name
           FROM activities a LEFT JOIN activity_detail d ON d.activity_id = a.id
           LEFT JOIN gear g ON g.id = a.gear_id WHERE a.id = ?""", (ride_id,)).fetchone()
    if ride is None:
        return None
    metrics = conn.execute("SELECT * FROM activity_metrics WHERE activity_id = ?", (ride_id,)).fetchone()
    m = dict(metrics) if metrics else {}
    athlete = SettingsResolver(conn).at(ride["start_date_local"][:10])

    out: dict = {"ride": {k: ride[k] for k in ride.keys() if k not in ("raw_json", "laps_json")}, "metrics": m}
    out["ride"]["laps"] = json.loads(ride["laps_json"]) if ride["laps_json"] else []
    out["athlete"] = {"ftp": athlete.ftp, "lthr": athlete.lthr, "max_hr": athlete.max_hr, "weight": athlete.weight,
                      "hr_zone_model": athlete.hr_zone_model or "friel_lthr"}

    # zones
    if m.get("power_zone_s_json") and athlete.ftp:
        secs = json.loads(m["power_zone_s_json"])
        lows = [0] + [round(b * athlete.ftp) for b in pw.POWER_ZONE_BOUNDS]
        out["power_zones"] = [{"name": n, "seconds": s, "from_w": lo}
                              for n, s, lo in zip(pw.POWER_ZONE_NAMES, secs, lows)]
    if m.get("hr_zone_s_json"):
        secs = json.loads(m["hr_zone_s_json"])
        names = hrm.FRIEL_NAMES if len(secs) == 7 else hrm.MAXHR_NAMES
        bounds = hrm.hr_zone_bounds(athlete.hr_zone_model, athlete.lthr, athlete.max_hr) or []
        lows = [0] + [round(b) for b in bounds]
        out["hr_zones"] = [{"name": n, "seconds": s, "from_bpm": lo} for n, s, lo in zip(names, secs, lows)]

    # power curve vs best ever and best of the 90 days before the ride
    curve = {r[0]: r[1] for r in conn.execute(
        "SELECT duration_s, watts FROM power_curve WHERE activity_id = ? ORDER BY duration_s", (ride_id,))}
    if curve:
        day = date.fromisoformat(ride["start_date_local"][:10])
        since = (day - timedelta(days=90)).isoformat()
        out["power_curve"] = {
            "ride": curve,
            "best_ever": _best_curve(conn, "1", ()),
            "best_90d": _best_curve(conn, "a.start_date_local >= ? AND a.start_date_local < ?",
                                    (since, (day + timedelta(days=1)).isoformat())),
        }
        out["best_efforts"] = best_efforts(conn, ride, curve)

    # climbs, each with the number of passes and this pass's rank (fastest = 1)
    from app.metrics.climbs import passes
    out["climbs"] = []
    for c in conn.execute("SELECT * FROM climbs WHERE activity_id = ? ORDER BY seq", (ride_id,)):
        ps = passes(conn, c)
        rank = next((i + 1 for i, p in enumerate(ps) if p["id"] == c["id"]), None)
        best = ps[0] if ps else None
        out["climbs"].append({**dict(c), "passes": len(ps), "rank": rank,
                              "best": {k: best[k] for k in ("activity_id", "duration_s", "start_date_local")} if best else None})

    streams = load_streams(conn, ride_id)
    if "time" in streams and len(streams["time"]) > 1:
        r = Ride1HzFull(streams)
        if ride["category"] == "indoor":
            r.latlng = None  # virtual worlds (Zwift…) have fake coordinates
        out["series"] = chart_series(r)
        out["track"] = map_track(r)
        out["splits"] = km_splits(r)
    return out


def ride_range(conn: sqlite3.Connection, ride_id: int, start: int, end: int) -> dict | None:
    ride = conn.execute("SELECT start_date_local FROM activities WHERE id = ?", (ride_id,)).fetchone()
    if ride is None:
        return None
    streams = load_streams(conn, ride_id)
    if "time" not in streams:
        return {}
    athlete = SettingsResolver(conn).at(ride["start_date_local"][:10])
    return range_stats(Ride1HzFull(streams), start, end, athlete.ftp, athlete.weight)
