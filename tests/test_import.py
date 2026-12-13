import csv
import gzip
import io
import json
import math
import zipfile
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from garmin_fit_sdk import Encoder, Profile

from app import db
from app.config import Settings
from app.importer import runner
from app.importer.export import CsvTable, parse_csv_date, parse_number, run_import, sport_from_label
from app.importer.files import elevation_gain, parse_file
from app.importer.streams import load_streams

SETTINGS = Settings(database_path=":memory:", local_timezone="Europe/Brussels")
MESG = Profile["mesg_num"]
DEG = 2**31 / 180


# ---------------------------------------------------------------- synthetic files

def make_fit(start, seconds=600, sport="cycling", sub_sport="road", gps=True, power=True, hr=True,
             utc_offset_s=7200, manufacturer="garmin"):
    e = Encoder()
    e.on_mesg(MESG["FILE_ID"], {"type": "activity", "manufacturer": manufacturer, "product": 3121,
                                "time_created": start})
    for i in range(seconds):
        rec = {"timestamp": start + timedelta(seconds=i), "distance": i * 8.0, "enhanced_speed": 8.0,
               "enhanced_altitude": 20 + 15 * math.sin(i / 100), "cadence": 90, "temperature": 18}
        if gps:
            rec |= {"position_lat": int((51.05 + i * 7e-5) * DEG), "position_long": int(3.72 * DEG)}
        if power:
            rec["power"] = 200 + (i % 3) * 10
        if hr:
            rec["heart_rate"] = 140
        e.on_mesg(MESG["RECORD"], rec)
    end = start + timedelta(seconds=seconds)
    e.on_mesg(MESG["LAP"], {"timestamp": end, "start_time": start, "total_elapsed_time": float(seconds),
                            "total_timer_time": float(seconds), "total_distance": seconds * 8.0, "avg_power": 210})
    e.on_mesg(MESG["SESSION"], {"timestamp": end, "start_time": start, "sport": sport, "sub_sport": sub_sport,
                                "total_ascent": 123})
    fit_ts = int(end.timestamp()) - 631065600
    e.on_mesg(MESG["ACTIVITY"], {"timestamp": end, "local_timestamp": fit_ts + utc_offset_s, "num_sessions": 1})
    return e.close()


def make_gpx(start, n=300):
    pts = "".join(
        f'<trkpt lat="{50.9 + i * 1e-4:.6f}" lon="4.4"><ele>{10 + i % 7}</ele>'
        f'<time>{(start + timedelta(seconds=2 * i)).strftime("%Y-%m-%dT%H:%M:%SZ")}</time>'
        f'<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>130</gpxtpx:hr><gpxtpx:cad>85</gpxtpx:cad>'
        f'</gpxtpx:TrackPointExtension></extensions></trkpt>'
        for i in range(n)
    )
    return (
        '<?xml version="1.0"?><gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
        f'<trk><type>cycling</type><trkseg>{pts}</trkseg></trk></gpx>'
    ).encode()


def make_tcx(start, n=200):
    pts = "".join(
        f'<Trackpoint><Time>{(start + timedelta(seconds=i)).isoformat().replace("+00:00", "Z")}</Time>'
        f'<Position><LatitudeDegrees>{51 + i * 1e-4}</LatitudeDegrees><LongitudeDegrees>3.5</LongitudeDegrees></Position>'
        f'<AltitudeMeters>5</AltitudeMeters><DistanceMeters>{i * 7.5}</DistanceMeters>'
        f'<HeartRateBpm><Value>150</Value></HeartRateBpm><Cadence>80</Cadence>'
        f'<Extensions><ns3:TPX><ns3:Watts>250</ns3:Watts></ns3:TPX></Extensions></Trackpoint>'
        for i in range(n)
    )
    return (
        '\n<?xml version="1.0"?><TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2" '
        'xmlns:ns3="http://www.garmin.com/xmlschemas/ActivityExtension/v2">'
        f'<Activities><Activity Sport="Biking"><Lap><Track>{pts}</Track></Lap></Activity></Activities>'
        '</TrainingCenterDatabase>'
    ).lstrip().encode()


HEADER = ["Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description",
          "Elapsed Time", "Distance", "Max Heart Rate", "Relative Effort", "Commute", "Activity Private Note",
          "Activity Gear", "Filename", "Athlete Weight", "Bike Weight", "Elapsed Time", "Moving Time",
          "Distance", "Max Speed", "Average Speed", "Elevation Gain", "Average Watts", "Calories"]


def csv_row(aid, date, name, typ, filename, gear="", dist_m="", moving="", elev="", watts=""):
    km = f"{float(dist_m) / 1000:.2f}" if dist_m else ""
    return [aid, date, name, typ, "desc", moving, km, "", "", "false", "", gear, filename, "", "",
            moving, moving, dist_m, "", "", elev, watts, ""]


def build_export(tmp_path, as_zip=True):
    t = datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc)
    files = {
        "activities/101.fit.gz": gzip.compress(make_fit(t)),
        "activities/102.fit": make_fit(t + timedelta(days=1), sub_sport="virtual_activity", gps=False,
                                       hr=False, manufacturer="zwift"),
        "activities/103.gpx": make_gpx(datetime(2014, 6, 1, 8, 0, tzinfo=timezone.utc)),
        "activities/104.tcx.gz": gzip.compress(make_tcx(datetime(2016, 1, 3, 9, 0, tzinfo=timezone.utc))),
        "activities/105.fit": b"this is a run and must never be parsed",
        "activities/107.fit": make_fit(t + timedelta(days=2), sub_sport="gravel_cycling", power=False),
        "activities/108.fit": b"garbage",
        "activities/109.fit": make_fit(t + timedelta(days=3), sport="running", sub_sport="generic"),
    }
    rows = [
        csv_row(101, "May 1, 2026, 6:00:00 AM", "Morning Ride", "Ride", "activities/101.fit.gz", "Canyon Ultimate",
                dist_m="4800.0", moving="600", elev="150", watts="210"),
        csv_row(102, "May 2, 2026, 6:00:00 AM", "Zwift - Watopia", "Virtual Ride", "activities/102.fit"),
        csv_row(103, "Jun 1, 2014, 8:00:00 AM", "Old ride", "Ride", "activities/103.gpx"),
        csv_row(104, "Jan 3, 2016, 9:00:00 AM", "TCX ride", "Ride", "activities/104.tcx.gz"),
        csv_row(105, "May 2, 2026, 5:00:00 PM", "Evening Run", "Run", "activities/105.fit"),
        csv_row(106, "Mar 3, 2020, 10:00:00 AM", "Manual ride", "Ride", "", dist_m="30000", moving="3600"),
        csv_row(107, "May 3, 2026, 6:00:00 AM", "Gravel (localised type)", "Fietsrit", "activities/107.fit"),
        csv_row(108, "May 4, 2026, 6:00:00 AM", "Broken file", "Ride", "activities/108.fit"),
        csv_row(109, "May 4, 2026, 7:00:00 AM", "Localised run", "Hardlopen", "activities/109.fit"),
        csv_row(110, "May 5, 2026, 7:00:00 AM", "Missing file", "Ride", "activities/110.fit"),
    ]
    buf = io.StringIO()
    csv.writer(buf).writerows([HEADER, *rows])
    files["activities.csv"] = buf.getvalue().encode()
    files["bikes.csv"] = b"Bike Name,Bike Brand,Bike Model,Bike Default Sport Types\nCanyon Ultimate,Canyon,Ultimate CF SL,\n"
    files["profile.csv"] = b"Athlete ID,Email Address,First Name,Last Name,Weight\n42,me@example.com,Eddy,M,72.5\n"

    if as_zip:
        path = tmp_path / "export_42.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return path
    root = tmp_path / "export_42"
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    db.migrate(c)
    yield c
    c.close()


# ---------------------------------------------------------------- unit tests

def test_parse_number_and_date():
    assert parse_number("1,234.5") == 1234.5
    assert parse_number("1.234,5") == 1234.5
    assert parse_number("42,7") == 42.7
    assert parse_number("") is None
    assert parse_csv_date("May 1, 2026, 6:00:00 AM") == datetime(2026, 5, 1, 6, tzinfo=timezone.utc)
    assert parse_csv_date("1 mei 2026") is None


def test_sport_labels():
    assert sport_from_label("Virtual Ride") == "VirtualRide"
    assert sport_from_label("E-Bike Ride") == "EBikeRide"
    assert sport_from_label("GravelRide") == "GravelRide"
    assert sport_from_label("Run") == "skip"
    assert sport_from_label("Fietsrit") is None


def test_csv_duplicate_columns():
    t = CsvTable(b"A,Distance,Distance\n1,4.80,4800.0\n")
    row = t.rows[0]
    assert t.first(row, "distance") == "4.80" and t.last(row, "Distance") == "4800.0"
    assert t.as_dict(row) == {"A": "1", "Distance": "4.80", "Distance (2)": "4800.0"}


def test_parse_fit_streams_and_offset():
    start = datetime(2026, 5, 1, 6, tzinfo=timezone.utc)
    ride = parse_file("x.fit", make_fit(start, seconds=120))
    assert ride.start_time == start and ride.utc_offset_s == 7200
    assert ride.sport == "cycling" and ride.sub_sport == "road"
    assert ride.streams["time"][-1] == 119
    assert ride.streams["latlng"].shape == (120, 2)
    assert abs(ride.streams["latlng"][0, 0] - 51.05) < 1e-6
    assert ride.has_power and ride.has_heartrate and ride.has_gps
    s = ride.summary()
    assert s["elevation_gain_m"] == 123            # FIT session total_ascent wins
    assert abs(s["average_watts"] - 210) < 1
    assert ride.laps[0]["avg_watts"] == 210


def test_parse_gpx_and_tcx():
    gpx = parse_file("a.gpx", make_gpx(datetime(2014, 6, 1, tzinfo=timezone.utc), n=100))
    assert gpx.sport == "cycling" and gpx.streams["heartrate"][0] == 130
    assert gpx.streams["time"][-1] == 198
    assert 1050 < gpx.summary()["distance_m"] < 1150  # 99 × ~11.1 m
    tcx = parse_file("b.tcx.gz", gzip.compress(make_tcx(datetime(2016, 1, 3, tzinfo=timezone.utc), n=50)))
    assert tcx.sport == "biking" and tcx.streams["watts"][0] == 250 and tcx.streams["heartrate"][0] == 150


def test_elevation_gain_ignores_noise():
    noise = np.array([10, 10.5, 10, 10.6, 10.1] * 20, dtype=float)
    assert elevation_gain(noise) == 0
    assert elevation_gain(np.array([0, 5, 10, 8, 20], dtype=float)) == 20


# ---------------------------------------------------------------- full import

@pytest.mark.parametrize("as_zip", [True, False])
def test_import_export(conn, tmp_path, as_zip):
    path = build_export(tmp_path, as_zip)
    stats = run_import(conn, path, SETTINGS, workers=1)

    assert stats.total == 10
    assert stats.imported == 6          # 101, 102, 103, 104, 106 (manual), 107 (decided by FIT file)
    assert stats.skipped_other == 2     # Run (by label, file not read) + localised run (by file)
    assert stats.failed == 2            # broken 108 + missing 110
    assert stats.unknown_types == {"Hardlopen"}

    rides = {r["strava_id"]: dict(r) for r in conn.execute("SELECT * FROM activities")}
    assert set(rides) == {101, 102, 103, 104, 106, 107}

    road = rides[101]
    assert (road["sport_type"], road["category"]) == ("Ride", "road")
    assert road["distance_m"] == 4800.0 and road["elevation_gain_m"] == 150 and road["average_watts"] == 210
    assert road["start_date"] == "2026-05-01T06:00:00Z"
    assert road["start_date_local"] == "2026-05-01T08:00:00" and road["timezone"] == "UTC+02:00"
    assert road["gear_id"] == "Canyon Ultimate" and road["has_power"] and road["has_gps"]
    assert road["kilojoules"] > 0

    zwift = rides[102]
    assert (zwift["sport_type"], zwift["category"], zwift["trainer"]) == ("VirtualRide", "indoor", 1)
    assert not zwift["has_gps"] and not zwift["has_heartrate"]

    assert rides[103]["start_date_local"] == "2014-06-01T10:00:00"  # GPX: Europe/Brussels (CEST)
    assert rides[103]["category"] == "road" and rides[103]["distance_m"] > 3000
    assert rides[104]["average_watts"] == 250

    manual = rides[106]
    assert manual["distance_m"] == 30000 and manual["source_file"] is None
    assert conn.execute("SELECT COUNT(*) FROM streams WHERE activity_id = ?", (manual["id"],)).fetchone()[0] == 0
    assert road["source"] == "archive" and len(road["file_sha256"]) == 64

    assert (rides[107]["sport_type"], rides[107]["category"]) == ("GravelRide", "gravel")
    assert not rides[107]["has_power"] and rides[107]["average_watts"] is None

    streams = load_streams(conn, road["id"])
    assert streams["watts"].shape == (600,) and streams["latlng"].shape == (600, 2)

    detail = conn.execute("SELECT * FROM activity_detail WHERE activity_id = ?", (road["id"],)).fetchone()
    assert detail["description"] == "desc" and detail["device_name"] == "garmin edge_530"
    assert json.loads(detail["laps_json"])[0]["distance_m"] == 4800

    assert conn.execute("SELECT brand_name FROM gear WHERE id = 'Canyon Ultimate'").fetchone()[0] == "Canyon"
    athlete = conn.execute("SELECT firstname, weight, raw_json FROM athlete").fetchone()
    assert athlete["firstname"] == "Eddy" and athlete["weight"] == 72.5
    assert "example.com" not in athlete["raw_json"]  # e-mail not stored

    # Second import: everything known is skipped, nothing duplicated.
    again = run_import(conn, path, SETTINGS, workers=1)
    assert again.imported == 0 and again.skipped_known == 6
    assert conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 6

    forced = run_import(conn, path, SETTINGS, workers=1, force=True)
    assert forced.imported == 6 and forced.skipped_duplicate == 0
    assert conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0] == 6
    new_id = conn.execute("SELECT id FROM activities WHERE strava_id = 101").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM streams WHERE activity_id = ?", (new_id,)).fetchone()[0] == len(streams)


def test_import_with_worker_processes(conn, tmp_path):
    stats = run_import(conn, build_export(tmp_path), SETTINGS, workers=2)
    assert stats.imported == 6 and stats.failed == 2


def test_runner_records_run_and_bad_path(conn, tmp_path):
    run_id = runner.execute(conn, str(build_export(tmp_path)), SETTINGS, workers=1)
    run = runner.run_dict(conn.execute("SELECT * FROM import_runs WHERE id = ?", (run_id,)).fetchone())
    assert run["status"] == "done" and run["imported"] == 6 and len(run["errors"]) == 2
    assert "Hardlopen" in run["message"]

    bad = runner.execute(conn, str(tmp_path / "nope.zip"), SETTINGS, workers=1)
    row = conn.execute("SELECT status, message FROM import_runs WHERE id = ?", (bad,)).fetchone()
    assert row["status"] == "failed" and "not found" in row["message"]
