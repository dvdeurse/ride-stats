"""Cycling focus: which activities we keep and how we categorise them.

This app is a cycling tool. Only activities whose `sport_type` (Strava-style names) is in
`CYCLING_SPORT_TYPES` are stored; everything else is skipped
during import.
"""

from __future__ import annotations

from typing import Literal, Mapping

Category = Literal["road", "gravel", "indoor", "mtb", "other"]

CATEGORIES: tuple[Category, ...] = ("road", "gravel", "indoor", "mtb", "other")

CYCLING_SPORT_TYPES: frozenset[str] = frozenset(
    {
        "Ride",
        "VirtualRide",
        "GravelRide",
        "MountainBikeRide",
        "EBikeRide",
        "EMountainBikeRide",
        "Velomobile",
        "Handcycle",
    }
)


def _sport_type(activity: Mapping) -> str:
    # `sport_type` is the modern field; very old payloads may only have `type`.
    return activity.get("sport_type") or activity.get("type") or ""


def is_cycling(activity: Mapping) -> bool:
    return _sport_type(activity) in CYCLING_SPORT_TYPES


BIKE_KINDS = ("auto", "road", "gravel", "gravel_by_dirt", "mtb", "other", "skip")

# A ride on a 'gravel_by_dirt' bike is gravel from this share of unpaved distance.
# Chosen from real data: road rides ≤ 7 %, gravel rides ≥ 10 % (lower ones carry the gravel profile).
GRAVEL_DIRT_SHARE = 0.08

_GRAVEL_SUB_SPORTS = {"gravel_cycling", "cyclocross"}
_MTB_SUB_SPORTS = {"mountain", "downhill", "e_bike_mountain"}


def categorize(activity: Mapping) -> Category:
    """Category of a ride.

    Keys used: sport_type, trainer, sub_sport (FIT profile), bike_kind (gear.ride_kind),
    dirt_distance_m, distance_m, offroad_tag.
    Order: indoor → explicit ride type (gravel/MTB/e-bike) → the bike's setting → FIT profile → road.
    """
    sport = _sport_type(activity)
    if sport == "VirtualRide" or activity.get("trainer"):
        return "indoor"
    if sport in ("GravelRide",):
        return "gravel"
    if sport in ("MountainBikeRide", "EMountainBikeRide"):
        return "mtb"
    if sport != "Ride":
        return "other"  # e-bike, velomobile, handcycle

    kind = activity.get("bike_kind") or "auto"
    sub = (activity.get("sub_sport") or "").lower()
    if kind in ("road", "gravel", "mtb", "other"):
        return kind
    if kind == "gravel_by_dirt":
        dirt, dist = activity.get("dirt_distance_m"), activity.get("distance_m")
        dirty = bool(dirt and dist and dirt / dist >= GRAVEL_DIRT_SHARE)
        return "gravel" if dirty or sub in _GRAVEL_SUB_SPORTS or activity.get("offroad_tag") else "road"
    if sub in _GRAVEL_SUB_SPORTS:
        return "gravel"
    if sub in _MTB_SUB_SPORTS:
        return "mtb"
    return "road"
