"""Training load: CTL (fitness, 42 d), ATL (fatigue, 7 d), TSB (form)."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

CTL_DAYS = 42
ATL_DAYS = 7


def compute_load(daily_tss: dict[str, float], until: date | None = None) -> list[tuple[str, float, float, float, float]]:
    """[(date, tss, ctl, atl, tsb)] from the first day with TSS until `until` (default: today).

    CTL/ATL are exponentially weighted averages: X_today = X_yesterday + (TSS_today − X_yesterday) / days.
    TSB (form) of a day = CTL − ATL of the day before, i.e. how fresh you start that day.
    """
    if not daily_tss:
        return []
    start = date.fromisoformat(min(daily_tss))
    end = max(until or date.today(), date.fromisoformat(max(daily_tss)))
    out, ctl, atl = [], 0.0, 0.0
    d = start
    while d <= end:
        key = d.isoformat()
        tss = daily_tss.get(key, 0.0)
        tsb = ctl - atl
        ctl += (tss - ctl) / CTL_DAYS
        atl += (tss - atl) / ATL_DAYS
        out.append((key, tss, ctl, atl, tsb))
        d += timedelta(days=1)
    return out


def rebuild_daily_load(conn: sqlite3.Connection) -> int:
    rows = conn.execute(
        """SELECT substr(a.start_date_local, 1, 10) AS day, SUM(m.tss) AS tss
           FROM activities a JOIN activity_metrics m ON m.activity_id = a.id
           WHERE m.tss IS NOT NULL GROUP BY day"""
    ).fetchall()
    series = compute_load({r["day"]: r["tss"] for r in rows})
    with conn:
        conn.execute("DELETE FROM daily_load")
        conn.executemany("INSERT INTO daily_load (date, tss, ctl, atl, tsb) VALUES (?, ?, ?, ?, ?)", series)
    return len(series)
