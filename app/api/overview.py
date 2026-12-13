"""Data for the Overview page."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from app.cycling import CATEGORIES


def totals(conn: sqlite3.Connection, since: str | None = None, until: str | None = None) -> dict:
    """Totals per category and overall for rides with since <= local date < until."""
    where, args = ["1"], []
    if since:
        where.append("a.start_date_local >= ?")
        args.append(since)
    if until:
        where.append("a.start_date_local < ?")
        args.append(until)
    rows = conn.execute(
        f"""SELECT a.category, COUNT(*) AS rides, COALESCE(SUM(a.distance_m), 0) AS distance_m,
                   COALESCE(SUM(a.moving_time_s), 0) AS moving_time_s,
                   COALESCE(SUM(a.elevation_gain_m), 0) AS elevation_m, COALESCE(SUM(m.work_kj), 0) AS work_kj,
                   COALESCE(SUM(m.tss), 0) AS tss
            FROM activities a LEFT JOIN activity_metrics m ON m.activity_id = a.id
            WHERE {' AND '.join(where)} GROUP BY a.category""", args).fetchall()
    by_cat = {r["category"]: dict(r) for r in rows}
    keys = ("rides", "distance_m", "moving_time_s", "elevation_m", "work_kj", "tss")
    total = {k: sum(r[k] for r in by_cat.values()) for k in keys}
    return {"total": total, "by_category": [by_cat[c] for c in CATEGORIES if c in by_cat]}


def per_bike(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT g.id, g.brand_name, g.model_name, g.ride_kind, COUNT(a.id) AS rides,
                  COALESCE(SUM(a.distance_m), 0) AS distance_m, MAX(a.start_date_local) AS last_ride
           FROM gear g JOIN activities a ON a.gear_id = g.id
           GROUP BY g.id ORDER BY distance_m DESC""")]


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def weekly(conn: sqlite3.Connection, weeks: int = 12, today: date | None = None) -> list[dict]:
    """TSS, hours and km per week (Monday–Sunday) for the last `weeks` weeks, oldest first."""
    today = today or date.today()
    first = week_start(today) - timedelta(weeks=weeks - 1)
    rows = conn.execute(
        """SELECT substr(a.start_date_local, 1, 10) AS day, COALESCE(m.tss, 0) AS tss,
                  COALESCE(a.moving_time_s, 0) AS s, COALESCE(a.distance_m, 0) AS m
           FROM activities a LEFT JOIN activity_metrics m ON m.activity_id = a.id
           WHERE a.start_date_local >= ?""", (first.isoformat(),)).fetchall()
    out = {(first + timedelta(weeks=i)).isoformat(): {"tss": 0.0, "hours": 0.0, "km": 0.0, "rides": 0}
           for i in range(weeks)}
    for r in rows:
        wk = week_start(date.fromisoformat(r["day"])).isoformat()
        if wk in out:
            o = out[wk]
            o["tss"] += r["tss"]
            o["hours"] += r["s"] / 3600
            o["km"] += r["m"] / 1000
            o["rides"] += 1
    return [{"week": k, **v} for k, v in out.items()]


def training_log(conn: sqlite3.Connection, weeks: int = 26, today: date | None = None) -> dict:
    """Rides per day for the calendar, from the Monday `weeks` weeks ago until today."""
    today = today or date.today()
    first = week_start(today) - timedelta(weeks=weeks - 1)
    days: dict[str, list] = {}
    for r in conn.execute(
            """SELECT a.id, a.name, a.category, substr(a.start_date_local, 1, 10) AS day,
                      a.distance_m, a.moving_time_s, m.tss
               FROM activities a LEFT JOIN activity_metrics m ON m.activity_id = a.id
               WHERE a.start_date_local >= ? ORDER BY a.start_ts""", (first.isoformat(),)):
        days.setdefault(r["day"], []).append(dict(r))
    return {"first": first.isoformat(), "today": today.isoformat(), "days": days}


def load_summary(conn: sqlite3.Connection) -> dict | None:
    rows = conn.execute("SELECT * FROM daily_load ORDER BY date DESC LIMIT 8").fetchall()
    if not rows:
        return None
    now, week_ago = rows[0], rows[-1]
    return {"date": now["date"], "ctl": now["ctl"], "atl": now["atl"], "tsb": now["ctl"] - now["atl"],
            "ramp": now["ctl"] - week_ago["ctl"]}
