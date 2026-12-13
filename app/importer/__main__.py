"""CLI: uv run python -m app.importer <export.zip | export-folder> [--force] [--workers N]"""

from __future__ import annotations

import argparse
import sys
import time

from app import db
from app.config import get_settings
from app.importer import runner


def main() -> int:
    ap = argparse.ArgumentParser(description="Import rides from a bulk archive (Strava export zip or folder).")
    ap.add_argument("path", help="export_XXXX.zip or the unpacked export folder")
    ap.add_argument("--force", action="store_true", help="re-import rides that were imported before")
    ap.add_argument("--workers", type=int, default=None, help="parallel file parsers (default: CPUs - 1)")
    args = ap.parse_args()

    settings = get_settings()
    conn = db.connect(settings.database_path)
    db.migrate(conn)
    runner.mark_interrupted(conn)
    started = time.time()
    run_id = runner.execute(conn, args.path, settings, force=args.force, workers=args.workers)
    run = runner.run_dict(conn.execute("SELECT * FROM import_runs WHERE id = ?", (run_id,)).fetchone())

    print(f"{run['status'].upper()} in {time.time() - started:.0f}s — {run['total']} activities in export")
    print(f"  imported rides : {run['imported']}")
    print(f"  already known  : {run['skipped_known']}")
    print(f"  not a ride     : {run['skipped_other']}")
    print(f"  duplicate/deleted: {run['skipped_duplicate']} (of which {run['linked']} got their Strava link)")
    print(f"  skipped bike   : {run['skipped_bike']}")
    print(f"  failed         : {run['failed']}")
    if run["message"]:
        print(run["message"])
    for err in run["errors"][:20]:
        print("  !", err)
    return 0 if run["status"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
