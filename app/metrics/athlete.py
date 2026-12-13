"""Athlete values (FTP, HR, weight) in effect on a given date.

`athlete_settings` holds dated rows; a row may fill in only some fields. For a ride on date D,
each field takes the latest non-empty value from rows effective on or before D. Rides before
the first row use the earliest known value, so old rides still get a TSS.
"""

from __future__ import annotations

import sqlite3
from bisect import bisect_right
from dataclasses import dataclass

FIELDS = ("ftp", "max_hr", "lthr", "rest_hr", "weight", "hr_zone_model")


@dataclass(frozen=True)
class AthleteValues:
    settings_id: int | None = None
    ftp: float | None = None
    max_hr: float | None = None
    lthr: float | None = None
    rest_hr: float | None = None
    weight: float | None = None
    hr_zone_model: str | None = None


class SettingsResolver:
    def __init__(self, conn: sqlite3.Connection):
        rows = [dict(r) for r in conn.execute("SELECT * FROM athlete_settings ORDER BY effective_from, id")]
        profile = conn.execute("SELECT weight FROM athlete WHERE weight IS NOT NULL LIMIT 1").fetchone()
        self.profile_weight = profile[0] if profile else None
        self.dates = [r["effective_from"] for r in rows]
        # Per field: list of (date, value) where the field is set.
        self.series = {f: [(r["effective_from"], r[f], r["id"]) for r in rows if r[f] is not None] for f in FIELDS}
        self.rows = rows

    def at(self, day: str) -> AthleteValues:
        """`day` as YYYY-MM-DD (local date of the ride)."""
        values, settings_id = {}, None
        for f, pts in self.series.items():
            if not pts:
                values[f] = None
                continue
            i = bisect_right([p[0] for p in pts], day) - 1
            values[f] = pts[max(i, 0)][1]  # before the first row: earliest value
        i = bisect_right(self.dates, day) - 1
        if self.rows:
            settings_id = self.rows[max(i, 0)]["id"]
        if values["weight"] is None:
            values["weight"] = self.profile_weight
        return AthleteValues(settings_id=settings_id, **values)
