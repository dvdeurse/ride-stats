"""Turn raw (irregular, gappy) streams into clean 1 Hz series.

Devices record every 1–5 s ("smart recording") and stop recording during auto-pause.
- Gaps up to MAX_GAP_S are filled by holding the previous value.
- Longer gaps are pauses: those seconds are not "active".
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

MAX_GAP_S = 10


def _place(t: np.ndarray, v: np.ndarray, n: int) -> np.ndarray:
    out = np.full(n, np.nan)
    ok = ~np.isnan(v)
    out[t[ok]] = v[ok]  # duplicate timestamps: last sample wins
    return out


def fill_short_gaps(x: np.ndarray, max_gap: int = MAX_GAP_S) -> np.ndarray:
    """Hold the last value across NaN runs that are at most `max_gap` seconds long."""
    n = len(x)
    if n == 0:
        return x
    have = ~np.isnan(x)
    ar = np.arange(n)
    last = np.maximum.accumulate(np.where(have, ar, -1))
    nxt = np.minimum.accumulate(np.where(have, ar, n)[::-1])[::-1]
    fill = ~have & (last >= 0) & (nxt < n) & (nxt - last <= max_gap)
    out = x.copy()
    out[fill] = x[last[fill]]
    return out


@dataclass
class Ride1Hz:
    active: np.ndarray            # bool per second: the device was recording
    watts: np.ndarray | None      # per second; inactive = 0, dropouts held/0
    heartrate: np.ndarray | None  # per second; inactive / missing = NaN
    cadence: np.ndarray | None
    speed: np.ndarray | None

    @property
    def active_seconds(self) -> int:
        return int(self.active.sum())


def resample(streams: dict[str, np.ndarray]) -> Ride1Hz | None:
    t = streams.get("time")
    if t is None or len(t) < 2:
        return None
    t = t.astype(np.int64)
    t = t - t.min()
    n = int(t.max()) + 1
    active = fill_short_gaps(_place(t, np.ones(len(t)), n)) == 1  # NaN (pause) compares False

    def series(key: str, zero_inactive: bool) -> np.ndarray | None:
        v = streams.get(key)
        if v is None:
            return None
        x = fill_short_gaps(_place(t, v.astype(np.float64), n))
        if zero_inactive:
            x = np.where(active, np.nan_to_num(x), 0.0)
        else:
            x[~active] = np.nan
        return x

    from app.metrics.heartrate import clean_hr

    watts = series("watts", zero_inactive=True)
    hr = series("heartrate", zero_inactive=False)
    if hr is not None:
        hr = clean_hr(hr)
        if np.all(np.isnan(hr)):
            hr = None  # e.g. Zwift writes 0 bpm when no strap is paired
    if watts is not None and not np.any(watts > 0):
        watts = None
    return Ride1Hz(active=active, watts=watts, heartrate=hr,
                   cadence=series("cadence", False), speed=series("velocity", False))
