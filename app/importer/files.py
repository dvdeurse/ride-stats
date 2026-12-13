"""Parse ride files (FIT / GPX / TCX, optionally gzipped) into streams + a summary.

Everything here is pure (bytes in, data out) so it can run in worker processes.
"""

from __future__ import annotations

import gzip
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

SEMICIRCLE_TO_DEG = 180.0 / 2**31
FIT_EPOCH_S = 631065600  # 1989-12-31T00:00:00Z

# A sample counts as "moving" above this speed (m/s), ~1.8 km/h.
MOVING_SPEED = 0.5
# Gaps longer than this (s) are pauses: they don't add to moving time.
MAX_SAMPLE_GAP = 10


class FileParseError(Exception):
    pass


@dataclass
class ParsedRide:
    start_time: datetime                       # aware, UTC
    utc_offset_s: int | None = None            # from the FIT activity message, if any
    sport: str | None = None                   # FIT sport / TCX Sport / GPX type, lower-case
    sub_sport: str | None = None
    device_name: str | None = None
    laps: list[dict] = field(default_factory=list)
    streams: dict[str, np.ndarray] = field(default_factory=dict)
    session: dict = field(default_factory=dict)  # FIT session totals (fallback values)

    @property
    def has_gps(self) -> bool:
        return "latlng" in self.streams

    @property
    def has_power(self) -> bool:
        w = self.streams.get("watts")
        return w is not None and bool(np.nanmax(w) > 0)

    @property
    def has_heartrate(self) -> bool:
        return "heartrate" in self.streams

    def summary(self) -> dict:
        """Summary values computed from the streams (used when activities.csv lacks them)."""
        return summarize(self.streams, self.session)


# ---------------------------------------------------------------- helpers

def maybe_gunzip(data: bytes) -> bytes:
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


def detect_format(name: str) -> str:
    n = name.lower().removesuffix(".gz")
    for ext in ("fit", "gpx", "tcx"):
        if n.endswith("." + ext):
            return ext
    raise FileParseError(f"Unsupported file type: {name}")


def parse_file(name: str, data: bytes) -> ParsedRide:
    fmt = detect_format(name)
    data = maybe_gunzip(data)
    ride = {"fit": parse_fit, "gpx": parse_gpx, "tcx": parse_tcx}[fmt](data)
    if "time" not in ride.streams or len(ride.streams["time"]) < 2:
        raise FileParseError("File contains no track data")
    return ride


def _build_streams(times: list[datetime], cols: dict[str, list]) -> tuple[datetime, dict[str, np.ndarray]]:
    """Turn per-sample lists (None = missing) into numpy streams, sorted by time."""
    order = sorted(range(len(times)), key=times.__getitem__)
    t0 = times[order[0]]
    streams: dict[str, np.ndarray] = {
        "time": np.array([(times[i] - t0).total_seconds() for i in order], dtype=np.int32)
    }
    lat, lng = cols.pop("lat", None), cols.pop("lng", None)
    if lat and any(v is not None for v in lat):
        ll = np.array([[lat[i], lng[i]] if lat[i] is not None and lng[i] is not None else [np.nan, np.nan]
                       for i in order], dtype=np.float64)
        streams["latlng"] = ll
    if "heartrate" in cols:  # 0 bpm means "no strap" (Zwift and others)
        cols["heartrate"] = [v if v and v > 0 else None for v in cols["heartrate"]]
    for key, values in cols.items():
        if any(v is not None for v in values):
            streams[key] = np.array([np.nan if values[i] is None else values[i] for i in order], dtype=np.float32)
    return t0, streams


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _float(text: str | None) -> float | None:
    try:
        return float(text) if text not in (None, "") else None
    except ValueError:
        return None


def _parse_xml_time(text: str) -> datetime:
    dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- FIT

def parse_fit(data: bytes) -> ParsedRide:
    from garmin_fit_sdk import Decoder, Stream

    decoder = Decoder(Stream.from_byte_array(bytearray(data)))
    if not decoder.is_fit():
        raise FileParseError("Not a FIT file")
    # Many devices write slightly broken files: don't reject on CRC, take what decodes.
    msgs, errors = decoder.read(enable_crc_check=False)
    records = [r for r in msgs.get("record_mesgs", []) if isinstance(r.get("timestamp"), datetime)]
    if not records:
        raise FileParseError(f"No records in FIT file ({errors[0] if errors else 'empty'})")

    times = [r["timestamp"] for r in records]

    def col(*keys, scale=1.0):
        out = []
        for r in records:
            v = next((r[k] for k in keys if r.get(k) is not None), None)
            out.append(v * scale if isinstance(v, (int, float)) else None)
        return out

    cols = {
        "lat": col("position_lat", scale=SEMICIRCLE_TO_DEG),
        "lng": col("position_long", scale=SEMICIRCLE_TO_DEG),
        "altitude": col("enhanced_altitude", "altitude"),
        "distance": col("distance"),
        "velocity": col("enhanced_speed", "speed"),
        "heartrate": col("heart_rate"),
        "cadence": col("cadence"),
        "watts": col("power"),
        "temp": col("temperature"),
    }
    t0, streams = _build_streams(times, cols)

    sessions = msgs.get("session_mesgs", [])
    session = next((s for s in sessions if s.get("sport") in ("cycling", "e_biking")), sessions[0] if sessions else {})

    offset = None
    act = (msgs.get("activity_mesgs") or [{}])[0]
    if isinstance(act.get("local_timestamp"), int) and isinstance(act.get("timestamp"), datetime):
        raw_offset = act["local_timestamp"] - (act["timestamp"].timestamp() - FIT_EPOCH_S)
        if abs(raw_offset) <= 14 * 3600:
            offset = int(round(raw_offset / 900) * 900)  # whole quarter hours

    file_id = (msgs.get("file_id_mesgs") or [{}])[0]
    maker = file_id.get("manufacturer")
    product = file_id.get("garmin_product") or file_id.get("product_name") or file_id.get("product")
    device = " ".join(str(x) for x in (maker, product) if x not in (None, "")) or None

    laps = []
    for lap in msgs.get("lap_mesgs", []):
        start = lap.get("start_time")
        laps.append({
            "start_offset_s": int((start - t0).total_seconds()) if isinstance(start, datetime) else None,
            "elapsed_s": lap.get("total_elapsed_time"),
            "moving_s": lap.get("total_timer_time"),
            "distance_m": lap.get("total_distance"),
            "avg_watts": lap.get("avg_power"),
            "max_watts": lap.get("max_power"),
            "normalized_watts": lap.get("normalized_power"),
            "avg_hr": lap.get("avg_heart_rate"),
            "max_hr": lap.get("max_heart_rate"),
            "avg_cadence": lap.get("avg_cadence"),
            "ascent_m": lap.get("total_ascent"),
            "trigger": lap.get("lap_trigger"),
        })

    return ParsedRide(
        start_time=t0.astimezone(timezone.utc),
        utc_offset_s=offset,
        sport=str(session.get("sport") or "") or None,
        sub_sport=str(session.get("sub_sport") or "") or None,
        device_name=device,
        laps=laps,
        streams=streams,
        session={k: session.get(k) for k in ("total_ascent", "total_timer_time", "total_distance", "total_calories")},
    )


# ---------------------------------------------------------------- GPX

def parse_gpx(data: bytes) -> ParsedRide:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise FileParseError(f"Invalid GPX: {e}") from e

    sport = None
    for el in root.iter():
        if _local(el.tag) == "type" and el.text:
            sport = el.text.strip().lower()
            break

    times, cols = [], {k: [] for k in ("lat", "lng", "altitude", "heartrate", "cadence", "watts", "temp")}
    for pt in root.iter():
        if _local(pt.tag) != "trkpt":
            continue
        vals = {"lat": _float(pt.get("lat")), "lng": _float(pt.get("lon"))}
        t = None
        for child in pt.iter():
            name = _local(child.tag)
            if name == "time" and child.text:
                t = _parse_xml_time(child.text)
            elif name == "ele":
                vals["altitude"] = _float(child.text)
            elif name == "hr":
                vals["heartrate"] = _float(child.text)
            elif name == "cad":
                vals["cadence"] = _float(child.text)
            elif name in ("power", "PowerInWatts"):
                vals["watts"] = _float(child.text)
            elif name in ("atemp", "temp"):
                vals["temp"] = _float(child.text)
        if t is None:
            continue
        times.append(t)
        for k in cols:
            cols[k].append(vals.get(k))
    if not times:
        raise FileParseError("No timestamped track points in GPX")

    t0, streams = _build_streams(times, cols)
    if "latlng" in streams:
        streams["distance"] = cumulative_distance(streams["latlng"]).astype(np.float32)
    return ParsedRide(start_time=t0.astimezone(timezone.utc), sport=sport, streams=streams)


# ---------------------------------------------------------------- TCX

def parse_tcx(data: bytes) -> ParsedRide:
    try:
        root = ET.fromstring(data.lstrip())  # some TCX files start with whitespace
    except ET.ParseError as e:
        raise FileParseError(f"Invalid TCX: {e}") from e

    sport = None
    for el in root.iter():
        if _local(el.tag) == "Activity":
            sport = (el.get("Sport") or "").lower() or None
            break

    times, cols = [], {k: [] for k in ("lat", "lng", "altitude", "distance", "velocity", "heartrate", "cadence", "watts")}
    for tp in root.iter():
        if _local(tp.tag) != "Trackpoint":
            continue
        vals, t = {}, None
        for child in tp.iter():
            name = _local(child.tag)
            if name == "Time" and child.text:
                t = _parse_xml_time(child.text)
            elif name == "LatitudeDegrees":
                vals["lat"] = _float(child.text)
            elif name == "LongitudeDegrees":
                vals["lng"] = _float(child.text)
            elif name == "AltitudeMeters":
                vals["altitude"] = _float(child.text)
            elif name == "DistanceMeters":
                vals["distance"] = _float(child.text)
            elif name == "Value":  # only HeartRateBpm has a Value child in a Trackpoint
                vals["heartrate"] = _float(child.text)
            elif name == "Cadence":
                vals["cadence"] = _float(child.text)
            elif name == "Speed":
                vals["velocity"] = _float(child.text)
            elif name == "Watts":
                vals["watts"] = _float(child.text)
        if t is None:
            continue
        times.append(t)
        for k in cols:
            cols[k].append(vals.get(k))
    if not times:
        raise FileParseError("No timestamped track points in TCX")

    t0, streams = _build_streams(times, cols)
    if "distance" not in streams and "latlng" in streams:
        streams["distance"] = cumulative_distance(streams["latlng"]).astype(np.float32)
    return ParsedRide(start_time=t0.astimezone(timezone.utc), sport=sport, streams=streams)


def sport_from_file(ride: ParsedRide) -> str | None:
    sport, sub = (ride.sport or "").lower(), (ride.sub_sport or "").lower()
    if sport == "e_biking":
        return "EMountainBikeRide" if "mountain" in sub else "EBikeRide"
    if sport == "cycling":
        return {
            "virtual_activity": "VirtualRide", "gravel_cycling": "GravelRide", "mountain": "MountainBikeRide",
            "downhill": "MountainBikeRide", "cyclocross": "GravelRide", "e_bike_fitness": "EBikeRide",
            "e_bike_mountain": "EMountainBikeRide", "hand_cycling": "Handcycle",
        }.get(sub, "Ride")
    if sport in ("biking", "cycling", "ride", "1") or any(k in sport for k in ("cycl", "bik", "ride")):
        return "Ride"  # TCX 'Biking', GPX <type>
    return None


def is_indoor_file(ride: ParsedRide) -> bool:
    return (ride.sub_sport or "") in ("indoor_cycling", "virtual_activity", "spin") or not ride.has_gps


# ---------------------------------------------------------------- summary

def cumulative_distance(latlng: np.ndarray) -> np.ndarray:
    """Haversine distance along the track (m); gaps (NaN) add nothing."""
    lat, lng = np.radians(latlng[:, 0]), np.radians(latlng[:, 1])
    dlat, dlng = np.diff(lat), np.diff(lng)
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:-1]) * np.cos(lat[1:]) * np.sin(dlng / 2) ** 2
    d = 2 * 6371008.8 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
    return np.concatenate([[0.0], np.cumsum(np.nan_to_num(d))])


def elevation_gain(altitude: np.ndarray, threshold: float = 2.0) -> float:
    """Total ascent with a small hysteresis to ignore barometric/GPS noise."""
    alt = altitude[~np.isnan(altitude)]
    if alt.size < 2:
        return 0.0
    gain, ref = 0.0, float(alt[0])
    for a in alt[1:]:
        if a > ref + threshold:
            gain += a - ref
            ref = float(a)
        elif a < ref - threshold:
            ref = float(a)
    return gain


def _nanmean(x: np.ndarray | None) -> float | None:
    if x is None or np.all(np.isnan(x)):
        return None
    return float(np.nanmean(x))


def _nanmax(x: np.ndarray | None) -> float | None:
    if x is None or np.all(np.isnan(x)):
        return None
    return float(np.nanmax(x))


def summarize(streams: dict[str, np.ndarray], session: dict | None = None) -> dict:
    session = session or {}
    t = streams["time"].astype(np.float64)
    dt = np.diff(t, prepend=t[0])
    dt[dt > MAX_SAMPLE_GAP] = 0  # pauses / auto-pause gaps

    speed, watts, cad = streams.get("velocity"), streams.get("watts"), streams.get("cadence")
    if speed is not None:
        moving = np.nan_to_num(speed) > MOVING_SPEED
    elif watts is not None or cad is not None:  # indoor without speed
        moving = (np.nan_to_num(watts) > 0 if watts is not None else False) | \
                 (np.nan_to_num(cad) > 0 if cad is not None else False)
    else:
        moving = np.ones_like(t, dtype=bool)
    moving_time = float(dt[moving].sum())

    dist = streams.get("distance")
    distance = _nanmax(dist) if dist is not None else session.get("total_distance")

    alt = streams.get("altitude")
    if session.get("total_ascent") is not None:
        gain = float(session["total_ascent"])
    else:
        gain = elevation_gain(alt.astype(np.float64)) if alt is not None else None

    avg_watts = kj = None
    if watts is not None and np.nanmax(watts) > 0:
        w = np.nan_to_num(watts).astype(np.float64)
        kj = float((w * dt).sum() / 1000)
        avg_watts = float((w * dt).sum() / dt.sum()) if dt.sum() else None

    pedalling = cad[np.nan_to_num(cad) > 0] if cad is not None else None
    return {
        "distance_m": distance,
        "moving_time_s": int(round(moving_time)),
        "elapsed_time_s": int(t[-1] - t[0]),
        "elevation_gain_m": gain,
        "average_speed": distance / moving_time if distance and moving_time else None,
        "max_speed": _nanmax(speed),
        "average_watts": avg_watts,
        "max_watts": _nanmax(watts) if avg_watts else None,
        "kilojoules": kj,
        "average_heartrate": _nanmean(streams.get("heartrate")),
        "max_heartrate": _nanmax(streams.get("heartrate")),
        "average_cadence": _nanmean(pedalling) if pedalling is not None and pedalling.size else None,
        "average_temp": _nanmean(streams.get("temp")),
        "calories": session.get("total_calories"),
    }


def endpoints(streams: dict[str, np.ndarray]) -> tuple[float | None, ...]:
    """(start_lat, start_lng, end_lat, end_lng) from the first/last valid GPS fix."""
    ll = streams.get("latlng")
    if ll is None:
        return (None, None, None, None)
    valid = ll[~np.isnan(ll).any(axis=1)]
    if not len(valid):
        return (None, None, None, None)
    return (float(valid[0, 0]), float(valid[0, 1]), float(valid[-1, 0]), float(valid[-1, 1]))


def is_finite(x) -> bool:
    return x is not None and not (isinstance(x, float) and math.isnan(x))
