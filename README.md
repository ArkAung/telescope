# Telescope — Document Image OCR & Alert Watcher

Telescope monitors a configurable public web feed of published document images, runs local OCR on newly posted tables and lists, matches extracted names against subscriber alerts, and delivers notifications via **free instant Bot DMs** (default) or optional **email**.

## Features

- **Configurable web-feed scraper** — polls any compatible paginated public HTML feed (`SOURCE_FEED_URL`), extracts image attachments while skipping profile/avatar imagery, tracks document-only posts, and links caption-only announcements to adjacent photo groups.
- **Multi-format OCR** — powered by local [RapidOCR](https://github.com/RapidAI/RapidOCR) (ONNX, free, no API key required), with an optional **Gemini Vision API** backend (`OCR_PROVIDER=gemini`):
  - Multi-column category tables (`category_table`)
  - Masked identifier tables (`id_table`)
  - Dated unmasked identifier tables (`dated_id_table`, auto-masked to `XXXX**XX`)
  - Borderless numbered uppercase name lists (`numbered_list`)
  - Cover pages and plain notices filtered automatically (`non_list`)
- **Free Bot DM alerts (no email or domain required)** — supports direct chat commands (`/start`, `/watch`, `/search`, `/link`, `/list`, `/stop`) and one-time `/link CODE` pairing from the web form via any compatible Bot REST/webhook endpoint (`BOT_API_BASE_URL`, `BOT_TOKEN`).
- **Optional, privacy-first identifier matching** — identifiers are completely optional (name-only alerts work out of the box). For tighter matching, users can enter only the 6 visible characters (first 2 letters + 2 digits and last 2 digits, e.g. `AB12**56` or `AB1256`). Full IDs pasted into the form or sent to the API are masked immediately and never stored.
- **Pluggable storage** — uses **SQLite** (WAL mode) locally and **Google Cloud Firestore** in serverless deployments (`STORAGE_BACKEND=auto|sqlite|firestore`).
- **Lightweight serverless ingest architecture** — run OCR every 2 days inside GitHub Actions (`.github/workflows/scan-schedule.yml`) and push structured entries to `POST /api/ingest`, keeping the hosted web app lean and free-tier friendly.
- **Optional email delivery** — supports **Console** (default for local dev), **Resend API**, and **SMTP** with one-click unsubscribe links.

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set SOURCE_FEED_URL and SOURCE_LABEL

# Run a one-time scan of the latest page
python scripts/scan_once.py --pages 1

# Start the web app
python server.py
```

Open `http://localhost:8080` to create alerts, search recent lists, and inspect scan status.

## Quick Start (Docker)

```bash
cp .env.example .env   # set SOURCE_FEED_URL and SOURCE_LABEL
docker compose up --build
```

## Configuration (`.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `SOURCE_FEED_URL` | _(empty)_ | Public paginated web-feed URL to monitor |
| `SOURCE_LABEL` | `Document Feed` | Friendly label shown in the UI and alerts |
| `STORAGE_BACKEND` | `auto` | `auto` (`firestore` on Cloud Run, `sqlite` locally), `sqlite`, or `firestore` |
| `FIRESTORE_PROJECT_ID` | _(empty)_ | Google Cloud project ID when using Firestore |
| `FIRESTORE_DATABASE_ID` | `telescope-db` | Named Firestore database ID |
| `SCAN_INTERVAL_HOURS` | `48` | Background scan interval in hours (`48` = every 2 days) |
| `INITIAL_SCRAPE_PAGES` | `2` | Preview pages fetched per scan when new posts appear |
| `DATA_DIR` | `./data` | Directory for local `telescope.db` (gitignored) |
| `OCR_PROVIDER` | `rapidocr` | `rapidocr` (free local ONNX) or `gemini` |
| `BOT_API_BASE_URL` | _(empty)_ | Base URL for Bot REST API (sends `/bot{token}/sendMessage`) |
| `BOT_TOKEN` | _(empty)_ | Bot API token (keep strictly in secrets/env) |
| `BOT_HANDLE` | _(empty)_ | Optional bot username shown in `/link` pairing instructions |
| `BOT_DEEP_LINK_BASE` | _(empty)_ | Optional base URL for one-tap `?start=CODE` pairing buttons |
| `BOT_WEBHOOK_SECRET` | _(empty)_ | Optional header secret validated on `POST /api/bot/webhook` |
| `EMAIL_PROVIDER` | `console` | `console`, `resend`, or `smtp` (optional email channel) |
| `ADMIN_API_KEY` | _(empty)_ | If set, protects `POST /api/scan` and `POST /api/ingest` via `X-Admin-Key` |
| `ENABLE_SCHEDULER` | `true` | Set `false` when using external scheduled OCR ingestion |

## Free 2-Day OCR Worker (GitHub Actions)

Configure these **private GitHub Repository Secrets** (`Settings → Secrets and variables → Actions`):

- `TELESCOPE_URL` — your deployed web app URL
- `SOURCE_FEED_URL` — the public web feed URL to scan
- `ADMIN_API_KEY` — optional shared secret matching your server
- `BOT_API_BASE_URL` & `BOT_TOKEN` — optional Bot REST API settings so matched Bot DMs send immediately during each scan

Every 2 days (or on manual **workflow_dispatch**), `.github/workflows/scan-schedule.yml` runs local RapidOCR and pushes extracted entries to `POST /api/ingest`.

## Development & Verification

```bash
pip install "ruff>=0.8.0,<1.0.0"

# Lint & syntax check
ruff check app scripts tests server.py
python -m compileall -q app scripts tests server.py

# Run automated test suite (synthetic fixtures only)
pytest -v

# Evaluate OCR against local images kept outside git
python scripts/eval_ocr.py --manifest path/to/local_manifest.json
```

> **Privacy note:** Never commit downloaded images, SQLite databases (`data/`), `.env` files, `.firebaserc`, or `vendor/` to git.
