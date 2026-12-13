"""Application settings, read from environment variables / `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    database_path: Path
    local_timezone: str = "Europe/Brussels"
    export_path: str = ""
    watch_dir: Path = PROJECT_ROOT / "data" / "inbox"     # scanned for new ride files
    files_dir: Path = PROJECT_ROOT / "data" / "files"     # copies of uploaded ride files
    scan_interval_s: int = 60


@lru_cache
def get_settings() -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")

    def path(name: str, default: str) -> Path:
        p = Path(os.getenv(name, default)).expanduser()
        return p if p.is_absolute() else PROJECT_ROOT / p

    return Settings(
        database_path=path("DATABASE_PATH", "data/strava.db"),
        local_timezone=os.getenv("LOCAL_TIMEZONE", "Europe/Brussels"),
        export_path=os.getenv("EXPORT_PATH", "").strip(),
        watch_dir=path("WATCH_DIR", "data/inbox"),
        files_dir=path("FILES_DIR", "data/files"),
        scan_interval_s=int(os.getenv("SCAN_INTERVAL_S", "60")),
    )
