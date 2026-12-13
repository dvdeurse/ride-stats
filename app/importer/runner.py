"""Run an import in a background thread and record progress in `import_runs`."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from app import db
from app.config import Settings
from app.importer.export import ExportError, ImportStats, run_import
from app.metrics.compute import after_change

_lock = threading.Lock()
MAX_ERRORS_STORED = 200


def _update(conn: sqlite3.Connection, run_id: int, stats: ImportStats, **extra) -> None:
    fields = {
        "total": stats.total, "processed": stats.processed, "imported": stats.imported,
        "skipped_known": stats.skipped_known, "skipped_other": stats.skipped_other,
        "skipped_duplicate": stats.skipped_duplicate, "skipped_bike": stats.skipped_bike,
        "linked": stats.linked, "failed": stats.failed,
        "errors_json": json.dumps(stats.errors[:MAX_ERRORS_STORED]), **extra,
    }
    sets = ", ".join(f"{k} = ?" for k in fields)
    with conn:
        conn.execute(f"UPDATE import_runs SET {sets} WHERE id = ?", (*fields.values(), run_id))


def mark_interrupted(conn: sqlite3.Connection) -> None:
    """At startup: a run still 'running' was cut off by a restart."""
    with conn:
        conn.execute(
            "UPDATE import_runs SET status = 'failed', message = 'Interrupted (app stopped). Run the import "
            "again: rides already imported are skipped.', finished_at = datetime('now') WHERE status = 'running'"
        )


def is_running() -> bool:
    return _lock.locked()


def execute(conn: sqlite3.Connection, path: str, settings: Settings, force: bool = False,
            workers: int | None = None, run_id: int | None = None) -> int:
    """Run an import synchronously, recording it in import_runs. Returns the run id."""
    if run_id is None:
        with conn:
            run_id = conn.execute("INSERT INTO import_runs (source, status) VALUES (?, 'running')",
                                  (str(path),)).lastrowid
    stats = ImportStats()
    try:
        stats = run_import(conn, path, settings, force=force, workers=workers,
                           progress=lambda s: _update(conn, run_id, s))
        _update(conn, run_id, stats, message="Calculating metrics…")
        after_change(conn)
        msg = None
        if stats.unknown_types:
            msg = "Skipped unrecognised activity types: " + ", ".join(sorted(stats.unknown_types))
        _update(conn, run_id, stats, status="done", message=msg, finished_at=_now(conn))
    except ExportError as e:
        _update(conn, run_id, stats, status="failed", message=str(e), finished_at=_now(conn))
    except Exception as e:  # noqa: BLE001
        _update(conn, run_id, stats, status="failed", message=f"{type(e).__name__}: {e}", finished_at=_now(conn))
    return run_id


def _now(conn: sqlite3.Connection) -> str:
    return conn.execute("SELECT datetime('now')").fetchone()[0]


def start_background(db_path: Path, path: str, settings: Settings, force: bool = False) -> int | None:
    """Start an import thread; returns the run id, or None if one is already running."""
    if not _lock.acquire(blocking=False):
        return None
    conn = db.connect(db_path)
    with conn:
        run_id = conn.execute("INSERT INTO import_runs (source, status) VALUES (?, 'running')",
                              (str(path),)).lastrowid

    def work():
        try:
            execute(conn, path, settings, force=force, run_id=run_id)
        finally:
            conn.close()
            _lock.release()

    threading.Thread(target=work, name="import", daemon=True).start()
    return run_id


def run_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    d["errors"] = json.loads(d.pop("errors_json") or "[]")
    return d
