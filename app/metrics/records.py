"""Personal records over all rides (or a period / category)."""

from __future__ import annotations

import sqlite3

RECORD_DURATIONS = (5, 60, 300, 1200, 3600)


def _filters(since: str | None, until: str | None, category: str | None) -> tuple[str, list]:
    where, args = [], []
    if since:
        where.append("a.start_date_local >= ?")
        args.append(since)
    if until:
        where.append("a.start_date_local < ?")
        args.append(until)
    if category:
        where.append("a.category = ?")
        args.append(category)
    return (" AND ".join(where) or "1"), args


def _best(conn, sql_value: str, where: str, args: list, join: str = "") -> dict | None:
    r = conn.execute(
        f"""SELECT a.id, a.name, a.start_date_local, a.category, {sql_value} AS value
            FROM activities a {join} WHERE {where} AND {sql_value} IS NOT NULL
            ORDER BY value DESC LIMIT 1""", args).fetchone()
    return dict(r) if r else None


def records(conn: sqlite3.Connection, since: str | None = None, until: str | None = None,
            category: str | None = None) -> dict:
    where, args = _filters(since, until, category)
    m = "LEFT JOIN activity_metrics m ON m.activity_id = a.id"
    out = {
        "longest_distance_m": _best(conn, "a.distance_m", where, args),
        "longest_moving_time_s": _best(conn, "a.moving_time_s", where, args),
        "most_elevation_m": _best(conn, "a.elevation_gain_m", where, args),
        "highest_np": _best(conn, "m.np", f"{where} AND m.active_s >= 1200", args, m),
        "highest_tss": _best(conn, "m.tss", where, args, m),
        "most_work_kj": _best(conn, "m.work_kj", where, args, m),
        "max_hr": _best(conn, "m.max_hr_filtered", where, args, m),
        "power": {},
    }
    for d in RECORD_DURATIONS:
        out["power"][d] = _best(conn, "pc.watts", f"{where} AND pc.duration_s = {int(d)}", args,
                                "JOIN power_curve pc ON pc.activity_id = a.id")
    return out


def power_curve(conn: sqlite3.Connection, since: str | None = None, until: str | None = None,
                category: str | None = None) -> list[dict]:
    """Best power per duration over the selection, with the ride it came from."""
    where, args = _filters(since, until, category)
    rows = conn.execute(
        f"""SELECT pc.duration_s, pc.watts, a.id, a.name, a.start_date_local
            FROM power_curve pc JOIN activities a ON a.id = pc.activity_id
            WHERE {where} AND pc.watts = (
                SELECT MAX(pc2.watts) FROM power_curve pc2 JOIN activities a2 ON a2.id = pc2.activity_id
                WHERE pc2.duration_s = pc.duration_s AND {where.replace('a.', 'a2.')})
            GROUP BY pc.duration_s ORDER BY pc.duration_s""", args + args).fetchall()
    return [dict(r) for r in rows]
