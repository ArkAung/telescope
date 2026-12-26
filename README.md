# Telescope

Telescope watches a public web feed of document images, extracts names with local OCR (RapidOCR) or Gemini, and lets people search indexed lists or subscribe to bot alerts.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)

## Setup

```bash
uv sync
cp .env.example .env
```

Set `SOURCE_FEED_URL` in `.env` before running a scan.

## Running locally

Run a one-off scan:

```bash
uv run python scripts/scan_once.py --pages 1
```

Start the web app (listens on `http://localhost:8080`):

```bash
uv run python server.py
```

Or run with Docker (listens on `http://localhost:8000`):

```bash
docker compose up --build
```

## Configuration

All environment variables are listed in `.env.example`. The main ones are:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SOURCE_FEED_URL` | _(empty)_ | Public paginated feed URL to scan |
| `SOURCE_LABEL` | `Document Feed` | Label shown in the UI and alerts |
| `STORAGE_BACKEND` | `auto` | `auto`, `sqlite`, or `firestore` |
| `OCR_PROVIDER` | `rapidocr` | `rapidocr`, `hybrid`, or `gemini` |
| `BOT_API_BASE_URL` | _(empty)_ | Base URL for bot REST API notifications |
| `BOT_TOKEN` | _(empty)_ | Bot API token |
| `ADMIN_API_KEY` | _(empty)_ | Shared secret for `POST /api/scan`, `POST /api/ingest`, and `GET /api/posts` |
| `ENABLE_SCHEDULER` | `true` | Set to `false` when using an external cron worker |

## Scheduled scanning

`.github/workflows/scan-schedule.yml` runs on a schedule (and on manual `workflow_dispatch`), executes OCR in GitHub Actions, and pushes extracted entries to `POST /api/ingest`.

Configure these repository secrets in GitHub Actions:

- `TELESCOPE_URL`
- `SOURCE_FEED_URL`
- `ADMIN_API_KEY` (optional, must match server)
- `BOT_API_BASE_URL` (optional)
- `BOT_TOKEN` (optional)
- `BOT_WEBHOOK_SECRET` (optional)
- `GEMINI_API_KEY` (optional, enables `hybrid` or `gemini` OCR)
- `GEMINI_MODEL` (optional, defaults to `gemini-3.1-flash-lite`)
- `ADMIN_CHAT_ID` (optional, sends alerts when a post only has `.jpg`/`.pdf` document attachments)
- `EXCLUDE_CAPTION_PATTERNS` (optional, comma-separated caption substrings to skip before OCR)

## Development

```bash
uv run ruff check app scripts tests server.py
uv run pytest
```

To evaluate OCR against a local manifest kept outside git:

```bash
uv run python scripts/eval_ocr.py --manifest path/to/manifest.json
```

Do not commit `.env`, `data/`, or downloaded images.
