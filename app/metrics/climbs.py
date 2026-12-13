"""Automatic climb detection and comparison with earlier passes over the same climb.

On a 10 m distance grid with smoothed altitude, a climb runs from a low point to the highest point
reached before the road drops DROP_END_M below it (or stays flat for FLAT_END_M). It counts when it is
at least MIN_LENGTH_M long, gains MIN_GAIN_M and averages MIN_GRADE. Those limits catch the short,
steep Flemish hills as well as long Alpine climbs.
"""

from __future__ import annotations

import math
import sqlite3

import numpy as np

STEP_M = 10.0
SMOOTH_M = 60.0
MIN_LENGTH_M = 300.0
MIN_GAIN_M = 20.0
MIN_GRADE = 0.03
DROP_END_M = 10.0
FLAT_END_M = 800.0
MATCH_RADIUS_M = 150.0


def haversine(lat1, lng1, lat2, lng2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))


def detect(t: np.ndarray, distance: np.ndarray, altitude: np.ndarray) -> list[tuple[int, int]]:
    """Climbs as (start, end) index pairs into the original samples."""
    ok = ~np.isnan(distance) & ~np.isnan(altitude)
    if ok.sum() < 10:
        return []
    idx = np.nonzero(ok)[0]
    d, a = distance[ok], altitude[ok]
    keep = np.r_[True, np.diff(d) > 0]          # distance must increase
    idx, d, a = idx[keep], d[keep], a[keep]
    if len(d) < 10 or d[-1] - d[0] < MIN_LENGTH_M:
        return []
    grid = np.arange(d[0], d[-1], STEP_M)
    raw = np.interp(grid, d, a)
    k = max(1, int(SMOOTH_M / STEP_M))
    alt = np.convolve(np.pad(raw, (k // 2, k - 1 - k // 2), mode="edge"), np.ones(k) / k, mode="valid")

    climbs = []
    i, n = 0, len(alt)
    while i < n - 1:
        if alt[i + 1] <= alt[i]:
            i += 1
            continue
        start, top, j = i, i, i + 1
        while j < n:
            if alt[j] > alt[top]:
                top = j
            elif alt[top] - alt[j] >= DROP_END_M or (j - top) * STEP_M >= FLAT_END_M:
                break
            j += 1
        # start at the lowest point before the top
        start = start + int(np.argmin(alt[start:top + 1]))
        # smoothing smears the ends by half a window: snap to the raw low point and summit nearby
        lo, hi = max(0, start - k), min(top, start + k + 1)
        if hi > lo:
            seg = raw[lo:hi]
            start = lo + len(seg) - 1 - int(np.argmin(seg[::-1]))   # last low point (flat run-ups)
        lo, hi = max(start + 1, top - k), min(n, top + k + 1)
        if hi > lo:
            top = lo + int(np.argmax(raw[lo:hi]))
        if top <= start:
            i += 1
            continue
        length = (top - start) * STEP_M
        gain = raw[top] - raw[start]
        if length >= MIN_LENGTH_M and gain >= MIN_GAIN_M and gain / length >= MIN_GRADE:
            climbs.append((start, top))
        i = max(top, i + 1)

    # back to sample indices
    out = []
    for s, e in climbs:
        si = idx[min(np.searchsorted(d, grid[s]), len(idx) - 1)]
        ei = idx[min(np.searchsorted(d, grid[e]), len(idx) - 1)]
        if ei > si:
            out.append((int(si), int(ei)))
    return out


def climb_stats(streams: dict[str, np.ndarray], s: int, e: int, weight: float | None) -> dict:
    t = streams["time"].astype(np.float64)
    d = streams["distance"].astype(np.float64)
    a = streams["altitude"].astype(np.float64)
    length = float(d[e] - d[s])
    gain = float(a[e] - a[s])
    dur = float(t[e] - t[s])
    # steepest 100 m
    seg_d, seg_a = d[s:e + 1], a[s:e + 1]
    max_grade = None
    if length >= 100:
        g = np.arange(seg_d[0], seg_d[-1], 10.0)
        alt = np.interp(g, seg_d, seg_a)
        if len(alt) > 10:
            max_grade = float(np.max((alt[10:] - alt[:-10]) / 100.0))
    out = {"start_s": int(t[s] - t[0]), "end_s": int(t[e] - t[0]), "start_dist_m": float(d[s]),
           "length_m": length, "gain_m": gain, "avg_grade": gain / length if length else None,
           "max_grade": max_grade, "duration_s": dur, "vam": gain / dur * 3600 if dur > 0 else None,
           "top_alt_m": float(a[e]), "avg_watts": None, "avg_hr": None, "wkg": None,
           "start_lat": None, "start_lng": None, "end_lat": None, "end_lng": None}
    w = streams.get("watts")
    if w is not None:
        seg = w[s:e + 1].astype(np.float64)
        tt = t[s:e + 1]
        if np.nanmax(np.nan_to_num(seg)) > 0 and len(tt) > 1:
            # time-weighted: samples can be 1–5 s apart
            dt = np.diff(tt, append=tt[-1])
            dt = np.clip(dt, 0, 10)
            seg = np.nan_to_num(seg)
            if dt.sum() > 0:
                out["avg_watts"] = float((seg * dt).sum() / dt.sum())
                if weight:
                    out["wkg"] = out["avg_watts"] / weight
    hr = streams.get("heartrate")
    if hr is not None:
        seg = hr[s:e + 1].astype(np.float64)
        seg = seg[(seg > 30) & (seg < 230)]
        if seg.size:
            out["avg_hr"] = float(seg.mean())
    ll = streams.get("latlng")
    if ll is not None and len(ll) > e:
        out["start_lat"], out["start_lng"] = float(ll[s, 0]), float(ll[s, 1])
        out["end_lat"], out["end_lng"] = float(ll[e, 0]), float(ll[e, 1])
    return out


def ride_climbs(streams: dict[str, np.ndarray], weight: float | None) -> list[dict]:
    if not all(k in streams for k in ("time", "distance", "altitude")):
        return []
    t = streams["time"].astype(np.float64)
    pairs = detect(t, streams["distance"].astype(np.float64), streams["altitude"].astype(np.float64))
    return [climb_stats(streams, s, e, weight) for s, e in pairs]


COLUMNS = ("start_s", "end_s", "start_dist_m", "length_m", "gain_m", "avg_grade", "max_grade", "duration_s", "vam",
           "top_alt_m", "avg_watts", "avg_hr", "wkg", "start_lat", "start_lng", "end_lat", "end_lng")


def store_climbs(conn: sqlite3.Connection, activity_id: int, climbs: list[dict]) -> None:
    conn.execute("DELETE FROM climbs WHERE activity_id = ?", (activity_id,))
    conn.executemany(
        f"INSERT INTO climbs (activity_id, seq, {', '.join(COLUMNS)}) VALUES (?, ?, {', '.join('?' * len(COLUMNS))})",
        [(activity_id, i + 1, *(c[k] for k in COLUMNS)) for i, c in enumerate(climbs)])


def passes(conn: sqlite3.Connection, climb: sqlite3.Row | dict) -> list[dict]:
    """All passes over the same climb (start and top within MATCH_RADIUS_M, similar length), fastest first."""
    if climb["start_lat"] is None:
        return []
    dlat = MATCH_RADIUS_M / 111000
    dlng = dlat / max(0.2, math.cos(math.radians(climb["start_lat"])))
    rows = conn.execute(
        """SELECT c.*, a.name, a.start_date_local, a.category FROM climbs c JOIN activities a ON a.id = c.activity_id
           WHERE c.start_lat BETWEEN ? AND ? AND c.start_lng BETWEEN ? AND ?
             AND c.end_lat BETWEEN ? AND ? AND c.end_lng BETWEEN ? AND ?""",
        (climb["start_lat"] - dlat, climb["start_lat"] + dlat, climb["start_lng"] - dlng, climb["start_lng"] + dlng,
         climb["end_lat"] - dlat, climb["end_lat"] + dlat, climb["end_lng"] - dlng, climb["end_lng"] + dlng)).fetchall()
    out = []
    for r in rows:
        if abs(r["length_m"] - climb["length_m"]) > 0.15 * climb["length_m"]:
            continue
        if haversine(r["start_lat"], r["start_lng"], climb["start_lat"], climb["start_lng"]) > MATCH_RADIUS_M:
            continue
        if haversine(r["end_lat"], r["end_lng"], climb["end_lat"], climb["end_lng"]) > MATCH_RADIUS_M:
            continue
        out.append(dict(r))
    out.sort(key=lambda r: r["duration_s"])
    return out
