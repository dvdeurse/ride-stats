# Ride Stats

Personal **cycling** analytics, running locally. Everything comes from ride files (FIT, GPX, TCX) —
no online account or API is involved. Only rides are kept (road, gravel, indoor, MTB, e-bike).

## Run

Install [uv](https://docs.astral.sh/uv/), then:

```
uv run uvicorn app.main:app --reload
```

Open <http://localhost:8000>.

## Adding rides

- **Upload**: on the **Rides** page, drag FIT files onto the drop zone (several at once is fine).
- **Watched folder**: put files in `data/inbox/` (or set `WATCH_DIR` in `.env`). It is scanned on
  start-up and every minute; **Settings → Scan now** scans immediately. Files stay where they are.
- **Bulk archive** (once, for your history): **Settings → Import a bulk archive** with the path to a
  Strava export zip, or from the command line:
  ```
  uv run python -m app.importer ~/Downloads/export_12345678.zip
  ```

The same ride is never stored twice: same file, same archive id, or overlapping in time.
Rides can be deleted on the Rides page; a deleted ride is not brought back by the folder or an archive
import — only by uploading the file again.

## Settings

Optional, in `.env` (see `.env.example`): `WATCH_DIR`, `SCAN_INTERVAL_S`, `LOCAL_TIMEZONE`, `DATABASE_PATH`.

## Tests

```
uv run pytest
```

See `PLAN.md` for the full plan and phases.
