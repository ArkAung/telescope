# Telescope — Document Image OCR & Alert Watcher

Telescope monitors a configurable public web feed of published document images, runs local OCR on newly posted tables and lists, matches extracted names against subscriber alerts, and sends email notifications when a match appears.

## Features

- **Configurable web-feed scraper** — polls any compatible paginated public HTML feed (`SOURCE_FEED_URL`), extracts image attachments while skipping profile/avatar imagery, tracks document-only posts, and links caption-only announcements to adjacent photo groups.
- **Multi-format OCR** — powered by local [RapidOCR](https://github.com/RapidAI/RapidOCR) (ONNX, free, no API key required), with an optional **Gemini Vision API** backend (`OCR_PROVIDER=gemini`):
  - Multi-column category tables (`category_table`)
  - Masked identifier tables (`id_table`)
  - Dated unmasked identifier tables (`dated_id_table`, auto-masked to `XXXX**XX`)
  - Borderless numbered uppercase name lists (`numbered_list`)
  - Cover pages and plain notices filtered automatically (`non_list`)
- **Optional, privacy-first identifier matching** — identifiers are completely optional (name-only alerts work out of the box). For tighter matching, users can enter only the 6 visible characters (first 2 letters + 2 digits and last 2 digits, e.g. `AB12**56` or `AB1256`). Full IDs pasted into the form or sent to the API are masked immediately and never stored.
- **OCR-tolerant fuzzy matching** — handles collapsed spaces (`ALEX MORGAN` vs `ALEXMORGAN`), OCR confusables (`O`/`0`, `I`/`1`, `S`/`5`, `B`/`8`), and minor typos.
- **Instant search & immediate match alerts** — users can search recently indexed lists right away, and newly created subscriptions immediately check existing indexed posts.
- **Scheduled checks every 2 days** — built-in background scheduler (`SCAN_INTERVAL_HOURS=48`) plus an optional GitHub Actions cron trigger (`.github/workflows/scan-schedule.yml`).
- **Pluggable email delivery** — supports **Console** (default for local dev), **Resend API**, and **SMTP** with one-click unsubscribe links.

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set SOURCE_FEED_URL and SOURCE_LABEL

# Run a one-time scan of the latest page
python scripts/scan_once.py --pages 1

# Start the web app
uvicorn app.main:app --reload
```

Open `http://localhost:8000` to subscribe, search recent lists, and inspect scan status.

## Quick Start (Docker)

```bash
cp .env.example .env   # set SOURCE_FEED_URL and SOURCE_LABEL
docker compose up --build
```

The SQLite database is persisted in the `telescope_data` Docker volume.

## Configuration (`.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `SOURCE_FEED_URL` | _(empty)_ | Public paginated web-feed URL to monitor |
| `SOURCE_LABEL` | `Document Feed` | Friendly label shown in the UI and alert emails |
| `SCAN_INTERVAL_HOURS` | `48` | Background scan interval in hours (`48` = every 2 days) |
| `INITIAL_SCRAPE_PAGES` | `2` | Preview pages fetched per scan when new posts appear |
| `DATA_DIR` | `./data` | Directory for `telescope.db` (gitignored) |
| `OCR_PROVIDER` | `rapidocr` | `rapidocr` (free local ONNX) or `gemini` |
| `GEMINI_API_KEY` | _(empty)_ | Optional API key when `OCR_PROVIDER=gemini` |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model used for vision OCR |
| `EMAIL_PROVIDER` | `console` | `console`, `resend`, or `smtp` |
| `EMAIL_FROM` | `Telescope Alerts <alerts@example.com>` | Sender address for match alerts |
| `RESEND_API_KEY` | _(empty)_ | API key when `EMAIL_PROVIDER=resend` |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASS` | _(empty / 587)_ | SMTP settings when `EMAIL_PROVIDER=smtp` |
| `BASE_URL` | `http://localhost:8000` | Public base URL used in email unsubscribe links |
| `ADMIN_API_KEY` | _(empty)_ | If set, protects `POST /api/scan` via `X-Admin-Key` header |
| `ENABLE_SCHEDULER` | `true` | Set `false` if triggering scans from external cron |

## Deployment

Telescope ships as a single container service (`Dockerfile`), ready for **Cloud Run**, **Render**, **Fly.io**, **Railway**, or any VPS:

- Mount persistent storage to `/app/data` (or configure `DATA_DIR`) for SQLite durability.
- For serverless scale-to-zero hosts, set `ENABLE_SCHEDULER=false` and configure repository secrets `TELESCOPE_URL` and `ADMIN_API_KEY` so `.github/workflows/scan-schedule.yml` triggers `POST /api/scan` every 2 days.

## Development & Verification

```bash
pip install "ruff>=0.8.0,<1.0.0"

# Lint & syntax check
ruff check app scripts tests
python -m compileall -q app scripts tests

# Run automated test suite (uses synthetic fixtures only)
pytest -v

# Evaluate OCR against local images kept outside git
python scripts/eval_ocr.py path/to/image.jpg
python scripts/eval_ocr.py --manifest path/to/local_manifest.json
```

> **Privacy note:** Never commit downloaded images, SQLite databases (`data/`), or `.env` files to git. They are excluded via `.gitignore`.
