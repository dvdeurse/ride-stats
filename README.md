# Ride Stats

Personal **cycling** analytics that runs on your own computer. Everything comes from ride files
(FIT, GPX, TCX): no account, no online service, no API key. Only rides are kept — road, gravel,
indoor, MTB and e-bike.

## What you get

- **Overview** — fitness, fatigue and form (CTL / ATL / TSB) today and over time, weekly load,
  a training-log calendar, your power curve (all time, this year, 90 days or any period; W or W/kg),
  estimated FTP / CP / W′ / max HR / LTHR, records, a heatmap of all your outdoor rides and km per bike.
- **Year & Month** — totals compared with last year, cumulative distance / time / climbing / TSS
  against earlier years, time in zones, the period's power curve and rides, and goals with
  an “on track” check.
- **Rides** — upload, search and filter (type, bike, period), sort, delete.
- **Ride detail** — map and linked charts (power, heart rate, speed, cadence, elevation, temperature);
  drag across the chart to get the numbers of just that part. NP, IF, TSS, VI, EF, decoupling, zones,
  power curve against your bests, best efforts with record badges, laps, km splits, automatically
  detected climbs ranked against your earlier passes, and earlier rides over the same route.
- **Settings** — FTP, LTHR, max HR, rest HR, weight and heart-rate zone model, each with the date it
  applies from; estimate history; watched folder; how rides on each bike are categorised; bulk import.

## Install and run

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) (it fetches the right Python
   by itself):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```
2. In this folder, start the app:
   ```bash
   uv run uvicorn app.main:app --reload
   ```
   The first run installs the dependencies into `.venv/`.
3. Open <http://localhost:8000>.

The database is `data/strava.db` (SQLite). Back it up by copying that file while the app is stopped.

## Adding rides

- **Upload**: on the **Rides** page, drag FIT files onto the drop zone (several at once is fine).
- **Watched folder**: put files in `data/inbox/` (or set `WATCH_DIR` in `.env`). It is scanned on
  start-up and every minute; **Settings → Scan now** scans immediately. Files stay where they are.
- **Bulk archive** (once, for your history): **Settings → Import a bulk archive** with the path to a
  Strava export zip, or from the command line:
  ```bash
  uv run python -m app.importer ~/Downloads/export_12345678.zip
  ```
  The archive also brings bike names, ride names and descriptions, unpaved distance and the link to
  each ride on Strava. Importing a newer export later only adds what is new, and fills those details
  in on rides you uploaded yourself.

The same ride is never stored twice: same file, same archive id, or overlapping in time.
A deleted ride is not brought back by the folder or an archive import — only by uploading the file again.

## First steps after importing

1. **Settings → Training settings**: enter your FTP (and LTHR / max HR if you know them). Without an FTP,
   training load is only estimated from ride duration.
2. Or let the app do it: the **Estimates** card on the Overview suggests values from your rides, and
   **Settings → Estimate history → Fill in past values from estimates** sets them for your whole history.
3. **Settings → Bikes**: choose how rides on each bike are categorised (e.g. gravel by unpaved distance)
   or skip a bike entirely.

Metrics are recalculated automatically after every change.

## Configuration

Optional, in a `.env` file (see `.env.example`):

| Setting | Default | |
|---|---|---|
| `WATCH_DIR` | `data/inbox` | folder scanned for new ride files |
| `SCAN_INTERVAL_S` | `60` | seconds between scans |
| `LOCAL_TIMEZONE` | `Europe/Brussels` | for rides whose file has no local time |
| `DATABASE_PATH` | `data/strava.db` | |
| `EXPORT_PATH` | | pre-filled path for the bulk import |

## Privacy

Your data stays in `data/`. The only network traffic is loading map tiles from OpenStreetMap
(for the ride maps and the heatmap); charts and maps are served from `static/vendor/`.

## Development

```bash
uv run pytest
```

Backend: FastAPI + SQLite + numpy (`app/`). Frontend: plain ES modules without a build step (`static/js/`),
with ECharts and Leaflet vendored in `static/vendor/`. Schema changes are numbered migrations in `app/db.py`.
See `PLAN.md` for the full plan, formulas and phases.
