"""Data for the Year & Month page: totals, comparison, cumulative progress, zones and goals."""

from __future__ import annotations

import calendar
import json
import sqlite3
from collections import Counter
from datetime import date, timedelta

from app.api.overview import totals
from app.metrics import heartrate as hrm
from app.metrics import power as pw
from app.metrics.records import power_curve

CUMULATIVE_METRICS = {
    "distance_km": "COALESCE(a.distance_m, 0) / 1000.0",
    "hours": "COALESCE(a.moving_time_s, 0) / 3600.0",
    "elevation_m": "COALESCE(a.elevation_gain_m, 0)",
    "tss": "COALESCE(m.tss, 0)",
}
GOAL_METRICS = ("distance_km", "hours", "elevation_m")
MAX_COMPARE_YEARS = 6


def bounds(year: int, month: int | None) -> tuple[date, date]:
    """[first day, day after the last day] of the period."""
    if month:
        first = date(year, month, 1)
        return first, first + timedelta(days=calendar.monthrange(year, month)[1])
    return date(year, 1, 1), date(year + 1, 1, 1)


def _shift_year(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + years, day=28)


def years_with_rides(conn: sqlite3.Connection) -> list[int]:
    return [int(r[0]) for r in conn.execute(
        "SELECT DISTINCT substr(start_date_local, 1, 4) FROM activities ORDER BY 1 DESC")]


def _with_averages(t: dict, days: int) -> dict:
    tot = t["total"]
    n = tot["rides"]
    tot["avg_distance_m"] = tot["distance_m"] / n if n else None
    tot["avg_speed_kmh"] = tot["distance_m"] / tot["moving_time_s"] * 3.6 if tot["moving_time_s"] else None
    tot["per_week_km"] = tot["distance_m"] / 1000 / (days / 7) if days else None
    tot["per_week_hours"] = tot["moving_time_s"] / 3600 / (days / 7) if days else None
    return t


def _active_days(conn: sqlite3.Connection, since: date, until: date) -> int:
    return conn.execute(
        "SELECT COUNT(DISTINCT substr(start_date_local, 1, 10)) FROM activities WHERE start_date_local >= ? AND start_date_local < ?",
        (since.isoformat(), until.isoformat())).fetchone()[0]


def summary(conn: sqlite3.Connection, year: int, month: int | None, today: date | None = None) -> dict:
    today = today or date.today()
    first, end = bounds(year, month)
    # An ongoing period is compared "to date": same number of days last year.
    to_date = first <= today < end
    cut = today + timedelta(days=1) if to_date else end
    days = (cut - first).days
    cur = _with_averages(totals(conn, first.isoformat(), cut.isoformat()), days)
    cur["total"]["active_days"] = _active_days(conn, first, cut)
    p_first, p_cut = _shift_year(first, -1), _shift_year(cut, -1)
    prev = _with_averages(totals(conn, p_first.isoformat(), p_cut.isoformat()), days)
    prev["total"]["active_days"] = _active_days(conn, p_first, p_cut)
    return {
        "year": year, "month": month, "since": first.isoformat(), "until": end.isoformat(),
        "to_date": to_date, "days": days, "current": cur, "previous": prev,
        "previous_label": f"{'same days of ' if to_date else ''}{calendar.month_name[month] + ' ' if month else ''}{year - 1}",
    }


def cumulative(conn: sqlite3.Connection, year: int, month: int | None, metric: str,
               today: date | None = None) -> dict:
    """Cumulative metric per day of the period, for the selected year and earlier years."""
    today = today or date.today()
    expr = CUMULATIVE_METRICS[metric]
    years = [y for y in years_with_rides(conn) if y <= year][: MAX_COMPARE_YEARS + 1]
    if year not in years:
        years.insert(0, year)
    out = []
    for y in years:
        first, end = bounds(y, month)
        n_days = (end - first).days
        daily = [0.0] * n_days
        for r in conn.execute(
                f"""SELECT substr(a.start_date_local, 1, 10) AS day, SUM({expr}) AS v
                    FROM activities a LEFT JOIN activity_metrics m ON m.activity_id = a.id
                    WHERE a.start_date_local >= ? AND a.start_date_local < ? GROUP BY day""",
                (first.isoformat(), end.isoformat())):
            daily[(date.fromisoformat(r["day"]) - first).days] += r["v"] or 0
        stop = (today - first).days + 1 if first <= today < end else n_days
        values, acc = [], 0.0
        for i, v in enumerate(daily):
            acc += v
            values.append(round(acc, 2) if i < stop else None)
        out.append({"year": y, "values": values, "total": round(acc, 2)})
    return {"metric": metric, "series": out}


def zones(conn: sqlite3.Connection, since: str, until: str) -> dict:
    """Seconds per power and HR zone summed over the rides of the period."""
    res = {}
    for col, names_by_len in (("power_zone_s_json", {7: pw.POWER_ZONE_NAMES}),
                              ("hr_zone_s_json", {7: hrm.FRIEL_NAMES, 5: hrm.MAXHR_NAMES})):
        arrays = [json.loads(r[0]) for r in conn.execute(
            f"""SELECT m.{col} FROM activity_metrics m JOIN activities a ON a.id = m.activity_id
                WHERE a.start_date_local >= ? AND a.start_date_local < ? AND m.{col} IS NOT NULL""", (since, until))]
        if not arrays:
            continue
        n = Counter(len(a) for a in arrays).most_common(1)[0][0]  # the zone model used most
        sums = [0] * n
        for a in arrays:
            if len(a) == n:
                sums = [x + y for x, y in zip(sums, a)]
        res["power" if col.startswith("power") else "hr"] = [
            {"name": name, "seconds": s} for name, s in zip(names_by_len.get(n, [f"Z{i + 1}" for i in range(n)]), sums)]
    return res


def goals_for(conn: sqlite3.Connection, year: int, month: int | None, today: date | None = None) -> list[dict]:
    """Goals of the year and (if chosen) the month, with progress and an on-track verdict."""
    today = today or date.today()
    periods = [("year", str(year), None)]
    if month:
        periods.append(("month", f"{year}-{month:02d}", month))
    out = []
    for ptype, period, m in periods:
        first, end = bounds(year, m)
        t = totals(conn, first.isoformat(), end.isoformat())["total"]
        actual = {"distance_km": t["distance_m"] / 1000, "hours": t["moving_time_s"] / 3600, "elevation_m": t["elevation_m"]}
        total_days = (end - first).days
        elapsed = min(max((today - first).days + 1, 0), total_days)
        for g in conn.execute("SELECT * FROM goals WHERE period_type = ? AND period = ?", (ptype, period)):
            a = actual[g["metric"]]
            expected = g["target"] * elapsed / total_days
            projected = a / elapsed * total_days if elapsed else 0
            if a >= g["target"]:
                status = "done"
            elif elapsed >= total_days:
                status = "missed"
            elif elapsed == 0:
                status = "upcoming"
            else:
                status = "on_track" if a >= expected * 0.95 else "behind"
            out.append({**dict(g), "actual": a, "expected": expected, "projected": projected, "status": status,
                        "remaining_per_week": max(g["target"] - a, 0) / max((total_days - elapsed) / 7, 1 / 7)
                        if elapsed < total_days else None})
    return out


def period_page(conn: sqlite3.Connection, year: int, month: int | None, metric: str) -> dict:
    s = summary(conn, year, month)
    best = {r["duration_s"]: r["watts"] for r in power_curve(conn)}
    return {
        **s,
        "years": years_with_rides(conn),
        "cumulative": cumulative(conn, year, month, metric),
        "zones": zones(conn, s["since"], s["until"]),
        "power_curve": {"period": power_curve(conn, s["since"], s["until"]), "best_ever": best},
        "goals": goals_for(conn, year, month),
    }
