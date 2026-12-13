import sqlite3

import pytest

from app import db
from app.cycling import categorize, is_cycling


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    db.migrate(c)
    yield c
    c.close()


# ---------------------------------------------------------------- cycling focus

@pytest.mark.parametrize(
    "activity, cycling, category",
    [
        ({"sport_type": "Ride"}, True, "road"),
        ({"sport_type": "Ride", "trainer": True}, True, "indoor"),
        ({"sport_type": "VirtualRide"}, True, "indoor"),
        ({"sport_type": "GravelRide"}, True, "gravel"),
        ({"sport_type": "MountainBikeRide"}, True, "mtb"),
        ({"sport_type": "EBikeRide"}, True, "other"),
        ({"type": "Ride"}, True, "road"),  # old payload without sport_type
        ({"sport_type": "Run"}, False, None),
        ({"sport_type": "Walk"}, False, None),
        ({"sport_type": "Swim"}, False, None),
    ],
)
def test_cycling_filter_and_category(activity, cycling, category):
    assert is_cycling(activity) is cycling
    if cycling:
        assert categorize(activity) == category


def _insert_activity(conn, sport_type, category="road"):
    conn.execute(
        "INSERT INTO activities (id, sport_type, category, start_date, start_date_local, raw_json) "
        "VALUES (1, ?, ?, '2026-01-01T08:00:00Z', '2026-01-01T09:00:00', '{}')",
        (sport_type, category),
    )


def test_schema_rejects_non_cycling(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _insert_activity(conn, "Run")
    _insert_activity(conn, "GravelRide", "gravel")  # a ride is fine


def test_migrate_is_idempotent(conn):
    assert db.migrate(conn) == len(db.MIGRATIONS)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"import_runs", "activities", "streams", "activity_metrics", "daily_load", "athlete_settings"} <= tables
