"""Heart-rate metrics: filtered max HR, zones, hrTSS, EF, decoupling."""

from __future__ import annotations

import numpy as np

# Friel zones on LTHR (upper bounds as fraction of LTHR): Z1, Z2, Z3, Z4, Z5a, Z5b; Z5c above.
FRIEL_BOUNDS = (0.81, 0.90, 0.94, 1.00, 1.03, 1.06)
FRIEL_NAMES = ("Z1 Recovery", "Z2 Aerobic", "Z3 Tempo", "Z4 Sub-threshold", "Z5a Threshold",
               "Z5b Aerobic capacity", "Z5c Anaerobic")
# Classic 5 zones on max HR.
MAXHR_BOUNDS = (0.60, 0.70, 0.80, 0.90)
MAXHR_NAMES = ("Z1", "Z2", "Z3", "Z4", "Z5")

MIN_DECOUPLING_S = 20 * 60

# Strap artifacts: HR can't jump this much from one second to the next…
MAX_JUMP_BPM = 12
# …and the artifact lasts until HR is back near the level before the jump.
RECOVER_MARGIN_BPM = 8
MAX_PLAUSIBLE_HR = 225


def clean_hr(hr: np.ndarray) -> np.ndarray:
    """1 Hz HR with zeros, impossible values and strap artifacts set to NaN.

    Artifact = a jump of more than MAX_JUMP_BPM within one second; everything after it is ignored
    until HR comes back to within RECOVER_MARGIN_BPM of the value before the jump.
    """
    out = np.where((hr > 30) & (hr <= MAX_PLAUSIBLE_HR), hr, np.nan)
    last_good = np.nan
    base = None
    for i in range(len(out)):
        v = out[i]
        if np.isnan(v):
            continue
        if base is not None:
            if v <= base + RECOVER_MARGIN_BPM:
                base = None
            else:
                out[i] = np.nan
                continue
        if not np.isnan(last_good) and v - last_good > MAX_JUMP_BPM:
            base = last_good
            out[i] = np.nan
            continue
        last_good = v
    return out


def filtered_max_hr(hr: np.ndarray, window: int = 5) -> float | None:
    """Highest HR held for a few seconds: max of a 5 s rolling median (kills strap spikes)."""
    valid = hr[~np.isnan(hr)]
    if valid.size < window:
        return None
    from numpy.lib.stride_tricks import sliding_window_view
    med = np.median(sliding_window_view(valid, window), axis=1)
    return float(med.max())


def hr_zone_bounds(model: str | None, lthr: float | None, max_hr: float | None) -> list[float] | None:
    if (model or "friel_lthr") == "friel_lthr" and lthr:
        return [b * lthr for b in FRIEL_BOUNDS]
    if max_hr:
        return [b * max_hr for b in MAXHR_BOUNDS]
    return None


def hr_tss(hr_active: np.ndarray, lthr: float | None) -> float | None:
    """TSS from heart rate: per second (HR / LTHR)², summed as hours × 100. 1 h at LTHR = 100."""
    hr = hr_active[~np.isnan(hr_active)]
    if not lthr or hr.size < 60:
        return None
    return float(np.sum((hr / lthr) ** 2) / 3600 * 100)


def efficiency_factor(np_: float | None, hr_active: np.ndarray | None) -> float | None:
    if not np_ or hr_active is None:
        return None
    hr = hr_active[~np.isnan(hr_active)]
    return np_ / float(hr.mean()) if hr.size >= 60 and hr.mean() > 0 else None


def decoupling(watts_active: np.ndarray | None, hr_active: np.ndarray | None) -> float | None:
    """Pw:HR drift (%) between first and second half. Positive = HR rose relative to power."""
    if watts_active is None or hr_active is None:
        return None
    ok = ~np.isnan(hr_active)
    w, h = watts_active[ok], hr_active[ok]
    if len(w) < MIN_DECOUPLING_S:
        return None
    half = len(w) // 2
    r1 = w[:half].mean() / h[:half].mean()
    r2 = w[half:].mean() / h[half:].mean()
    return float((r1 - r2) / r1 * 100) if r1 > 0 else None
