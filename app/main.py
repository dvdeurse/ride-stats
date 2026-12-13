"""FastAPI app: JSON API and the static single-page frontend."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import db
from app.config import PROJECT_ROOT, Settings, get_settings
from app.cycling import BIKE_KINDS, CATEGORIES
from app.importer import folder, ingest, runner
from app.metrics import jobs
from app.metrics.compute import after_change
from app.metrics import climbs, estimates, routes
from app.metrics.compute import refresh_aggregates
from app.metrics.records import power_curve, records
from app.api import overview, periods, ride_detail

STATIC_DIR = PROJECT_ROOT / "static"
log = logging.getLogger("rides")


def _scan_once(settings: Settings) -> dict:
    conn = db.connect(settings.database_path)
    try:
        return folder.scan(conn, settings)
    finally:
        conn.close()


async def _scan_loop(settings: Settings) -> None:
    while True:
        try:
            counts = await asyncio.to_thread(_scan_once, settings)
            if counts.get("added"):
                log.info("Watched folder: %s", counts)
        except Exception:  # noqa: BLE001 — keep scanning
            log.exception("Folder scan failed")
        await asyncio.sleep(settings.scan_interval_s)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    conn = db.connect(settings.database_path)
    db.migrate(conn)
    runner.mark_interrupted(conn)
    if conn.execute("SELECT 1 FROM activities WHERE metrics_computed_at IS NULL LIMIT 1").fetchone():
        jobs.start_recompute(settings.database_path, only_missing=True)  # e.g. after a migration
    settings.watch_dir.mkdir(parents=True, exist_ok=True)
    app.state.settings = settings
    app.state.db = conn
    scanner = asyncio.create_task(_scan_loop(settings))
    try:
        yield
    finally:
        scanner.cancel()
        with suppress(asyncio.CancelledError):
            await scanner
        conn.close()


app = FastAPI(title="Ride Stats", lifespan=lifespan)


@app.middleware("http")
async def revalidate_frontend(request: Request, call_next):
    """Let the browser cache the frontend but always check for a newer version (ETag), so updates show at once."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


# ---------------------------------------------------------------- api

@app.get("/api/status")
async def status(request: Request):
    conn = request.app.state.db
    counts = dict(conn.execute("SELECT category, COUNT(*) FROM activities GROUP BY category").fetchall())
    athlete = conn.execute("SELECT id, firstname, lastname FROM athlete LIMIT 1").fetchone()
    last = conn.execute("SELECT * FROM import_runs ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "rides": sum(counts.values()),
        "by_category": {c: counts.get(c, 0) for c in CATEGORIES},
        "athlete": dict(athlete) if athlete else None,
        "last_import": runner.run_dict(last),
        "import_running": runner.is_running(),
        "default_export_path": request.app.state.settings.export_path or (last["source"] if last else ""),
        "watch_dir": str(request.app.state.settings.watch_dir),
        "has_ftp": conn.execute("SELECT 1 FROM athlete_settings WHERE ftp IS NOT NULL LIMIT 1").fetchone() is not None,
    }


# ---------------------------------------------------------------- rides

_SORTS = {"date": "a.start_ts", "distance": "a.distance_m", "time": "a.moving_time_s",
          "elevation": "a.elevation_gain_m", "name": "a.name COLLATE NOCASE", "np": "m.np", "tss": "m.tss",
          "hr": "m.avg_hr"}


@app.get("/api/rides")
async def list_rides(request: Request, q: str = "", offset: int = Query(0, ge=0),
                     limit: int = Query(50, ge=1, le=500), sort: str = "date", desc: bool = True,
                     category: str = "", bike: str = "", since: str = "", until: str = ""):
    conn = request.app.state.db
    conds, args = [], []
    if q.strip():
        conds.append("a.name LIKE ?")
        args.append(f"%{q.strip()}%")
    if category:
        conds.append("a.category = ?")
        args.append(category)
    if bike:
        conds.append("a.gear_id = ?")
        args.append(bike)
    if since:
        conds.append("a.start_date_local >= ?")
        args.append(since)
    if until:
        conds.append("a.start_date_local < ?")
        args.append(until)
    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    order = f"{_SORTS.get(sort, 'a.start_ts')} {'DESC' if desc else 'ASC'} NULLS LAST, a.id DESC"
    total = conn.execute(f"SELECT COUNT(*) FROM activities a {where}", args).fetchone()[0]
    rows = conn.execute(
        f"""SELECT a.id, a.name, a.sport_type, a.category, a.start_date_local, a.distance_m, a.moving_time_s,
                   a.elevation_gain_m, a.average_watts, a.has_power, a.has_heartrate, a.has_gps, a.source,
                   a.strava_id, a.gear_id, m.np, m.tss, m.tss_source, m.intensity_factor, m.avg_hr
            FROM activities a LEFT JOIN activity_metrics m ON m.activity_id = a.id
            {where} ORDER BY {order} LIMIT ? OFFSET ?""",
        (*args, limit, offset),
    ).fetchall()
    return {"total": total, "rides": [dict(r) for r in rows]}


@app.post("/api/rides/upload")
async def upload_ride(request: Request, filename: str = Query(..., min_length=1)):
    """Body = the raw file (one file per request). A duplicate is never stored."""
    if int(request.headers.get("content-length") or 0) > ingest.MAX_FILE_BYTES:
        return JSONResponse({"status": "error", "message": "File too large"}, status_code=413)
    data = await request.body()
    settings = request.app.state.settings

    def work():
        conn = db.connect(settings.database_path)
        try:
            result = ingest.ingest_file(conn, filename, data, settings, source="upload")
            if result["status"] == "added":
                after_change(conn)
            return result
        finally:
            conn.close()

    # Always 200: `status` says added / duplicate / deleted / not_a_ride / error.
    return await asyncio.to_thread(work)


@app.delete("/api/rides/{ride_id}")
async def delete_ride(request: Request, ride_id: int):
    conn = request.app.state.db
    if not ingest.delete_ride(conn, ride_id, request.app.state.settings):
        return JSONResponse({"error": "Ride not found"}, status_code=404)
    await asyncio.to_thread(refresh_aggregates, conn)
    return {"deleted": ride_id}


class StravaLink(BaseModel):
    link: str = ""   # activity URL or id; empty removes the link


@app.put("/api/rides/{ride_id}/strava")
async def set_strava_link(request: Request, ride_id: int, body: StravaLink):
    text = body.link.strip()
    strava_id = None
    if text:
        m = re.search(r"(?:activities/)?(\d{6,})", text)
        if not m:
            return JSONResponse({"error": "Paste a Strava activity link like https://www.strava.com/activities/123456789"},
                                status_code=400)
        strava_id = int(m.group(1))
    try:
        ingest.link_strava(request.app.state.db, ride_id, strava_id)
    except Exception:  # unique index: another ride has this id
        return JSONResponse({"error": "Another ride is already linked to this Strava activity."}, status_code=409)
    return {"strava_id": strava_id}


# ---------------------------------------------------------------- bikes

@app.get("/api/bikes")
async def list_bikes(request: Request):
    conn = request.app.state.db
    rows = conn.execute(
        """SELECT g.id, g.brand_name, g.model_name, g.ride_kind,
                  COUNT(a.id) AS rides, MAX(a.start_date_local) AS last_ride,
                  SUM(a.category = 'road') AS road, SUM(a.category = 'gravel') AS gravel,
                  SUM(a.category = 'indoor') AS indoor, SUM(a.category = 'mtb') AS mtb,
                  SUM(a.category = 'other') AS other
           FROM gear g LEFT JOIN activities a ON a.gear_id = g.id
           GROUP BY g.id ORDER BY g.ride_kind = 'skip', rides DESC, g.id"""
    ).fetchall()
    return {"bikes": [dict(r) for r in rows], "kinds": BIKE_KINDS}


class BikeKind(BaseModel):
    id: str
    kind: str


@app.put("/api/bikes")
async def set_bike_kind(request: Request, body: BikeKind):
    if body.kind not in BIKE_KINDS:
        return JSONResponse({"error": f"Unknown kind {body.kind}"}, status_code=400)
    conn = request.app.state.db
    if not conn.execute("SELECT 1 FROM gear WHERE id = ?", (body.id,)).fetchone():
        return JSONResponse({"error": "Unknown bike"}, status_code=404)
    result = ingest.set_bike_kind(conn, body.id, body.kind, request.app.state.settings)
    if result.get("deleted"):
        await asyncio.to_thread(refresh_aggregates, conn)
    return result


# ---------------------------------------------------------------- ride detail

@app.get("/api/rides/{ride_id}")
async def get_ride(request: Request, ride_id: int):
    data = await asyncio.to_thread(_with_conn, request, ride_detail.detail, ride_id)
    if data is None:
        return JSONResponse({"error": "Ride not found"}, status_code=404)
    return data


@app.get("/api/rides/{ride_id}/range")
async def get_ride_range(request: Request, ride_id: int, start: int = Query(..., ge=0), end: int = Query(..., ge=0)):
    data = await asyncio.to_thread(_with_conn, request, ride_detail.ride_range, ride_id, start, end)
    if data is None:
        return JSONResponse({"error": "Ride not found"}, status_code=404)
    return data


@app.get("/api/rides/{ride_id}/matches")
async def get_matches(request: Request, ride_id: int):
    return {"rides": await asyncio.to_thread(_with_conn, request, routes.matched_rides, ride_id)}


@app.get("/api/climbs/{climb_id}/passes")
async def get_climb_passes(request: Request, climb_id: int):
    def work(conn):
        c = conn.execute("SELECT * FROM climbs WHERE id = ?", (climb_id,)).fetchone()
        return None if c is None else {"climb": dict(c), "passes": climbs.passes(conn, c)}
    data = await asyncio.to_thread(_with_conn, request, work)
    if data is None:
        return JSONResponse({"error": "Climb not found"}, status_code=404)
    return data


@app.get("/api/heatmap")
async def get_heatmap(request: Request, category: str | None = None, since: str | None = None):
    return {"tracks": await asyncio.to_thread(_with_conn, request, routes.heatmap, category, since)}


def _with_conn(request: Request, fn, *args):
    """Run read-only work on its own connection (off the event loop)."""
    conn = db.connect(request.app.state.settings.database_path)
    try:
        return fn(conn, *args)
    finally:
        conn.close()


# ---------------------------------------------------------------- training settings + metrics

class AthleteSettingsIn(BaseModel):
    effective_from: str
    ftp: int | None = None
    max_hr: int | None = None
    lthr: int | None = None
    rest_hr: int | None = None
    weight: float | None = None
    hr_zone_model: str | None = None


@app.get("/api/athlete-settings")
async def get_athlete_settings(request: Request):
    conn = request.app.state.db
    rows = conn.execute("SELECT * FROM athlete_settings ORDER BY effective_from DESC").fetchall()
    profile = conn.execute("SELECT weight FROM athlete WHERE weight IS NOT NULL LIMIT 1").fetchone()
    return {"history": [dict(r) for r in rows], "profile_weight": profile[0] if profile else None,
            "recompute": jobs.state}


@app.post("/api/athlete-settings")
async def add_athlete_settings(request: Request, body: AthleteSettingsIn):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", body.effective_from):
        return JSONResponse({"error": "Date must be YYYY-MM-DD"}, status_code=400)
    if body.hr_zone_model not in (None, "friel_lthr", "pct_max_hr"):
        return JSONResponse({"error": "Unknown heart-rate zone model"}, status_code=400)
    values = body.model_dump()
    if all(values[k] is None for k in ("ftp", "max_hr", "lthr", "rest_hr", "weight", "hr_zone_model")):
        return JSONResponse({"error": "Fill in at least one value"}, status_code=400)
    conn = request.app.state.db
    with conn:
        conn.execute(
            """INSERT INTO athlete_settings (effective_from, ftp, max_hr, lthr, rest_hr, weight, hr_zone_model, source)
               VALUES (:effective_from, :ftp, :max_hr, :lthr, :rest_hr, :weight, :hr_zone_model, 'manual')
               ON CONFLICT (effective_from) DO UPDATE SET ftp = excluded.ftp, max_hr = excluded.max_hr,
                   lthr = excluded.lthr, rest_hr = excluded.rest_hr, weight = excluded.weight,
                   hr_zone_model = excluded.hr_zone_model, source = 'manual'""", values)
    jobs.start_recompute(request.app.state.settings.database_path)
    return {"ok": True}


@app.delete("/api/athlete-settings/{row_id}")
async def delete_athlete_settings(request: Request, row_id: int):
    conn = request.app.state.db
    with conn:
        conn.execute("UPDATE activity_metrics SET settings_id = NULL WHERE settings_id = ?", (row_id,))
        conn.execute("DELETE FROM athlete_settings WHERE id = ?", (row_id,))
    jobs.start_recompute(request.app.state.settings.database_path)
    return {"ok": True}


@app.get("/api/estimates")
async def get_estimates(request: Request):
    return await asyncio.to_thread(_with_conn, request, estimates.current)


@app.get("/api/estimates/history")
async def get_estimates_history(request: Request):
    return await asyncio.to_thread(_with_conn, request, estimates.history)


@app.post("/api/estimates/apply-history")
async def apply_estimates_history(request: Request):
    n = await asyncio.to_thread(estimates.apply_history, request.app.state.db)
    jobs.start_recompute(request.app.state.settings.database_path)
    return {"rows": n}


@app.post("/api/metrics/recompute")
async def recompute(request: Request):
    started = jobs.start_recompute(request.app.state.settings.database_path)
    return {"started": started, "state": jobs.state}


@app.get("/api/metrics/status")
async def metrics_status():
    return jobs.state


@app.get("/api/load")
async def load(request: Request, days: int = Query(365, ge=1, le=20000)):
    rows = request.app.state.db.execute(
        "SELECT * FROM (SELECT * FROM daily_load ORDER BY date DESC LIMIT ?) ORDER BY date", (days,)).fetchall()
    return {"days": [dict(r) for r in rows]}


@app.get("/api/records")
async def get_records(request: Request, since: str | None = None, until: str | None = None,
                      category: str | None = None):
    return await asyncio.to_thread(_with_conn, request, records, since, until, category)


@app.get("/api/power-curve")
async def get_power_curve(request: Request, since: str | None = None, until: str | None = None,
                          category: str | None = None, per_kg: bool = False):
    return {"curve": await asyncio.to_thread(_with_conn, request, power_curve, since, until, category, per_kg)}


@app.get("/api/periods/{year}")
async def get_period(request: Request, year: int, month: int | None = Query(None, ge=1, le=12),
                     metric: str = "distance_km"):
    if metric not in periods.CUMULATIVE_METRICS:
        return JSONResponse({"error": "Unknown metric"}, status_code=400)
    return await asyncio.to_thread(_with_conn, request, periods.period_page, year, month, metric)


class GoalIn(BaseModel):
    period_type: str
    period: str
    metric: str
    target: float


@app.put("/api/goals")
async def put_goal(request: Request, body: GoalIn):
    ok = (body.period_type == "year" and re.fullmatch(r"\d{4}", body.period)) or \
         (body.period_type == "month" and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", body.period))
    if not ok or body.metric not in periods.GOAL_METRICS:
        return JSONResponse({"error": "Invalid goal"}, status_code=400)
    conn = request.app.state.db
    with conn:
        if body.target <= 0:
            conn.execute("DELETE FROM goals WHERE period_type = ? AND period = ? AND metric = ?",
                         (body.period_type, body.period, body.metric))
        else:
            conn.execute("""INSERT INTO goals (period_type, period, metric, target) VALUES (?, ?, ?, ?)
                            ON CONFLICT (period_type, period, metric) DO UPDATE SET target = excluded.target""",
                         (body.period_type, body.period, body.metric, body.target))
    return {"ok": True}


@app.get("/api/overview")
async def get_overview(request: Request):
    def build(conn):
        return {
            "totals": overview.totals(conn),
            "bikes": overview.per_bike(conn),
            "weekly": overview.weekly(conn, 12),
            "load": overview.load_summary(conn),
            "log": overview.training_log(conn, 26),
        }
    return await asyncio.to_thread(_with_conn, request, build)


# ---------------------------------------------------------------- watched folder

@app.get("/api/folder")
async def folder_status(request: Request):
    settings = request.app.state.settings
    return {"path": str(settings.watch_dir), "interval_s": settings.scan_interval_s,
            "recent": folder.recent(request.app.state.db, settings.watch_dir)}


@app.post("/api/folder/scan")
async def folder_scan(request: Request):
    return await asyncio.to_thread(_scan_once, request.app.state.settings)


class ImportRequest(BaseModel):
    path: str
    force: bool = False


@app.post("/api/import")
async def start_import(request: Request, body: ImportRequest):
    path = body.path.strip()
    if not path:
        return JSONResponse({"error": "Enter the path of the export zip or folder."}, status_code=400)
    settings = request.app.state.settings
    run_id = runner.start_background(settings.database_path, path, settings, force=body.force)
    if run_id is None:
        return JSONResponse({"error": "An import is already running."}, status_code=409)
    return {"run_id": run_id}


@app.get("/api/import/{run_id}")
async def import_status(request: Request, run_id: int):
    row = request.app.state.db.execute("SELECT * FROM import_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return JSONResponse({"error": "Unknown import"}, status_code=404)
    return runner.run_dict(row)


# ---------------------------------------------------------------- frontend

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")
