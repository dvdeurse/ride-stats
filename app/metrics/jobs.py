"""Background full recalculation (after changing FTP/HR settings or on request)."""

from __future__ import annotations

import threading
from pathlib import Path

from app import db
from app.metrics.compute import compute_all

_lock = threading.Lock()
state: dict = {"running": False, "done": 0, "total": 0, "result": None, "error": None}


def start_recompute(db_path: Path, only_missing: bool = False) -> bool:
    """Start recomputing all rides in a thread. False if one is already running."""
    if not _lock.acquire(blocking=False):
        return False
    state.update(running=True, done=0, total=0, result=None, error=None)

    def work():
        conn = db.connect(db_path)
        try:
            state["result"] = compute_all(conn, only_missing=only_missing, progress=lambda d, t: state.update(done=d, total=t))
        except Exception as e:  # noqa: BLE001
            state["error"] = f"{type(e).__name__}: {e}"
        finally:
            conn.close()
            state["running"] = False
            _lock.release()

    threading.Thread(target=work, name="recompute", daemon=True).start()
    return True
