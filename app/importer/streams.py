"""Store numpy arrays (one per stream type) as zlib-compressed blobs."""

from __future__ import annotations

import sqlite3
import zlib

import numpy as np

# Stream keys used throughout the app (names follow Strava's stream types where they exist).
STREAM_TYPES = ("time", "latlng", "altitude", "distance", "velocity", "heartrate", "cadence", "watts", "temp")


def encode(arr: np.ndarray) -> tuple[str, str, bytes]:
    arr = np.ascontiguousarray(arr)
    return arr.dtype.str, ",".join(map(str, arr.shape)), zlib.compress(arr.tobytes(), 6)


def decode(dtype: str, shape: str, data: bytes) -> np.ndarray:
    dims = tuple(int(x) for x in shape.split(",") if x)
    return np.frombuffer(zlib.decompress(data), dtype=np.dtype(dtype)).reshape(dims)


def save_streams(conn: sqlite3.Connection, activity_id: int, streams: dict[str, np.ndarray]) -> None:
    """Replace all streams of an activity. Call inside a transaction."""
    conn.execute("DELETE FROM streams WHERE activity_id = ?", (activity_id,))
    conn.executemany(
        "INSERT INTO streams (activity_id, type, dtype, shape, data) VALUES (?, ?, ?, ?, ?)",
        [(activity_id, key, *encode(arr)) for key, arr in streams.items()],
    )


def load_streams(conn: sqlite3.Connection, activity_id: int, types: tuple[str, ...] | None = None) -> dict[str, np.ndarray]:
    rows = conn.execute("SELECT type, dtype, shape, data FROM streams WHERE activity_id = ?", (activity_id,))
    return {r["type"]: decode(r["dtype"], r["shape"], r["data"]) for r in rows if types is None or r["type"] in types}
