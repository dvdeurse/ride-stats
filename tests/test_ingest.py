import gzip
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app import db
from app.config import Settings
from app.importer import folder, ingest
from app.importer.export import run_import
from tests.test_import import build_export, make_fit, make_gpx

T0 = datetime(2026, 6, 1, 7, 0, tzinfo=timezone.utc)


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=tmp_path / "test.db", local_timezone="Europe/Brussels",
                    watch_dir=tmp_path / "inbox", files_dir=tmp_path / "files")


@pytest.fixture
def conn(settings):
    c = db.connect(settings.database_path)
    db.migrate(c)
    yield c
    c.close()


def count(conn):
    return conn.execute("SELECT COUNT(*) FROM activities").fetchone()[0]


def upload(conn, settings, name, data):
    return ingest.ingest_file(conn, name, data, settings, source="upload")


# ---------------------------------------------------------------- duplicates

def test_upload_and_duplicates(conn, settings):
    fit = make_fit(T0, seconds=1800)
    r = upload(conn, settings, "Morning_Ride.fit", fit)
    assert r["status"] == "added"
    row = conn.execute("SELECT * FROM activities").fetchone()
    assert row["name"] == "Morning Ride" and row["source"] == "upload" and row["category"] == "road"
    assert (settings.files_dir / f"{row['file_sha256']}.fit.gz").exists()

    # exact same file, and the same file gzipped → same content hash
    assert upload(conn, settings, "copy.fit", fit)["status"] == "duplicate"
    assert upload(conn, settings, "copy.fit.gz", gzip.compress(fit))["status"] == "duplicate"
    # another recording of the same ride (other device, starts 30 s later) → overlap
    other = make_fit(T0 + timedelta(seconds=30), seconds=1700, manufacturer="zwift")
    r = upload(conn, settings, "zwift.fit", other)
    assert r["status"] == "duplicate" and "Overlaps with" in r["message"]
    # a short ride fully inside an existing one
    assert upload(conn, settings, "part.fit", make_fit(T0 + timedelta(minutes=10), seconds=300))["status"] == "duplicate"
    # same ride as GPX
    assert upload(conn, settings, "ride.gpx", make_gpx(T0, n=900))["status"] == "duplicate"
    assert count(conn) == 1


def test_back_to_back_rides_are_not_duplicates(conn, settings):
    assert upload(conn, settings, "a.fit", make_fit(T0, seconds=1800))["status"] == "added"
    # starts when the first ends (plus 2 min coffee stop): a different ride
    assert upload(conn, settings, "b.fit", make_fit(T0 + timedelta(minutes=32), seconds=1800))["status"] == "added"
    assert count(conn) == 2


def test_rejects(conn, settings):
    assert upload(conn, settings, "run.fit", make_fit(T0, sport="running", sub_sport="generic"))["status"] == "not_a_ride"
    assert upload(conn, settings, "junk.fit", b"not a fit file")["status"] == "error"
    assert upload(conn, settings, "photo.jpg", b"\xff\xd8")["status"] == "error"
    assert count(conn) == 0


def test_meaningless_filename_gets_generic_name(conn, settings):
    upload(conn, settings, "16234567890.fit", make_fit(T0, gps=False, sub_sport="virtual_activity"))
    assert conn.execute("SELECT name, category FROM activities").fetchone()[:] == ("Morning Virtual Ride", "indoor")


def test_archive_skips_rides_already_uploaded(conn, settings, tmp_path):
    # Ride 101 of the synthetic archive starts at 2026-05-01 06:00 UTC and lasts 600 s.
    upload(conn, settings, "downloaded.fit", make_fit(datetime(2026, 5, 1, 6, 0, 10, tzinfo=timezone.utc), seconds=590))
    stats = run_import(conn, build_export(tmp_path), settings, workers=1)
    assert stats.imported == 5 and stats.skipped_duplicate == 1
    assert count(conn) == 6
    # the uploaded ride is kept and gets the archive's Strava id (for the link)
    assert stats.linked == 1
    assert conn.execute("SELECT source FROM activities WHERE strava_id = 101").fetchone()[0] == "upload"


def test_concurrent_uploads_store_one(settings, conn):
    fit = make_fit(T0, seconds=600)
    results = []

    def go():
        c = db.connect(settings.database_path)
        results.append(upload(c, settings, "x.fit", fit)["status"])
        c.close()

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["added", "duplicate", "duplicate", "duplicate"]
    assert count(conn) == 1


# ---------------------------------------------------------------- delete + tombstones

def test_delete_keeps_ride_out_of_automatic_imports(conn, settings, tmp_path):
    fit = make_fit(T0, seconds=1200)
    ride_id = upload(conn, settings, "ride.fit", fit)["activity_id"]
    sha = conn.execute("SELECT file_sha256 FROM activities").fetchone()[0]

    assert ingest.delete_ride(conn, ride_id, settings)
    assert count(conn) == 0
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 0
    assert not (settings.files_dir / f"{sha}.fit.gz").exists()
    assert not ingest.delete_ride(conn, ride_id, settings)  # already gone

    # The watched folder doesn't bring it back — not even as another recording of the same ride.
    settings.watch_dir.mkdir()
    (settings.watch_dir / "ride.fit").write_bytes(fit)
    (settings.watch_dir / "zwift.fit").write_bytes(make_fit(T0 + timedelta(seconds=20), seconds=1100, manufacturer="zwift"))
    assert folder.scan(conn, settings) == {"deleted": 2}
    assert count(conn) == 0

    # An explicit upload restores it and clears the tombstone.
    assert upload(conn, settings, "ride.fit", fit)["status"] == "added"
    assert conn.execute("SELECT COUNT(*) FROM deleted_rides").fetchone()[0] == 0


def test_deleted_archive_ride_not_reimported(conn, settings, tmp_path):
    path = build_export(tmp_path)
    run_import(conn, path, settings, workers=1)
    rid = conn.execute("SELECT id FROM activities WHERE strava_id = 101").fetchone()[0]
    ingest.delete_ride(conn, rid, settings)
    again = run_import(conn, path, settings, workers=1, force=True)
    assert again.skipped_duplicate == 1 and count(conn) == 5


# ---------------------------------------------------------------- watched folder

def test_folder_scan(conn, settings):
    inbox = settings.watch_dir
    (inbox / "2026" / "june").mkdir(parents=True)
    (inbox / "a.fit").write_bytes(make_fit(T0, seconds=600))
    (inbox / "2026" / "june" / "b.fit.gz").write_bytes(gzip.compress(make_fit(T0 + timedelta(days=1), seconds=600)))
    (inbox / ".hidden.fit").write_bytes(make_fit(T0 + timedelta(days=2), seconds=600))
    (inbox / "notes.txt").write_text("hello")
    (inbox / "run.fit").write_bytes(make_fit(T0 + timedelta(days=3), sport="running", sub_sport="generic"))

    assert folder.scan(conn, settings) == {"added": 2, "not_a_ride": 1}
    assert count(conn) == 2
    assert folder.scan(conn, settings) == {}  # unchanged files are not read again
    assert {r["file"] for r in folder.recent(conn, inbox)} == {"a.fit", "2026/june/b.fit.gz", "run.fit"}
    src = conn.execute("SELECT source, source_file FROM activities WHERE source_file LIKE '%a.fit'").fetchone()
    assert src["source"] == "folder" and src["source_file"] == str(inbox / "a.fit")

    # an uploaded copy of a folder ride is refused
    assert upload(conn, settings, "a.fit", (inbox / "a.fit").read_bytes())["status"] == "duplicate"


# ---------------------------------------------------------------- migration

def test_migration_from_v1_keeps_rides(tmp_path):
    c = db.connect(tmp_path / "old.db")
    c.executescript(f"BEGIN;\n{db.MIGRATIONS[0]}\nPRAGMA user_version = 1;\nCOMMIT;")
    c.execute("INSERT INTO activities (id, sport_type, category, start_date, start_date_local, elapsed_time_s, raw_json) "
              "VALUES (987654321, 'Ride', 'road', '2026-01-01T08:00:00Z', '2026-01-01T09:00:00', 3600, '{}')")
    c.commit()
    assert db.migrate(c) == len(db.MIGRATIONS)
    r = c.execute("SELECT strava_id, source, start_ts, end_ts FROM activities").fetchone()
    expected = int(datetime(2026, 1, 1, 8, tzinfo=timezone.utc).timestamp())
    assert tuple(r) == (987654321, "archive", expected, expected + 3600)
    c.close()


# ---------------------------------------------------------------- categories per bike, Strava link

def small_export(tmp_path, rides, bikes):
    """rides: (strava_id, start, name, bike, dirt_m, tag, fit_kwargs)"""
    import csv, io, zipfile
    header = ["Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Gear", "Filename",
              "Distance", "Distance", "Dirt Distance", "Tag"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    files_ = {}
    for sid, start, name, bike, dirt, tag, kw in rides:
        fn = f"activities/{sid}.fit"
        files_[fn] = make_fit(start, seconds=600, **kw)
        w.writerow([sid, start.strftime("%b %d, %Y, %I:%M:%S %p"), name, "Ride", bike, fn, "4.80", "4800.0", dirt, tag])
    bike_csv = "Bike Name,Bike Brand,Bike Model,Bike Default Sport Types\n" + "".join(f"{b},,,{t}\n" for b, t in bikes)
    path = tmp_path / "small.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("activities.csv", buf.getvalue())
        z.writestr("bikes.csv", bike_csv)
        for fn, data in files_.items():
            z.writestr(fn, data)
    return path


def test_categorize_rules():
    from app.cycling import categorize
    base = {"sport_type": "Ride", "distance_m": 50_000}
    gbd = base | {"bike_kind": "gravel_by_dirt"}
    assert categorize(gbd | {"dirt_distance_m": 5_000}) == "gravel"       # 10 %
    assert categorize(gbd | {"dirt_distance_m": 1_000}) == "road"         # 2 %
    assert categorize(gbd | {"dirt_distance_m": 0, "sub_sport": "gravel_cycling"}) == "gravel"
    assert categorize(gbd | {"offroad_tag": 1}) == "gravel"
    assert categorize(gbd | {"trainer": 1, "dirt_distance_m": 9e9}) == "indoor"
    assert categorize(base | {"bike_kind": "mtb"}) == "mtb"
    assert categorize(base | {"sub_sport": "gravel_cycling"}) == "gravel"  # auto: device profile
    assert categorize(base | {"sub_sport": "road", "dirt_distance_m": 40_000}) == "road"  # auto ignores dirt
    assert categorize({"sport_type": "GravelRide", "bike_kind": "road"}) == "gravel"     # explicit type wins


def test_gravel_bike_and_skipped_bike(conn, settings, tmp_path):
    t = T0
    path = small_export(tmp_path, [
        (1, t, "Gravelritje", "Yoeleo G21", "1200.0", "riding", {}),
        (2, t + timedelta(days=1), "Wegrit op de gravelfiets", "Yoeleo G21", "50.0", "riding", {}),
        (3, t + timedelta(days=2), "Afternoon Ride", "Yoeleo G21", "0.0", "riding|offroad", {}),
        (4, t + timedelta(days=3), "Bianchi", "Bianchi", "300.0", "riding", {}),
        (5, t + timedelta(days=4), "Met de kinderen", "Gezinsfiets", "", "riding", {}),
    ], bikes=[("Yoeleo G21", "Gravel Ride"), ("Bianchi", ""), ("Gezinsfiets", "")])
    run_import(conn, path, settings, workers=1)
    cats = dict(conn.execute("SELECT name, category FROM activities").fetchall())
    assert cats == {"Gravelritje": "gravel", "Wegrit op de gravelfiets": "road", "Afternoon Ride": "gravel",
                    "Bianchi": "road", "Met de kinderen": "road"}
    assert conn.execute("SELECT ride_kind FROM gear WHERE id = 'Yoeleo G21'").fetchone()[0] == "gravel_by_dirt"

    # Skip the family bike: its rides go, and a re-import leaves them out.
    assert ingest.set_bike_kind(conn, "Gezinsfiets", "skip", settings) == {"deleted": 1}
    again = run_import(conn, path, settings, workers=1, force=True)
    assert again.skipped_bike == 1 and count(conn) == 4

    # Bianchi always gravel → recategorised in place.
    assert ingest.set_bike_kind(conn, "Bianchi", "gravel", settings) == {"recategorized": 1}
    assert conn.execute("SELECT category FROM activities WHERE gear_id = 'Bianchi'").fetchone()[0] == "gravel"


def test_archive_links_uploaded_ride_to_strava(conn, settings, tmp_path):
    r = upload(conn, settings, "Gravelritje.fit", make_fit(T0 + timedelta(seconds=5), seconds=590))
    path = small_export(tmp_path, [(777123456, T0, "Gravelritje", "Yoeleo G21", "1200.0", "riding", {})],
                        bikes=[("Yoeleo G21", "Gravel Ride")])
    stats = run_import(conn, path, settings, workers=1)
    assert stats.imported == 0 and stats.linked == 1
    row = conn.execute("SELECT * FROM activities").fetchone()
    assert row["id"] == r["activity_id"] and row["source"] == "upload"
    assert (row["strava_id"], row["gear_id"], row["category"]) == (777123456, "Yoeleo G21", "gravel")
    # second run: nothing new to link
    assert run_import(conn, path, settings, workers=1).skipped_known == 1


def test_manual_strava_link(conn, settings):
    a = upload(conn, settings, "a.fit", make_fit(T0, seconds=600))["activity_id"]
    b = upload(conn, settings, "b.fit", make_fit(T0 + timedelta(days=1), seconds=600))["activity_id"]
    ingest.link_strava(conn, a, 123456789)
    assert conn.execute("SELECT strava_id FROM activities WHERE id = ?", (a,)).fetchone()[0] == 123456789
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        ingest.link_strava(conn, b, 123456789)
    ingest.link_strava(conn, a, None)
    assert conn.execute("SELECT strava_id FROM activities WHERE id = ?", (a,)).fetchone()[0] is None
