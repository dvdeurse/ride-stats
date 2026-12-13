"""Simplified route per ride (for the heatmap) and matching rides over the same route.

A ride's route is its GPS track resampled every TRACK_STEP_M metres and stored as an encoded polyline
(Google's format, 5 decimals ≈ 1 m). Matched rides: start and end within MATCH_ENDPOINT_M, distance
within MATCH_DISTANCE_PCT, and the two routes, both resampled to SHAPE_POINTS points along their length,
on average within MATCH_SHAPE_M of each other.
"""

from __future__ import annotations

import sqlite3

import numpy as np

from app.metrics.climbs import haversine

TRACK_STEP_M = 100.0
SHAPE_POINTS = 60
MATCH_ENDPOINT_M = 200.0
MATCH_DISTANCE_PCT = 0.05
MATCH_SHAPE_M = 150.0


# ---------------------------------------------------------------- polyline encoding

def encode_polyline(points: np.ndarray) -> str:
    out = []
    prev = (0, 0)
    for lat, lng in points:
        cur = (int(round(lat * 1e5)), int(round(lng * 1e5)))
        for v in (cur[0] - prev[0], cur[1] - prev[1]):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev = cur
    return "".join(out)


def decode_polyline(s: str) -> np.ndarray:
    coords, i, lat, lng = [], 0, 0, 0
    while i < len(s):
        vals = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(s[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            vals.append(~(result >> 1) if result & 1 else result >> 1)
        lat += vals[0]
        lng += vals[1]
        coords.append((lat / 1e5, lng / 1e5))
    return np.array(coords, dtype=np.float64).reshape(-1, 2)


# ---------------------------------------------------------------- tracks

def _along(latlng: np.ndarray) -> np.ndarray:
    lat = np.radians(latlng[:, 0])
    dlat = np.diff(lat)
    dlng = np.radians(np.diff(latlng[:, 1])) * np.cos((lat[1:] + lat[:-1]) / 2)
    return np.r_[0.0, np.cumsum(6371000.0 * np.hypot(dlat, dlng))]


def resample_along(latlng: np.ndarray, n: int | None = None, step: float | None = None) -> np.ndarray:
    ll = latlng[~np.isnan(latlng).any(axis=1)]
    if len(ll) < 2:
        return ll
    s = _along(ll)
    if s[-1] <= 0:
        return ll[:1]
    targets = np.linspace(0, s[-1], n) if n else np.r_[np.arange(0, s[-1], step), s[-1]]
    return np.column_stack([np.interp(targets, s, ll[:, 0]), np.interp(targets, s, ll[:, 1])])


def track_polyline(latlng: np.ndarray | None) -> str | None:
    if latlng is None or len(latlng) < 2:
        return None
    pts = resample_along(latlng.astype(np.float64), step=TRACK_STEP_M)
    return encode_polyline(pts) if len(pts) >= 2 else None


def store_track(conn: sqlite3.Connection, activity_id: int, polyline: str | None) -> None:
    conn.execute("DELETE FROM tracks WHERE activity_id = ?", (activity_id,))
    if polyline:
        conn.execute("INSERT INTO tracks (activity_id, polyline) VALUES (?, ?)", (activity_id, polyline))


# ---------------------------------------------------------------- matching

def shape_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Mean distance (m) between two routes sampled at the same fractions of their length."""
    pa, pb = resample_along(a, n=SHAPE_POINTS), resample_along(b, n=SHAPE_POINTS)
    if len(pa) != SHAPE_POINTS or len(pb) != SHAPE_POINTS:
        return float("inf")
    lat = np.radians((pa[:, 0] + pb[:, 0]) / 2)
    dy = np.radians(pa[:, 0] - pb[:, 0])
    dx = np.radians(pa[:, 1] - pb[:, 1]) * np.cos(lat)
    return float(np.mean(6371000.0 * np.hypot(dx, dy)))


def matched_rides(conn: sqlite3.Connection, ride_id: int) -> list[dict]:
    me = conn.execute(
        """SELECT a.*, t.polyline FROM activities a JOIN tracks t ON t.activity_id = a.id WHERE a.id = ?""",
        (ride_id,)).fetchone()
    if me is None or me["start_lat"] is None or not me["distance_m"]:
        return []
    indoor = me["category"] == "indoor"
    deg = MATCH_ENDPOINT_M / 111000 * 2
    cands = conn.execute(
        """SELECT a.id, a.name, a.start_date_local, a.distance_m, a.moving_time_s, a.elevation_gain_m, a.category,
                  a.start_lat, a.start_lng, a.end_lat, a.end_lng, t.polyline,
                  m.np, m.avg_watts, m.avg_hr, m.tss
           FROM activities a JOIN tracks t ON t.activity_id = a.id
           LEFT JOIN activity_metrics m ON m.activity_id = a.id
           WHERE a.distance_m BETWEEN ? AND ?
             AND a.start_lat BETWEEN ? AND ? AND a.end_lat BETWEEN ? AND ?
             AND (a.category = 'indoor') = ?""",
        (me["distance_m"] * (1 - MATCH_DISTANCE_PCT), me["distance_m"] * (1 + MATCH_DISTANCE_PCT),
         me["start_lat"] - deg, me["start_lat"] + deg, me["end_lat"] - deg, me["end_lat"] + deg, indoor)).fetchall()
    mine = decode_polyline(me["polyline"])
    out = []
    for c in cands:
        if c["end_lat"] is None:
            continue
        if haversine(c["start_lat"], c["start_lng"], me["start_lat"], me["start_lng"]) > MATCH_ENDPOINT_M:
            continue
        if haversine(c["end_lat"], c["end_lng"], me["end_lat"], me["end_lng"]) > MATCH_ENDPOINT_M:
            continue
        if c["id"] != ride_id:
            dist = shape_distance(mine, decode_polyline(c["polyline"]))
            if dist > MATCH_SHAPE_M:
                continue
        row = {k: c[k] for k in c.keys() if k != "polyline"}
        row["avg_speed_kmh"] = c["distance_m"] / c["moving_time_s"] * 3.6 if c["moving_time_s"] else None
        row["this"] = c["id"] == ride_id
        out.append(row)
    if len(out) < 2:
        return []
    out.sort(key=lambda r: r["start_date_local"])
    return out


def heatmap(conn: sqlite3.Connection, category: str | None = None, since: str | None = None) -> list[str]:
    where, args = ["a.category != 'indoor'"], []
    if category:
        where.append("a.category = ?")
        args.append(category)
    if since:
        where.append("a.start_date_local >= ?")
        args.append(since)
    return [r[0] for r in conn.execute(
        f"SELECT t.polyline FROM tracks t JOIN activities a ON a.id = t.activity_id WHERE {' AND '.join(where)}", args)]
