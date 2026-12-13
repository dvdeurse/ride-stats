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
                category: str | None = None, per_kg: bool = False) -> list[dict]:
    """Best power per duration over the selection, with the ride it came from.

    per_kg: best W/kg instead, each ride divided by the weight that applied on its date.
    """
    where, args = _filters(since, until, category)
    if not per_kg:
        rows = conn.execute(
            f"""SELECT duration_s, watts, id, name, start_date_local FROM (
                    SELECT pc.duration_s, pc.watts, a.id, a.name, a.start_date_local,
                           ROW_NUMBER() OVER (PARTITION BY pc.duration_s ORDER BY pc.watts DESC, a.start_ts) AS rn
                    FROM power_curve pc JOIN activities a ON a.id = pc.activity_id WHERE {where})
                WHERE rn = 1 ORDER BY duration_s""", args).fetchall()
        return [dict(r) for r in rows]

    from app.metrics.athlete import SettingsResolver
    resolver = SettingsResolver(conn)
    best: dict[int, dict] = {}
    weights: dict[str, float | None] = {}
    for r in conn.execute(
            f"""SELECT pc.duration_s, pc.watts, a.id, a.name, a.start_date_local
                FROM power_curve pc JOIN activities a ON a.id = pc.activity_id WHERE {where}""", args):
        day = r["start_date_local"][:10]
        if day not in weights:
            weights[day] = resolver.at(day).weight
        w = weights[day]
        if not w:
            continue
        wkg = r["watts"] / w
        cur = best.get(r["duration_s"])
        if cur is None or wkg > cur["wkg"]:
            best[r["duration_s"]] = {**dict(r), "wkg": wkg, "weight": w}
    return [best[d] for d in sorted(best)]
