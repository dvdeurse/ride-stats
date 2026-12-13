"""Import a Strava bulk export (zip or unpacked folder). Rides only.

Flow per activities.csv row (newest first):
  known id → skip · non-cycling type → skip (file not even read) ·
  file → parse (worker processes) → decide sport if the CSV type was unknown →
  duplicate / deleted-ride check (app.importer.ingest) → store.
Summary numbers come from activities.csv (so totals match Strava); values missing
there are computed from the file.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import zipfile
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable

from app.config import Settings
from app.cycling import CYCLING_SPORT_TYPES
from app.importer import files, ingest

BATCH = 16


class ExportError(Exception):
    """The export as a whole cannot be read (wrong path, no activities.csv, ...)."""


# ---------------------------------------------------------------- export source

class ExportSource:
    """Read files from the export, either a .zip or a folder, without extracting."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser()
        if not self.path.exists():
            raise ExportError(f"Path not found: {self.path}")
        if self.path.is_file():
            if not zipfile.is_zipfile(self.path):
                raise ExportError("Expected the export .zip file or the unpacked export folder")
            self._zip = zipfile.ZipFile(self.path)
            names = [n for n in self._zip.namelist() if PurePosixPath(n).name == "activities.csv"]
            if not names:
                raise ExportError("No activities.csv in this zip — is it the Strava export?")
            self._prefix = str(PurePosixPath(min(names, key=len)).parent).removeprefix(".")
            self._members = set(self._zip.namelist())
        else:
            self._zip = None
            hits = sorted(self.path.rglob("activities.csv"), key=lambda p: len(p.parts))
            if not hits:
                raise ExportError("No activities.csv in this folder — is it the Strava export?")
            self._root = hits[0].parent.resolve()

    def _member(self, rel: str) -> str:
        return f"{self._prefix}/{rel}" if self._prefix else rel

    def exists(self, rel: str) -> bool:
        if self._zip:
            return self._member(rel) in self._members
        return self._resolve(rel).is_file()

    def _resolve(self, rel: str) -> Path:
        p = (self._root / rel).resolve()
        if not p.is_relative_to(self._root):
            raise ExportError(f"Refusing path outside the export: {rel}")
        return p

    def read(self, rel: str) -> bytes:
        if self._zip:
            return self._zip.read(self._member(rel))
        return self._resolve(rel).read_bytes()

    def close(self) -> None:
        if self._zip:
            self._zip.close()


# ---------------------------------------------------------------- CSV parsing

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class CsvTable:
    """CSV with possibly duplicated column names (activities.csv has two 'Distance' columns...)."""

    def __init__(self, data: bytes):
        text = data.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text)))
        if not rows:
            raise ExportError("Empty CSV")
        self.header = rows[0]
        self.rows = [r for r in rows[1:] if any(c.strip() for c in r)]
        self._cols: dict[str, list[int]] = {}
        for i, h in enumerate(self.header):
            self._cols.setdefault(_norm(h), []).append(i)

    def has(self, name: str) -> bool:
        return _norm(name) in self._cols

    def indexes(self, name: str) -> list[int]:
        return self._cols.get(_norm(name), [])

    @staticmethod
    def cell(row: list[str], idx: int | None) -> str:
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    def first(self, row: list[str], name: str) -> str:
        idx = self.indexes(name)
        return self.cell(row, idx[0] if idx else None)

    def last(self, row: list[str], name: str) -> str:
        idx = self.indexes(name)
        return self.cell(row, idx[-1] if idx else None)

    def as_dict(self, row: list[str]) -> dict:
        out, seen = {}, {}
        for i, h in enumerate(self.header):
            seen[h] = seen.get(h, 0) + 1
            key = h if seen[h] == 1 else f"{h} ({seen[h]})"
            if v := self.cell(row, i):
                out[key] = v
        return out


def parse_number(text: str) -> float | None:
    s = text.strip().replace(" ", "").replace(" ", "")
    if not s:
        return None
    if "," in s and "." in s:  # thousands separator + decimal point, either order
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


_CSV_DATE_FORMATS = ("%b %d, %Y, %I:%M:%S %p", "%b %d, %Y %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%d %b %Y, %H:%M:%S")


def parse_csv_date(text: str) -> datetime | None:
    """'Activity Date' is UTC. Tried formats cover the English export; others return None."""
    text = re.sub(r"\s+", " ", text.replace(" ", " ")).strip()
    for fmt in _CSV_DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# Strava activity types, normalised ('Virtual Ride' / 'VirtualRide' → 'virtualride').
_CYCLING_LABELS = {_norm(t): t for t in CYCLING_SPORT_TYPES} | {
    "bikeride": "Ride", "ebikeride": "EBikeRide", "emountainbikeride": "EMountainBikeRide",
}
_NON_CYCLING_LABELS = {_norm(t) for t in (
    "AlpineSki BackcountrySki Badminton Canoeing Crossfit Elliptical Golf HighIntensityIntervalTraining "
    "Hike IceSkate InlineSkate Kayaking Kitesurf NordicSki Pickleball Pilates Racquetball RockClimbing "
    "RollerSki Rowing Run Sail Skateboard Snowboard Snowshoe Soccer Squash StairStepper StandUpPaddling "
    "Surfing Swim TableTennis Tennis TrailRun VirtualRow VirtualRun Walk WeightTraining Wheelchair "
    "Windsurf Workout Yoga"
).split()}

SKIP = "skip"


def sport_from_label(label: str) -> str | None:
    """Canonical cycling sport type, SKIP for a known other sport, None if unrecognised."""
    n = _norm(label)
    if n in _CYCLING_LABELS:
        return _CYCLING_LABELS[n]
    if n in _NON_CYCLING_LABELS:
        return SKIP
    return None


# ---------------------------------------------------------------- import

@dataclass
class CsvRide:
    id: int
    name: str
    label: str
    date: datetime | None
    filename: str
    gear: str
    commute: bool
    description: str
    private_note: str
    numbers: dict
    raw: dict


@dataclass
class ImportStats:
    total: int = 0
    processed: int = 0
    imported: int = 0
    skipped_known: int = 0
    skipped_other: int = 0
    skipped_duplicate: int = 0   # same ride already present (other file/source) or deleted by the user
    skipped_bike: int = 0        # ridden on a bike set to 'skip'
    linked: int = 0              # existing rides that got their Strava id / bike from the archive
    failed: int = 0
    errors: list[str] = field(default_factory=list)
    unknown_types: set[str] = field(default_factory=set)


_NUMBER_COLUMNS = {
    "moving_time_s": "Moving Time",
    "elapsed_time_s": "Elapsed Time",
    "elevation_gain_m": "Elevation Gain",
    "average_speed": "Average Speed",
    "max_speed": "Max Speed",
    "average_watts": "Average Watts",
    "weighted_average_watts": "Weighted Average Power",
    "max_watts": "Max Watts",
    "average_heartrate": "Average Heart Rate",
    "max_heartrate": "Max Heart Rate",
    "average_cadence": "Average Cadence",
    "average_temp": "Average Temperature",
    "calories": "Calories",
    "dirt_distance_m": "Dirt Distance",
}


def read_activities(table: CsvTable) -> list[CsvRide]:
    for required in ("Activity ID", "Activity Type", "Filename"):
        if not table.has(required):
            raise ExportError(
                f"activities.csv has no '{required}' column. Columns found: {', '.join(table.header[:15])}…"
            )
    rides = []
    for row in table.rows:
        try:
            aid = int(table.first(row, "Activity ID"))
        except ValueError:
            continue
        numbers = {k: parse_number(table.last(row, col)) for k, col in _NUMBER_COLUMNS.items()}
        dist = [parse_number(table.cell(row, i)) for i in table.indexes("Distance")]
        # First 'Distance' column is in km, the second (detailed block) in metres.
        if len(dist) >= 2 and dist[-1] is not None:
            numbers["distance_m"] = dist[-1]
        elif dist and dist[0] is not None:
            numbers["distance_m"] = dist[0] * 1000
        rides.append(CsvRide(
            id=aid,
            name=table.first(row, "Activity Name"),
            label=table.first(row, "Activity Type"),
            date=parse_csv_date(table.first(row, "Activity Date")),
            filename=table.first(row, "Filename"),
            gear=table.first(row, "Activity Gear"),
            commute=table.first(row, "Commute").lower() in ("true", "1", "yes"),
            description=table.first(row, "Activity Description"),
            private_note=table.first(row, "Activity Private Note"),
            numbers=numbers,
            raw=table.as_dict(row),
        ))
    rides.sort(key=lambda r: r.id, reverse=True)  # Strava ids increase over time: newest first
    return rides


def default_bike_kind(default_types: str) -> str:
    """Bike kind from Strava's 'Bike Default Sport Types' (e.g. 'Gravel Ride')."""
    n = _norm(default_types)
    if "gravel" in n:
        return "gravel_by_dirt"
    if "mountainbike" in n:
        return "mtb"
    return "auto"


def import_bikes(conn: sqlite3.Connection, source: ExportSource) -> None:
    if not source.exists("bikes.csv"):
        return
    table = CsvTable(source.read("bikes.csv"))
    with conn:
        for row in table.rows:
            name = table.first(row, "Bike Name")
            if not name:
                continue
            defaults = table.first(row, "Bike Default Sport Types")
            kind = default_bike_kind(defaults)
            # A new bike gets a kind from its default ride type; a kind the user chose is kept.
            conn.execute(
                """INSERT INTO gear (id, brand_name, model_name, raw_json, ride_kind) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET brand_name = excluded.brand_name,
                       model_name = excluded.model_name, raw_json = excluded.raw_json,
                       ride_kind = CASE WHEN gear.ride_kind = 'auto' AND gear.raw_json IS NULL
                                        THEN excluded.ride_kind ELSE gear.ride_kind END,
                       updated_at = datetime('now')""",
                (name, table.first(row, "Bike Brand") or None, table.first(row, "Bike Model") or None,
                 json.dumps(table.as_dict(row)), kind),
            )


def import_profile(conn: sqlite3.Connection, source: ExportSource) -> None:
    if not source.exists("profile.csv"):
        return
    table = CsvTable(source.read("profile.csv"))
    if not table.rows:
        return
    row = table.rows[0]
    try:
        aid = int(table.first(row, "Athlete ID"))
    except ValueError:
        return
    raw = {k: v for k, v in table.as_dict(row).items() if "mail" not in k.lower()}
    with conn:
        conn.execute(
            """INSERT INTO athlete (id, firstname, lastname, weight, raw_json) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (id) DO UPDATE SET firstname = excluded.firstname, lastname = excluded.lastname,
                   weight = COALESCE(excluded.weight, athlete.weight), raw_json = excluded.raw_json,
                   updated_at = datetime('now')""",
            (aid, table.first(row, "First Name") or None, table.first(row, "Last Name") or None,
             parse_number(table.first(row, "Weight")), json.dumps(raw)),
        )


def store(conn: sqlite3.Connection, r: CsvRide, sport: str, ride: files.ParsedRide | None, digest: str | None,
          settings: Settings, replace_id: int | None = None) -> str:
    """Store one archive ride unless it is a duplicate or was deleted by the user.

    Returns stored / duplicate / deleted / linked (duplicate of a ride that got the archive's Strava id).
    """
    meta = ingest.RideMeta(
        sport_type=sport, source="archive", name=r.name or None, strava_id=r.id, sha256=digest,
        source_file=r.filename or None, description=r.description or None, private_note=r.private_note or None,
        gear=r.gear or None, commute=r.commute, numbers=r.numbers, raw=r.raw, start=r.date,
    )
    start, end = ingest.ride_span(meta, ride)
    with ingest.ingest_lock:
        if ingest.find_tombstones(conn, meta, start, end):
            return "deleted"
        dup = ingest.find_duplicate(conn, meta, start, end, exclude_id=replace_id)
        if dup:
            return "linked" if ingest.enrich_from_archive(conn, dup.id, meta) else "duplicate"
        ingest.insert_ride(conn, meta, ride, settings.local_timezone, replace_id=replace_id)
    return "stored"


def _parse_job(name: str, data: bytes) -> files.ParsedRide:
    return files.parse_file(name, data)


class _InlineExecutor:
    """Executor stand-in that runs jobs immediately (tests, single core)."""

    class _Done:
        def __init__(self, fn, *a):
            try:
                self._r, self._e = fn(*a), None
            except Exception as e:  # noqa: BLE001
                self._r, self._e = None, e

        def result(self):
            if self._e:
                raise self._e
            return self._r

    def submit(self, fn, *a):
        return self._Done(fn, *a)

    def shutdown(self, wait=True):
        pass


def run_import(
    conn: sqlite3.Connection,
    path: str | Path,
    settings: Settings,
    *,
    force: bool = False,
    workers: int | None = None,
    progress: Callable[[ImportStats], None] | None = None,
) -> ImportStats:
    source = ExportSource(path)
    stats = ImportStats()
    executor: Executor | _InlineExecutor | None = None
    try:
        import_profile(conn, source)
        import_bikes(conn, source)
        rides = read_activities(CsvTable(source.read("activities.csv")))
        stats.total = len(rides)
        known = dict(conn.execute("SELECT strava_id, id FROM activities WHERE strava_id IS NOT NULL").fetchall())
        skip_bikes = {g for (g,) in conn.execute("SELECT id FROM gear WHERE ride_kind = 'skip'")}

        workers = workers if workers is not None else max(1, (os.cpu_count() or 2) - 1)
        executor = ProcessPoolExecutor(workers) if workers > 1 else _InlineExecutor()

        def note_error(r: CsvRide, msg: str) -> None:
            stats.failed += 1
            stats.errors.append(f"{r.id} {r.name!r}: {msg}")

        for b in range(0, len(rides), BATCH):
            jobs = []
            for r in rides[b:b + BATCH]:
                label_sport = sport_from_label(r.label)
                if r.id in known and not force:
                    stats.skipped_known += 1
                elif r.gear and r.gear in skip_bikes:
                    stats.skipped_bike += 1
                elif label_sport == SKIP:
                    stats.skipped_other += 1
                elif not r.filename:
                    if label_sport:  # manual ride without a file
                        jobs.append((r, label_sport, None, None))
                    else:
                        stats.unknown_types.add(r.label)
                        stats.skipped_other += 1
                elif not source.exists(r.filename):
                    note_error(r, f"file {r.filename} missing from export")
                else:
                    try:
                        data = source.read(r.filename)
                        fut = executor.submit(_parse_job, r.filename, data)
                        jobs.append((r, label_sport, fut, ingest.sha256(data)))
                    except Exception as e:  # noqa: BLE001
                        note_error(r, str(e))

            for r, label_sport, fut, digest in jobs:
                try:
                    ride = fut.result() if fut else None
                    sport = label_sport or (files.sport_from_file(ride) if ride else None)
                    if sport is None:
                        if r.label:
                            stats.unknown_types.add(r.label)
                        stats.skipped_other += 1
                        continue
                    outcome = store(conn, r, sport, ride, digest, settings,
                                    replace_id=known.get(r.id) if force else None)
                    if outcome == "stored":
                        stats.imported += 1
                    else:
                        stats.skipped_duplicate += 1
                        stats.linked += outcome == "linked"
                except Exception as e:  # noqa: BLE001 — one bad file must not stop the import
                    note_error(r, f"{type(e).__name__}: {e}")
            stats.processed = min(b + BATCH, len(rides))
            if progress:
                progress(stats)
        stats.processed = len(rides)
        if progress:
            progress(stats)
        return stats
    finally:
        if executor:
            executor.shutdown(wait=True)
        source.close()
