"""SQLite connection + schema migrations.

Migrations are a simple ordered list; `PRAGMA user_version` records how many
have been applied. Never edit an applied migration — append a new one.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.config import get_settings
from app.cycling import CATEGORIES, CYCLING_SPORT_TYPES

_sport_types_sql = ", ".join(f"'{t}'" for t in sorted(CYCLING_SPORT_TYPES))
_categories_sql = ", ".join(f"'{c}'" for c in CATEGORIES)

MIGRATIONS: list[str] = [
    # 1 — initial schema
    f"""
    CREATE TABLE athlete (
        id              INTEGER PRIMARY KEY,                  -- athlete id from the archive's profile.csv
        firstname       TEXT,
        lastname        TEXT,
        weight          REAL,
        raw_json        TEXT NOT NULL,
        updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Values valid from a given date onwards; each ride uses the row in effect on its date.
    CREATE TABLE athlete_settings (
        id              INTEGER PRIMARY KEY,
        effective_from  TEXT NOT NULL UNIQUE,                 -- YYYY-MM-DD
        ftp             INTEGER,
        max_hr          INTEGER,
        lthr            INTEGER,
        rest_hr         INTEGER,
        weight          REAL,
        hr_zone_model   TEXT CHECK (hr_zone_model IN ('friel_lthr', 'pct_max_hr')),
        source          TEXT NOT NULL DEFAULT 'manual',       -- manual / estimate
        created_at      TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE gear (
        id              TEXT PRIMARY KEY,                     -- bike name as in bikes.csv / activities.csv
        brand_name      TEXT,
        model_name      TEXT,
        raw_json        TEXT,
        updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
    );

    -- Cycling activities only: the CHECK makes it impossible to store anything else.
    CREATE TABLE activities (
        id                      INTEGER PRIMARY KEY,          -- internal id (see strava_id, migration 2)
        name                    TEXT,
        sport_type              TEXT NOT NULL CHECK (sport_type IN ({_sport_types_sql})),
        category                TEXT NOT NULL CHECK (category IN ({_categories_sql})),
        start_date              TEXT NOT NULL,                -- UTC ISO-8601
        start_date_local        TEXT NOT NULL,
        timezone                TEXT,
        distance_m              REAL,
        moving_time_s           INTEGER,
        elapsed_time_s          INTEGER,
        elevation_gain_m        REAL,
        average_speed           REAL,
        max_speed               REAL,
        average_watts           REAL,
        weighted_average_watts  REAL,
        max_watts               REAL,
        kilojoules              REAL,
        average_heartrate       REAL,
        max_heartrate           REAL,
        average_cadence         REAL,
        average_temp            REAL,
        trainer                 INTEGER NOT NULL DEFAULT 0,
        commute                 INTEGER NOT NULL DEFAULT 0,
        gear_id                 TEXT REFERENCES gear(id),
        start_lat               REAL,
        start_lng               REAL,
        end_lat                 REAL,
        end_lng                 REAL,
        summary_polyline        TEXT,
        has_gps                 INTEGER NOT NULL DEFAULT 0,
        has_power               INTEGER NOT NULL DEFAULT 0,
        has_heartrate           INTEGER NOT NULL DEFAULT 0,
        source_file             TEXT,                         -- path inside the export, NULL for manual rides
        raw_json                TEXT NOT NULL,                -- the activities.csv row
        imported_at             TEXT,
        metrics_computed_at     TEXT,
        created_at              TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at              TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_activities_start_date ON activities(start_date);
    CREATE INDEX idx_activities_category ON activities(category);
    CREATE INDEX idx_activities_gear ON activities(gear_id);

    CREATE TABLE activity_detail (
        activity_id     INTEGER PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        description     TEXT,
        private_note    TEXT,
        calories        REAL,
        device_name     TEXT,
        laps_json       TEXT                                  -- laps from the FIT file
    );

    -- One row per (activity, stream type); data = zlib-compressed numpy array bytes.
    CREATE TABLE streams (
        activity_id     INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        type            TEXT NOT NULL,                        -- time, watts, heartrate, ...
        dtype           TEXT NOT NULL,                        -- numpy dtype string
        shape           TEXT NOT NULL,                        -- e.g. '3600' or '3600,2'
        data            BLOB NOT NULL,
        PRIMARY KEY (activity_id, type)
    );

    CREATE TABLE activity_metrics (
        activity_id         INTEGER PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        settings_id         INTEGER REFERENCES athlete_settings(id),
        np                  REAL,
        intensity_factor    REAL,
        tss                 REAL,
        tss_source          TEXT CHECK (tss_source IN ('power', 'hr', 'estimated')),
        variability_index   REAL,
        efficiency_factor   REAL,
        decoupling_pct      REAL,
        work_kj             REAL,
        watts_per_kg        REAL,
        np_per_kg           REAL,
        max_hr_filtered     REAL,
        power_zone_s_json   TEXT,                             -- seconds per Z1..Z7
        hr_zone_s_json      TEXT,                             -- seconds per HR zone
        computed_at         TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE power_curve (
        activity_id     INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        duration_s      INTEGER NOT NULL,
        watts           REAL NOT NULL,
        PRIMARY KEY (activity_id, duration_s)
    );
    CREATE INDEX idx_power_curve_duration ON power_curve(duration_s, watts);

    CREATE TABLE hr_curve (
        activity_id     INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        duration_s      INTEGER NOT NULL,
        bpm             REAL NOT NULL,
        PRIMARY KEY (activity_id, duration_s)
    );

    CREATE TABLE daily_load (
        date            TEXT PRIMARY KEY,                     -- YYYY-MM-DD (local)
        tss             REAL NOT NULL DEFAULT 0,
        ctl             REAL NOT NULL,
        atl             REAL NOT NULL,
        tsb             REAL NOT NULL
    );

    CREATE TABLE goals (
        id              INTEGER PRIMARY KEY,
        period_type     TEXT NOT NULL CHECK (period_type IN ('year', 'month')),
        period          TEXT NOT NULL,                        -- '2026' or '2026-05'
        metric          TEXT NOT NULL CHECK (metric IN ('distance_km', 'hours', 'elevation_m')),
        target          REAL NOT NULL,
        UNIQUE (period_type, period, metric)
    );

    CREATE TABLE estimates (
        id              INTEGER PRIMARY KEY,
        date            TEXT NOT NULL,                        -- end of the 90-day window
        kind            TEXT NOT NULL CHECK (kind IN ('eftp', 'cp', 'w_prime', 'ftp_20min', 'max_hr', 'lthr')),
        value           REAL NOT NULL,
        confidence      TEXT,
        basis_json      TEXT,                                 -- efforts/activities used
        created_at      TEXT NOT NULL DEFAULT (datetime('now')),
        UNIQUE (date, kind)
    );

    CREATE TABLE import_runs (
        id              INTEGER PRIMARY KEY,
        source          TEXT NOT NULL,                        -- path of the zip / folder
        status          TEXT NOT NULL CHECK (status IN ('running', 'done', 'failed')),
        total           INTEGER NOT NULL DEFAULT 0,           -- rows in activities.csv
        processed       INTEGER NOT NULL DEFAULT 0,
        imported        INTEGER NOT NULL DEFAULT 0,           -- new or updated rides
        skipped_known   INTEGER NOT NULL DEFAULT 0,           -- already imported
        skipped_other   INTEGER NOT NULL DEFAULT 0,           -- not a ride
        failed          INTEGER NOT NULL DEFAULT 0,
        errors_json     TEXT NOT NULL DEFAULT '[]',
        message         TEXT,
        started_at      TEXT NOT NULL DEFAULT (datetime('now')),
        finished_at     TEXT
    );
    """,
    # 2 — FIT uploads / watched folder: internal ids, duplicate guards, deleted-ride tombstones
    """
    ALTER TABLE activities ADD COLUMN strava_id INTEGER;              -- only for rides from a Strava archive
    ALTER TABLE activities ADD COLUMN source TEXT NOT NULL DEFAULT 'archive'
        CHECK (source IN ('archive', 'upload', 'folder'));
    ALTER TABLE activities ADD COLUMN file_sha256 TEXT;               -- sha256 of the (unzipped) ride file
    ALTER TABLE activities ADD COLUMN start_ts INTEGER;               -- unix seconds, for overlap checks
    ALTER TABLE activities ADD COLUMN end_ts INTEGER;
    UPDATE activities SET
        strava_id = id,
        start_ts = CAST(strftime('%s', start_date) AS INTEGER),
        end_ts = CAST(strftime('%s', start_date) AS INTEGER) + COALESCE(elapsed_time_s, 0);
    CREATE UNIQUE INDEX ux_activities_strava_id ON activities(strava_id) WHERE strava_id IS NOT NULL;
    CREATE UNIQUE INDEX ux_activities_sha256 ON activities(file_sha256) WHERE file_sha256 IS NOT NULL;
    CREATE INDEX idx_activities_span ON activities(start_ts, end_ts);

    -- Rides the user deleted: automatic imports (folder scan, archive) never bring them back.
    CREATE TABLE deleted_rides (
        id              INTEGER PRIMARY KEY,
        strava_id       INTEGER,
        file_sha256     TEXT,
        start_ts        INTEGER NOT NULL,
        end_ts          INTEGER NOT NULL,
        name            TEXT,
        deleted_at      TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX idx_deleted_span ON deleted_rides(start_ts, end_ts);

    -- Files seen in the watched folder (unchanged files are not read again).
    CREATE TABLE scanned_files (
        path            TEXT PRIMARY KEY,
        size            INTEGER NOT NULL,
        mtime           REAL NOT NULL,
        result          TEXT NOT NULL,                        -- added / duplicate / deleted / not_a_ride / error
        detail          TEXT,
        activity_id     INTEGER,
        scanned_at      TEXT NOT NULL DEFAULT (datetime('now'))
    );

    ALTER TABLE import_runs ADD COLUMN skipped_duplicate INTEGER NOT NULL DEFAULT 0;
    """,
    # 3 — categories per bike (gravel by dirt distance), skipped bikes, more ride facts
    """
    -- How rides on this bike are categorised:
    --   auto: from the ride type / FIT profile · road/gravel/mtb/other: always that ·
    --   gravel_by_dirt: gravel when enough unpaved distance (or gravel profile / offroad tag), else road ·
    --   skip: rides on this bike are not imported (existing ones are deleted)
    ALTER TABLE gear ADD COLUMN ride_kind TEXT NOT NULL DEFAULT 'auto'
        CHECK (ride_kind IN ('auto', 'road', 'gravel', 'gravel_by_dirt', 'mtb', 'other', 'skip'));
    UPDATE gear SET ride_kind = 'gravel_by_dirt' WHERE raw_json LIKE '%Gravel Ride%';
    UPDATE gear SET ride_kind = 'mtb' WHERE raw_json LIKE '%Mountain Bike Ride%' AND ride_kind = 'auto';

    ALTER TABLE activities ADD COLUMN sub_sport TEXT;                 -- FIT session sub_sport (device profile)
    ALTER TABLE activities ADD COLUMN dirt_distance_m REAL;           -- unpaved distance (archive CSV)
    ALTER TABLE activities ADD COLUMN offroad_tag INTEGER NOT NULL DEFAULT 0;
    UPDATE activities SET
        dirt_distance_m = CAST(json_extract(raw_json, '$."Dirt Distance"') AS REAL),
        offroad_tag = COALESCE(json_extract(raw_json, '$.Tag') LIKE '%offroad%', 0)
    WHERE source = 'archive';
    """,
    # 4 — archive import counters (split from 3, which was already applied in the wild)
    """
    ALTER TABLE import_runs ADD COLUMN skipped_bike INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE import_runs ADD COLUMN linked INTEGER NOT NULL DEFAULT 0;
    """,
    # 5 — extra per-ride metrics
    """
    ALTER TABLE activity_metrics ADD COLUMN active_s INTEGER;          -- seconds recorded (pauses excluded)
    ALTER TABLE activity_metrics ADD COLUMN avg_watts REAL;            -- over active seconds, zeros included
    ALTER TABLE activity_metrics ADD COLUMN avg_hr REAL;
    ALTER TABLE activity_metrics ADD COLUMN ftp_used REAL;
    ALTER TABLE activity_metrics ADD COLUMN lthr_used REAL;
    """,
    # 6 — climbs and simplified routes (heatmap, matched rides); recompute every ride once to fill them
    """
    CREATE TABLE climbs (
        id              INTEGER PRIMARY KEY,
        activity_id     INTEGER NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
        seq             INTEGER NOT NULL,
        start_s         INTEGER NOT NULL,                     -- seconds from the ride's start
        end_s           INTEGER NOT NULL,
        start_dist_m    REAL,
        length_m        REAL NOT NULL,
        gain_m          REAL NOT NULL,
        avg_grade       REAL,
        max_grade       REAL,                                 -- steepest 100 m
        duration_s      REAL,
        vam             REAL,
        top_alt_m       REAL,
        avg_watts       REAL,
        avg_hr          REAL,
        wkg             REAL,
        start_lat       REAL, start_lng REAL, end_lat REAL, end_lng REAL
    );
    CREATE INDEX idx_climbs_activity ON climbs(activity_id);
    CREATE INDEX idx_climbs_start ON climbs(start_lat, start_lng);

    CREATE TABLE tracks (
        activity_id     INTEGER PRIMARY KEY REFERENCES activities(id) ON DELETE CASCADE,
        polyline        TEXT NOT NULL                         -- encoded, a point every ~100 m
    );
    CREATE INDEX idx_activities_start_end ON activities(start_lat, end_lat);

    UPDATE activities SET metrics_computed_at = NULL;
    """,
]


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or get_settings().database_path
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations; returns the resulting schema version."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {i};\nCOMMIT;")
        version = i
    return version
