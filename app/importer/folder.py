"""Watched folder: ride files dropped here are imported automatically.

Files are left where they are. A file is read again only when its size or
modification time changes. Duplicates and rides deleted in the app are skipped
(see app.importer.ingest).
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from app.config import Settings
from app.importer import ingest
from app.metrics.compute import after_change

_scan_lock = threading.Lock()


def ride_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        p for p in folder.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(folder).parts)
        and ingest.RIDE_FILE_RE.search(p.name)
    )


def scan(conn: sqlite3.Connection, settings: Settings) -> dict:
    """Import new/changed files from the watched folder. Returns counts per result."""
    folder = settings.watch_dir
    folder.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    if not _scan_lock.acquire(blocking=False):
        return {"busy": 1}
    try:
        for path in ride_files(folder):
            st = path.stat()
            seen = conn.execute("SELECT size, mtime FROM scanned_files WHERE path = ?", (str(path),)).fetchone()
            if seen and seen["size"] == st.st_size and seen["mtime"] == st.st_mtime:
                continue
            try:
                result = ingest.ingest_file(conn, path.name, path.read_bytes(), settings,
                                            source="folder", source_path=str(path))
            except OSError as e:
                result = {"status": "error", "message": str(e)}
            with conn:
                conn.execute(
                    """INSERT INTO scanned_files (path, size, mtime, result, detail, activity_id)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT (path) DO UPDATE SET size = excluded.size, mtime = excluded.mtime,
                           result = excluded.result, detail = excluded.detail,
                           activity_id = excluded.activity_id, scanned_at = datetime('now')""",
                    (str(path), st.st_size, st.st_mtime, result["status"], result.get("message"),
                     result.get("activity_id")),
                )
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        if counts.get("added"):
            after_change(conn)
        return counts
    finally:
        _scan_lock.release()


def recent(conn: sqlite3.Connection, folder: Path, limit: int = 20) -> list[dict]:
    rows = conn.execute(
        "SELECT path, result, detail, activity_id, scanned_at FROM scanned_files ORDER BY scanned_at DESC, path LIMIT ?",
        (limit,),
    )
    out = []
    for r in rows:
        d = dict(r)
        p = Path(d.pop("path"))
        d["file"] = str(p.relative_to(folder)) if p.is_relative_to(folder) else str(p)
        out.append(d)
    return out
