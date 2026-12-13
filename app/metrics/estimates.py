"""Estimates of FTP / CP / W', max HR and LTHR from the rides, with history.

Power (90-day window before each date):
- CP model: work = CP · t + W' fitted on the best efforts of 3–20 min → CP (≈ FTP) and W'.
- Check: 95 % of the best 20 min.
- eFTP = CP when the fit is usable, otherwise 95 % of the best 20 min.
- Confidence: how close the window's 5 and 20 min bests are to the best of the past year
  (no all-out efforts in the window = the estimate is probably too low).

Heart rate:
- Max HR (2 years): the second-highest ride maximum, so a value seen on only one ride
  (often a strap artifact) does not count.
- LTHR (90 days): 95 % of the best 20 min HR, or the best 60 min HR if that is higher.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

WINDOW_DAYS = 90
YEAR_DAYS = 365
MAX_HR_DAYS = 730
CP_DURATIONS = (180, 300, 480, 600, 900, 1200)
HISTORY_STEP_DAYS = 7
CHANGE_THRESHOLD = 0.03   # suggest / store a new value when it differs this much
KINDS_FOR_SETTINGS = {"eftp": "ftp", "lthr": "lthr", "max_hr": "max_hr"}


@dataclass
class _Table:
    """Per-ride values on a date axis: rows = rides (sorted by date), cols = durations."""
    days: np.ndarray          # ordinal day per ride
    rides: list[dict]
    durations: list[int]
    values: np.ndarray        # rides × durations, NaN = missing

    def window(self, end: date, days: int) -> tuple[int, int]:
        hi = int(np.searchsorted(self.days, end.toordinal(), side="right"))
        lo = int(np.searchsorted(self.days, end.toordinal() - days + 1, side="left"))
        return lo, hi

    def best(self, lo: int, hi: int, duration: int) -> tuple[float, dict] | None:
        if hi <= lo or duration not in self.durations:
            return None
        col = self.values[lo:hi, self.durations.index(duration)]
        if np.all(np.isnan(col)):
            return None
        i = int(np.nanargmax(col))
        return float(col[i]), self.rides[lo + i]


def _table(conn: sqlite3.Connection, table: str, column: str) -> _Table:
    rows = conn.execute(
        f"""SELECT a.id, a.name, substr(a.start_date_local, 1, 10) AS day, c.duration_s, c.{column} AS v
            FROM {table} c JOIN activities a ON a.id = c.activity_id ORDER BY a.start_ts""").fetchall()
    order: dict[int, int] = {}
    rides, days = [], []
    durations = sorted({r["duration_s"] for r in rows})
    for r in rows:
        if r["id"] not in order:
            order[r["id"]] = len(rides)
            rides.append({"id": r["id"], "name": r["name"], "date": r["day"]})
            days.append(date.fromisoformat(r["day"]).toordinal())
    values = np.full((len(rides), len(durations)), np.nan)
    col = {d: i for i, d in enumerate(durations)}
    for r in rows:
        values[order[r["id"]], col[r["duration_s"]]] = r["v"]
    return _Table(np.array(days, dtype=np.int64), rides, durations, values)


def fit_cp(points: list[tuple[int, float]]) -> dict | None:
    """Least squares on work = CP·t + W'. points = [(seconds, watts)]. Needs short and long efforts."""
    if len(points) < 3 or min(t for t, _ in points) > 300 or max(t for t, _ in points) < 900:
        return None
    t = np.array([p[0] for p in points], dtype=float)
    work = np.array([p[0] * p[1] for p in points], dtype=float)
    cp, w_prime = np.polyfit(t, work, 1)
    pred = cp * t + w_prime
    ss_res = float(np.sum((work - pred) ** 2))
    ss_tot = float(np.sum((work - work.mean()) ** 2)) or 1.0
    r2 = 1 - ss_res / ss_tot
    if cp <= 0 or not (2000 <= w_prime <= 60000):
        return None
    return {"cp": float(cp), "w_prime": float(w_prime), "r2": r2}


def power_estimate(tbl: _Table, day: date) -> dict | None:
    lo, hi = tbl.window(day, WINDOW_DAYS)
    if hi <= lo:
        return None
    bests = {d: tbl.best(lo, hi, d) for d in CP_DURATIONS}
    efforts = [{"duration_s": d, "watts": b[0], "ride": b[1]} for d, b in bests.items() if b]
    fit = fit_cp([(e["duration_s"], e["watts"]) for e in efforts])
    best20 = bests.get(1200)
    ftp20 = 0.95 * best20[0] if best20 else None
    if fit is None and ftp20 is None:
        return None
    eftp = fit["cp"] if fit else ftp20
    # A CP far above the 20-min value means the short efforts were maximal but the long ones weren't.
    if fit and ftp20 and fit["cp"] > ftp20 * 1.08:
        eftp = ftp20 * 1.08
    # Were the efforts in the window close to all-out? Compare with the best of the past year.
    ylo, _ = tbl.window(day, YEAR_DAYS)
    ratios = []
    for d in (300, 1200):
        w, y = bests.get(d), tbl.best(ylo, hi, d)
        if w and y:
            ratios.append(w[0] / y[0])
    ratio = min(ratios) if ratios else 0
    if fit and fit["r2"] >= 0.98 and ratio >= 0.95:
        confidence, reason = "high", "Hard 5 and 20 min efforts in the last 90 days"
    elif ratio >= 0.88:
        confidence, reason = "medium", "Your 90-day bests are a bit below your best of the past year"
    else:
        confidence = "low"
        reason = ("No all-out efforts in the last 90 days: the estimate is probably too low"
                  if ratios else "Too few long efforts with power in the last 90 days")
    return {"eftp": eftp, "cp": fit["cp"] if fit else None, "w_prime": fit["w_prime"] if fit else None,
            "ftp_20min": ftp20, "r2": fit["r2"] if fit else None, "confidence": confidence, "reason": reason,
            "efforts": efforts}


def max_hr_estimate(per_ride: list[tuple[int, dict, float]], day: date) -> dict | None:
    """per_ride: [(ordinal day, ride, max hr)] sorted by day."""
    end, start = day.toordinal(), day.toordinal() - MAX_HR_DAYS + 1
    vals = sorted(((v, r) for d, r, v in per_ride if start <= d <= end), key=lambda x: -x[0])
    if len(vals) < 5:
        return None
    top, second = vals[0], vals[1]
    if top[0] - second[0] <= 3:
        confidence, reason = "high", "Reached on several rides"
    else:
        confidence = "medium"
        reason = f"{top[0]:.0f} bpm on “{top[1]['name']}” ({top[1]['date']}) was seen only once and is ignored"
    return {"max_hr": second[0], "confidence": confidence, "reason": reason,
            "rides": [{"bpm": v, "ride": r} for v, r in vals[:3]]}


def lthr_estimate(tbl: _Table, day: date, max_hr: float | None) -> dict | None:
    lo, hi = tbl.window(day, WINDOW_DAYS)
    b20, b60 = tbl.best(lo, hi, 1200), tbl.best(lo, hi, 3600)
    if not b20:
        return None
    from_20 = 0.95 * b20[0]
    lthr = max(from_20, b60[0]) if b60 else from_20
    lthr = min(lthr, b20[0])
    hard = max_hr and b20[0] >= 0.88 * max_hr
    if hard and b60 and abs(b60[0] - from_20) <= 4:
        confidence, reason = "high", "Hard 20 and 60 min efforts agree"
    elif hard:
        confidence, reason = "medium", "Based on a hard 20 min effort"
    else:
        confidence, reason = "low", "No hard 20 min effort in the last 90 days"
    basis = [{"duration_s": 1200, "bpm": b20[0], "ride": b20[1]}]
    if b60:
        basis.append({"duration_s": 3600, "bpm": b60[0], "ride": b60[1]})
    return {"lthr": lthr, "confidence": confidence, "reason": reason, "efforts": basis}


def _dates(first: date, last: date) -> list[date]:
    out, d = [], first + timedelta(days=(6 - first.weekday()))  # Sundays
    while d < last:
        out.append(d)
        d += timedelta(days=HISTORY_STEP_DAYS)
    out.append(last)
    return out


def rebuild_estimates(conn: sqlite3.Connection, today: date | None = None) -> int:
    """Recompute the full estimate history (weekly + today)."""
    today = today or date.today()
    power = _table(conn, "power_curve", "watts")
    hr = _table(conn, "hr_curve", "bpm")
    per_ride_max = [(date.fromisoformat(r["day"]).toordinal(), {"id": r["id"], "name": r["name"], "date": r["day"]}, r["v"])
                    for r in conn.execute(
                        """SELECT a.id, a.name, substr(a.start_date_local, 1, 10) AS day, m.max_hr_filtered AS v
                           FROM activities a JOIN activity_metrics m ON m.activity_id = a.id
                           WHERE m.max_hr_filtered IS NOT NULL ORDER BY a.start_ts""")]
    first_days = [t.days[0] for t in (power, hr) if len(t.days)] + ([per_ride_max[0][0]] if per_ride_max else [])
    rows = []
    if first_days:
        for day in _dates(date.fromordinal(min(first_days)), today):
            ds = day.isoformat()
            p = power_estimate(power, day) if len(power.days) else None
            if p:
                basis = json.dumps({"reason": p["reason"], "efforts": p["efforts"], "r2": p["r2"]})
                rows.append((ds, "eftp", p["eftp"], p["confidence"], basis))
                if p["cp"]:
                    rows.append((ds, "cp", p["cp"], p["confidence"], None))
                    rows.append((ds, "w_prime", p["w_prime"], p["confidence"], None))
                if p["ftp_20min"]:
                    rows.append((ds, "ftp_20min", p["ftp_20min"], p["confidence"], None))
            mh = max_hr_estimate(per_ride_max, day)
            if mh:
                rows.append((ds, "max_hr", mh["max_hr"], mh["confidence"],
                             json.dumps({"reason": mh["reason"], "rides": mh["rides"]})))
            lt = lthr_estimate(hr, day, mh["max_hr"] if mh else None) if len(hr.days) else None
            if lt:
                rows.append((ds, "lthr", lt["lthr"], lt["confidence"],
                             json.dumps({"reason": lt["reason"], "efforts": lt["efforts"]})))
    with conn:
        conn.execute("DELETE FROM estimates")
        conn.executemany("INSERT INTO estimates (date, kind, value, confidence, basis_json) VALUES (?, ?, ?, ?, ?)", rows)
    return len(rows)


# ---------------------------------------------------------------- reading

def current(conn: sqlite3.Connection) -> dict:
    """Latest estimate per kind, plus suggestions to update the training settings."""
    from app.metrics.athlete import SettingsResolver

    out: dict = {}
    for r in conn.execute(
            """SELECT e.* FROM estimates e
               JOIN (SELECT kind, MAX(date) AS d FROM estimates GROUP BY kind) l ON l.kind = e.kind AND l.d = e.date"""):
        out[r["kind"]] = {"date": r["date"], "value": r["value"], "confidence": r["confidence"],
                          **(json.loads(r["basis_json"]) if r["basis_json"] else {})}
    today = date.today().isoformat()
    has_rows = conn.execute("SELECT 1 FROM athlete_settings LIMIT 1").fetchone() is not None
    settings = SettingsResolver(conn).at(today) if has_rows else None
    suggestions = []
    for kind, field in KINDS_FOR_SETTINGS.items():
        est = out.get(kind)
        if not est or est["confidence"] == "low":
            continue
        value = round(est["value"])
        now = getattr(settings, field) if settings else None
        if now is None or abs(value - now) / now >= CHANGE_THRESHOLD:
            suggestions.append({"field": field, "kind": kind, "value": value, "current": now})
    out["suggestions"] = suggestions
    return out


def history(conn: sqlite3.Connection) -> dict:
    series: dict[str, list] = {}
    for r in conn.execute("SELECT date, kind, value, confidence FROM estimates ORDER BY date"):
        series.setdefault(r["kind"], []).append([r["date"], round(r["value"], 1), r["confidence"]])
    settings = [dict(r) for r in conn.execute(
        "SELECT effective_from, ftp, lthr, max_hr, source FROM athlete_settings ORDER BY effective_from")]
    return {"series": series, "settings": settings}


def apply_history(conn: sqlite3.Connection) -> int:
    """Fill in FTP / LTHR / max HR for the past from the estimate history.

    Only before the first value you entered yourself for that field; earlier estimate rows are replaced.
    A new row is written whenever the estimate moved at least CHANGE_THRESHOLD; low-confidence weeks are skipped.
    """
    manual_first = {}
    for field in KINDS_FOR_SETTINGS.values():
        r = conn.execute(f"SELECT MIN(effective_from) FROM athlete_settings WHERE {field} IS NOT NULL "
                         "AND COALESCE(source, 'manual') != 'estimate'").fetchone()
        manual_first[field] = r[0]
    changes: dict[str, dict[str, float]] = {}
    for kind, field in KINDS_FOR_SETTINGS.items():
        last = None
        for r in conn.execute("SELECT date, value FROM estimates WHERE kind = ? AND confidence != 'low' ORDER BY date", (kind,)):
            if manual_first[field] and r["date"] >= manual_first[field]:
                break
            if last is None or abs(r["value"] - last) / last >= CHANGE_THRESHOLD:
                changes.setdefault(r["date"], {})[field] = round(r["value"])
                last = r["value"]
    with conn:
        conn.execute("DELETE FROM athlete_settings WHERE source = 'estimate'")
        n = 0
        for day in sorted(changes):
            vals = changes[day]
            cur = conn.execute(
                "INSERT INTO athlete_settings (effective_from, ftp, lthr, max_hr, source) VALUES (?, ?, ?, ?, 'estimate') "
                "ON CONFLICT (effective_from) DO NOTHING",
                (day, vals.get("ftp"), vals.get("lthr"), vals.get("max_hr")))
            n += cur.rowcount
    return n
