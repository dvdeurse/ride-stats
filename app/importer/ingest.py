"""Single entry point for storing rides, used by upload, watched folder and archive import.

Duplicate policy (never two copies of the same ride):
  1. same file content (sha256 of the unzipped file), or
  2. same Strava id (archive), or
  3. overlapping in time: a rider can't do two rides at once. Two rides are the same when they
     start within 60 s of each other, or overlap for at least half of the shorter one.
The check and the insert happen under one process-wide lock, and unique indexes on
sha256 / strava_id back it up in the database.

Deleted rides leave a tombstone. Automatic imports (folder scan, archive) never bring a
deleted ride back; an explicit upload of it does (and removes the tombstone).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import Settings
from app.cycling import categorize
from app.importer import files
from app.importer.streams import save_streams

ingest_lock = threading.RLock()

SAME_START_S = 60
MIN_OVERLAP = 0.5
MAX_FILE_BYTES = 100 * 1024 * 1024


@dataclass
class RideMeta:
    sport_type: str
    source: str                          # archive / upload / folder
    name: str | None = None
    strava_id: int | None = None
    sha256: str | None = None
    source_file: str | None = None
    description: str | None = None
    private_note: str | None = None
    gear: str | None = None
    commute: bool = False
    numbers: dict = field(default_factory=dict)   # summary values that win over the file's (archive CSV)
    raw: dict = field(default_factory=dict)
    start: datetime | None = None                 # used when there is no file (manual rides)


@dataclass
class Match:
    id: int
    name: str | None
    start_ts: int
    reason: str

    def describe(self) -> str:
        when = datetime.fromtimestamp(self.start_ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return f"{self.reason}: “{self.name or 'Ride'}” ({when})"


def sha256(data: bytes) -> str:
    return hashlib.sha256(files.maybe_gunzip(data)).hexdigest()


def ride_span(meta: RideMeta, ride: files.ParsedRide | None) -> tuple[int, int]:
    if ride is not None:
        start = ride.start_time
        duration = int(ride.streams["time"][-1])
    elif meta.start is not None:
        start = meta.start
        duration = int(meta.numbers.get("elapsed_time_s") or meta.numbers.get("moving_time_s") or 0)
    else:
        raise files.FileParseError("No start time (no file and unreadable date)")
    s = int(start.timestamp())
    return s, s + max(duration, 1)


def _overlapping(table: str, conn: sqlite3.Connection, start: int, end: int,
                 exclude_id: int | None = None) -> list[sqlite3.Row]:
    """Rows in `table` that are the same ride by time (same start, or ≥ half overlap)."""
    hits = []
    rows = conn.execute(
        f"SELECT id, name, start_ts, end_ts FROM {table} WHERE start_ts < ? AND end_ts > ? OR ABS(start_ts - ?) <= ?",
        (end + SAME_START_S, start - SAME_START_S, start, SAME_START_S),
    )
    for r in rows:
        if r["id"] == exclude_id:
            continue
        overlap = min(end, r["end_ts"]) - max(start, r["start_ts"])
        shorter = max(1, min(end - start, r["end_ts"] - r["start_ts"]))
        if abs(r["start_ts"] - start) <= SAME_START_S or overlap >= MIN_OVERLAP * shorter:
            hits.append(r)
    return hits


def find_duplicate(conn: sqlite3.Connection, meta: RideMeta, start: int, end: int,
                   exclude_id: int | None = None) -> Match | None:
    """An existing ride that is the same as this one, if any."""
    for col, val, reason in (("file_sha256", meta.sha256, "Same file as"), ("strava_id", meta.strava_id, "Same ride as")):
        if val is not None:
            r = conn.execute(f"SELECT id, name, start_ts FROM activities WHERE {col} = ? AND id IS NOT ?",
                             (val, exclude_id)).fetchone()
            if r:
                return Match(r["id"], r["name"], r["start_ts"], reason)
    hits = _overlapping("activities", conn, start, end, exclude_id)
    return Match(hits[0]["id"], hits[0]["name"], hits[0]["start_ts"], "Overlaps with") if hits else None


def find_tombstones(conn: sqlite3.Connection, meta: RideMeta, start: int, end: int) -> list[sqlite3.Row]:
    hits = {}
    for col, val in (("file_sha256", meta.sha256), ("strava_id", meta.strava_id)):
        if val is not None:
            for r in conn.execute(f"SELECT * FROM deleted_rides WHERE {col} = ?", (val,)):
                hits[r["id"]] = r
    for r in _overlapping("deleted_rides", conn, start, end):
        hits.setdefault(r["id"], r)
    return list(hits.values())


# ---------------------------------------------------------------- insert / delete

def _local_time(start_utc: datetime, offset_s: int | None, tz_name: str) -> tuple[datetime, str]:
    if offset_s is not None:
        sign = "+" if offset_s >= 0 else "-"
        h, m = divmod(abs(offset_s) // 60, 60)
        return (start_utc + timedelta(seconds=offset_s)).replace(tzinfo=None), f"UTC{sign}{h:02d}:{m:02d}"
    return start_utc.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None), tz_name


def _int(v) -> int | None:
    return int(round(v)) if files.is_finite(v) else None


def insert_ride(conn: sqlite3.Connection, meta: RideMeta, ride: files.ParsedRide | None, tz_name: str,
                replace_id: int | None = None) -> int:
    """Store a ride (caller holds ingest_lock and has done the duplicate check). Returns its id."""
    file_summary = ride.summary() if ride else {}
    values = {}
    for key in set(file_summary) | set(meta.numbers):
        v = meta.numbers.get(key)
        values[key] = v if files.is_finite(v) else file_summary.get(key)
    fd, cd = file_summary.get("distance_m"), meta.numbers.get("distance_m")
    if fd and cd and not (0.5 < cd / fd < 2):  # unit mix-up in a CSV: trust the file
        values["distance_m"] = fd
    if ride and file_summary.get("kilojoules") is not None:
        values["kilojoules"] = file_summary["kilojoules"]
    power_ok = ride is None or ride.has_power  # never store estimated power for a file without a power meter

    start = ride.start_time if ride else meta.start
    start_ts, end_ts = ride_span(meta, ride)
    local, tz_label = _local_time(start, ride.utc_offset_s if ride else None, tz_name)
    trainer = bool(ride and files.is_indoor_file(ride))
    sub_sport = ride.sub_sport if ride else None
    offroad = "offroad" in (meta.raw.get("Tag") or "")
    category = categorize({
        "sport_type": meta.sport_type, "trainer": trainer, "sub_sport": sub_sport,
        "bike_kind": bike_kind(conn, meta.gear), "dirt_distance_m": values.get("dirt_distance_m"),
        "distance_m": values.get("distance_m"), "offroad_tag": offroad,
    })
    s_lat, s_lng, e_lat, e_lng = files.endpoints(ride.streams) if ride else (None,) * 4

    with conn:
        if meta.gear:
            conn.execute("INSERT OR IGNORE INTO gear (id) VALUES (?)", (meta.gear,))
        if replace_id is not None:
            conn.execute("DELETE FROM activities WHERE id = ?", (replace_id,))  # cascades
        cur = conn.execute(
            """INSERT INTO activities (
                id, name, sport_type, category, start_date, start_date_local, timezone, start_ts, end_ts,
                distance_m, moving_time_s, elapsed_time_s, elevation_gain_m, average_speed, max_speed,
                average_watts, weighted_average_watts, max_watts, kilojoules,
                average_heartrate, max_heartrate, average_cadence, average_temp,
                trainer, commute, gear_id, start_lat, start_lng, end_lat, end_lng,
                has_gps, has_power, has_heartrate, source, strava_id, file_sha256, source_file, raw_json,
                sub_sport, dirt_distance_m, offroad_tag, imported_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                      ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
            (
                replace_id, meta.name, meta.sport_type, category,
                start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), local.isoformat(), tz_label,
                start_ts, end_ts,
                values.get("distance_m"), _int(values.get("moving_time_s")), _int(values.get("elapsed_time_s")),
                values.get("elevation_gain_m"), values.get("average_speed"), values.get("max_speed"),
                values.get("average_watts") if power_ok else None,
                values.get("weighted_average_watts") if power_ok else None,
                values.get("max_watts") if power_ok else None,
                values.get("kilojoules"),
                values.get("average_heartrate"), values.get("max_heartrate"),
                values.get("average_cadence"), values.get("average_temp"),
                int(trainer), int(meta.commute), meta.gear, s_lat, s_lng, e_lat, e_lng,
                int(bool(ride and ride.has_gps)), int(bool(ride and ride.has_power)),
                int(bool(ride and ride.has_heartrate)),
                meta.source, meta.strava_id, meta.sha256, meta.source_file, json.dumps(meta.raw),
                sub_sport, values.get("dirt_distance_m"), int(offroad),
            ),
        )
        ride_id = cur.lastrowid
        conn.execute(
            "INSERT INTO activity_detail (activity_id, description, private_note, calories, device_name, laps_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (ride_id, meta.description, meta.private_note, values.get("calories"),
             ride.device_name if ride else None, json.dumps(ride.laps) if ride and ride.laps else None),
        )
        if ride:
            save_streams(conn, ride_id, ride.streams)
    return ride_id


def bike_kind(conn: sqlite3.Connection, gear: str | None) -> str:
    if not gear:
        return "auto"
    r = conn.execute("SELECT ride_kind FROM gear WHERE id = ?", (gear,)).fetchone()
    return r[0] if r else "auto"


def recategorize(conn: sqlite3.Connection, gear: str | None = None) -> int:
    """Recompute categories from stored facts (all rides, or one bike's). Returns rides changed."""
    rows = conn.execute(
        """SELECT a.id, a.category, a.sport_type, a.trainer, a.sub_sport, a.dirt_distance_m, a.distance_m,
                  a.offroad_tag, COALESCE(g.ride_kind, 'auto') AS bike_kind
           FROM activities a LEFT JOIN gear g ON g.id = a.gear_id
           WHERE ? IS NULL OR a.gear_id = ?""",
        (gear, gear),
    ).fetchall()
    changes = [(new, r["id"]) for r in rows if (new := categorize(dict(r))) != r["category"]]
    with conn:
        conn.executemany("UPDATE activities SET category = ?, updated_at = datetime('now') WHERE id = ?", changes)
    return len(changes)


def set_bike_kind(conn: sqlite3.Connection, gear: str, kind: str, settings: Settings) -> dict:
    """Change how a bike's rides are categorised. 'skip' deletes its rides (they stay out of imports)."""
    with ingest_lock:
        with conn:
            conn.execute("UPDATE gear SET ride_kind = ?, updated_at = datetime('now') WHERE id = ?", (kind, gear))
        if kind == "skip":
            ids = [r[0] for r in conn.execute("SELECT id FROM activities WHERE gear_id = ?", (gear,))]
            for ride_id in ids:
                delete_ride(conn, ride_id, settings)
            return {"deleted": len(ids)}
        return {"recategorized": recategorize(conn, gear)}


def link_strava(conn: sqlite3.Connection, ride_id: int, strava_id: int | None) -> None:
    """Attach (or remove) the Strava activity id of a ride."""
    with ingest_lock, conn:
        conn.execute("UPDATE activities SET strava_id = ?, updated_at = datetime('now') WHERE id = ?",
                     (strava_id, ride_id))


def enrich_from_archive(conn: sqlite3.Connection, ride_id: int, meta: RideMeta) -> bool:
    """An archive ride turned out to be a ride we already have (e.g. an uploaded FIT file).

    Keep our ride and its data, but take over what only the archive knows: the Strava id
    (for the link), the bike, unpaved distance, commute flag and description. True if anything changed.
    """
    r = conn.execute("SELECT strava_id, gear_id, dirt_distance_m FROM activities WHERE id = ?", (ride_id,)).fetchone()
    if r is None or (r["strava_id"] is not None and r["strava_id"] != meta.strava_id):
        return False
    if r["strava_id"] == meta.strava_id and r["gear_id"] == meta.gear:
        return False
    with conn:
        if meta.gear:
            conn.execute("INSERT OR IGNORE INTO gear (id) VALUES (?)", (meta.gear,))
        conn.execute(
            """UPDATE activities SET strava_id = ?, gear_id = COALESCE(gear_id, ?),
                   dirt_distance_m = COALESCE(dirt_distance_m, ?), offroad_tag = MAX(offroad_tag, ?),
                   commute = MAX(commute, ?), updated_at = datetime('now') WHERE id = ?""",
            (meta.strava_id, meta.gear, meta.numbers.get("dirt_distance_m"),
             int("offroad" in (meta.raw.get("Tag") or "")), int(meta.commute), ride_id),
        )
        if meta.description:
            conn.execute("UPDATE activity_detail SET description = COALESCE(description, ?) WHERE activity_id = ?",
                         (meta.description, ride_id))
    recategorize_one(conn, ride_id)
    return True


def recategorize_one(conn: sqlite3.Connection, ride_id: int) -> None:
    r = conn.execute(
        """SELECT a.category, a.sport_type, a.trainer, a.sub_sport, a.dirt_distance_m, a.distance_m, a.offroad_tag,
                  COALESCE(g.ride_kind, 'auto') AS bike_kind
           FROM activities a LEFT JOIN gear g ON g.id = a.gear_id WHERE a.id = ?""", (ride_id,)).fetchone()
    if r and (new := categorize(dict(r))) != r["category"]:
        with conn:
            conn.execute("UPDATE activities SET category = ? WHERE id = ?", (new, ride_id))


def delete_ride(conn: sqlite3.Connection, ride_id: int, settings: Settings) -> bool:
    """Delete a ride and remember it, so automatic imports don't bring it back."""
    with ingest_lock:
        r = conn.execute("SELECT * FROM activities WHERE id = ?", (ride_id,)).fetchone()
        if r is None:
            return False
        with conn:
            conn.execute(
                "INSERT INTO deleted_rides (strava_id, file_sha256, start_ts, end_ts, name) VALUES (?, ?, ?, ?, ?)",
                (r["strava_id"], r["file_sha256"], r["start_ts"], r["end_ts"], r["name"]),
            )
            conn.execute("DELETE FROM activities WHERE id = ?", (ride_id,))
        if r["source"] == "upload" and r["source_file"]:
            copy = Path(r["source_file"])
            if copy.is_relative_to(settings.files_dir):
                copy.unlink(missing_ok=True)
        return True


# ---------------------------------------------------------------- single files (upload / folder)

RIDE_FILE_RE = re.compile(r"\.(fit|gpx|tcx)(\.gz)?$", re.IGNORECASE)


def ride_name(filename: str, ride: files.ParsedRide, local: datetime) -> str:
    stem = RIDE_FILE_RE.sub("", Path(filename).name)
    stem = re.sub(r"[_]+", " ", stem).strip()
    # Meaningless names (ids, hashes, dates) → "Morning Ride" style, by local start hour.
    if not stem or re.fullmatch(r"[\d\s\-:.T]+|[0-9a-f]{16,}", stem, re.IGNORECASE):
        h = local.hour
        part = "Morning" if 5 <= h < 12 else "Afternoon" if 12 <= h < 17 else "Evening" if 17 <= h < 22 else "Night"
        kind = "Virtual Ride" if not ride.has_gps else "Ride"
        return f"{part} {kind}"
    return stem


def ingest_file(conn: sqlite3.Connection, filename: str, data: bytes, settings: Settings, *,
                source: str, source_path: str | None = None) -> dict:
    """Add one ride file. Result: {status, message, activity_id?}.

    status: added / duplicate / deleted / not_a_ride / error
    An explicit upload restores a previously deleted ride; a folder scan does not.
    """
    if not RIDE_FILE_RE.search(filename):
        return {"status": "error", "message": "Not a ride file (expected .fit, .gpx or .tcx, optionally .gz)"}
    if len(data) > MAX_FILE_BYTES:
        return {"status": "error", "message": "File too large"}
    digest = sha256(data)
    if (r := conn.execute("SELECT id, name, start_ts FROM activities WHERE file_sha256 = ?", (digest,)).fetchone()):
        return {"status": "duplicate", "activity_id": r["id"],
                "message": Match(r["id"], r["name"], r["start_ts"], "Same file as").describe()}
    try:
        ride = files.parse_file(filename, data)
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "message": f"Could not read file: {e}"}
    sport = files.sport_from_file(ride)
    if sport is None:
        return {"status": "not_a_ride", "message": f"Not a ride (sport: {ride.sport or 'unknown'})"}

    local, _ = _local_time(ride.start_time, ride.utc_offset_s, settings.local_timezone)
    meta = RideMeta(sport_type=sport, source=source, name=ride_name(filename, ride, local), sha256=digest,
                    raw={"filename": Path(filename).name})
    start, end = ride_span(meta, ride)

    with ingest_lock:
        dup = find_duplicate(conn, meta, start, end)
        if dup:
            return {"status": "duplicate", "activity_id": dup.id, "message": dup.describe()}
        tombs = find_tombstones(conn, meta, start, end)
        if tombs and source != "upload":
            return {"status": "deleted", "message": "This ride was deleted earlier; upload it to restore it"}
        if source == "upload":
            settings.files_dir.mkdir(parents=True, exist_ok=True)
            ext = RIDE_FILE_RE.search(filename).group(1).lower()
            copy = settings.files_dir / f"{digest}.{ext}.gz"
            copy.write_bytes(gzip.compress(files.maybe_gunzip(data)))
            meta.source_file = str(copy)
        else:
            meta.source_file = source_path
        try:
            ride_id = insert_ride(conn, meta, ride, settings.local_timezone)
        except sqlite3.IntegrityError as e:  # unique index as last line of defence
            return {"status": "duplicate", "message": f"Already in the database ({e})"}
        if tombs:
            with conn:
                conn.executemany("DELETE FROM deleted_rides WHERE id = ?", [(t["id"],) for t in tombs])
    return {"status": "added", "activity_id": ride_id, "message": meta.name}
