"""Power metrics: NP, IF, TSS, VI, work, Coggan zones, power curve."""

from __future__ import annotations

import numpy as np

# Best-effort durations (s): 1 s … 300 min.
CURVE_DURATIONS = (1, 2, 5, 10, 15, 20, 30, 60, 120, 180, 300, 480, 600, 900, 1200, 1800, 2700, 3600,
                   5400, 7200, 10800, 14400, 18000)

# Coggan power zones, upper bounds as fraction of FTP (Z1..Z6; Z7 is everything above).
POWER_ZONE_BOUNDS = (0.55, 0.75, 0.90, 1.05, 1.20, 1.50)
POWER_ZONE_NAMES = ("Z1 Active recovery", "Z2 Endurance", "Z3 Tempo", "Z4 Threshold",
                    "Z5 VO2max", "Z6 Anaerobic", "Z7 Neuromuscular")


def rolling_mean(x: np.ndarray, window: int) -> np.ndarray:
    """Means of every full window (len(x) - window + 1 values)."""
    if len(x) < window:
        return np.empty(0)
    cs = np.concatenate([[0.0], np.cumsum(x, dtype=np.float64)])
    return (cs[window:] - cs[:-window]) / window


def normalized_power(watts_active: np.ndarray) -> float | None:
    """4th root of the mean of the 4th power of the 30 s rolling average (needs ≥ 30 s)."""
    r = rolling_mean(watts_active, 30)
    if r.size == 0:
        return None
    return float(np.mean(r ** 4) ** 0.25)


def intensity_factor(np_: float | None, ftp: float | None) -> float | None:
    return np_ / ftp if np_ and ftp else None


def tss_from_power(seconds: int, np_: float | None, ftp: float | None) -> float | None:
    if not np_ or not ftp or seconds <= 0:
        return None
    if_ = np_ / ftp
    return seconds * np_ * if_ / (ftp * 3600) * 100


def zone_seconds(values: np.ndarray, bounds_watts: list[float]) -> list[int]:
    """Seconds per zone; `bounds_watts` are the upper bounds of all but the last zone."""
    idx = np.searchsorted(np.asarray(bounds_watts), values, side="right")
    return np.bincount(idx, minlength=len(bounds_watts) + 1).astype(int).tolist()


def power_zone_seconds(watts_active: np.ndarray, ftp: float | None) -> list[int] | None:
    if not ftp:
        return None
    return zone_seconds(watts_active, [b * ftp for b in POWER_ZONE_BOUNDS])


def best_efforts(series: np.ndarray, durations=CURVE_DURATIONS) -> dict[int, float]:
    """Highest average over each duration, on a continuous 1 Hz series (pauses as 0 for power).

    For heart rate pass NaN for missing seconds: windows with any NaN are ignored.
    """
    out = {}
    valid = ~np.isnan(series)
    x = np.where(valid, series, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(x, dtype=np.float64)])
    cv = np.concatenate([[0], np.cumsum(valid)])
    for d in durations:
        if d > len(x):
            break
        sums = cs[d:] - cs[:-d]
        full = (cv[d:] - cv[:-d]) == d
        if not full.any():
            continue
        out[d] = float(sums[full].max() / d)
    return out
