# PiServer

Code that runs on the Raspberry Pi (`llamapi`, 192.168.1.50) for [EnvMonitor](https://github.com/johnrodermund/EnvMonitor): a readings API that stores what the device sends, and a reviewer that checks those readings every 10 minutes and writes a short report with a local LLM through Ollama.

## Layout

| Path | What it is |
|---|---|
| `api/app.py` | FastAPI app that stores readings in SQLite |
| `api/db.py` | SQLite connection and schema setup, run at API start |
| `api/schema.sql` | The `readings` and `reports` tables |
| `api/requirements.txt` | Python packages for the API |
| `systemd/envmonitor-api.service` | systemd user service that runs the API on port 8000 |
| `systemd/envmonitor-review.service`, `.timer` | Runs the reviewer every 10 minutes |
| `agent/stats.py` | Window statistics, flags and their evidence. Shared by the API and the reviewer |
| `agent/run_review.py` | The reviewer: computes flags for the last 24 hours and stores a report when they change, or once a day |
| `agent/llm.py` | Turns trend flags into a short report. Code sets severity, and the model only writes the headline and summary |
| `agent/bench_new.py` | Times `llm.py` against the live Ollama server |
| `thresholds.example.json` | Starting ranges: ideal (`target`) and sensor-fault (`valid`) for pH, EC and temperature |

## API

All endpoints except `/health` need `Authorization: Bearer <token>`.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Status and reading count |
| `POST /readings` | Store one reading. 201 when stored, 200 if it's a duplicate (same device and `measured_at`) |
| `GET /readings` | Newest first. Query `device`, `since` (inclusive), `until` (exclusive), `limit` (1–5000, default 100) |
| `GET /readings/latest` | The newest reading, or 404 if there are none |
| `GET /stats` | Statistics for `window` (`24h`, `7d` or `30d`, default `24h`): latest, mean, standard deviation, minimum, maximum, slope per hour and count for each reading type, plus the flags and the severity (`ok`, `watch` or `act`) |
| `GET /reports` | Reviewer reports, newest first. Same filters as `/readings`, with `limit` 1–1000 |
| `GET /reports/latest` | The newest report, or 404 if there are none |
| `GET /thresholds` | The ranges and flag limits |
| `PUT /thresholds` | Replace them. Returns 422, keeping the old ones, if an ideal range isn't inside its sensor-fault range |
| `PUT /events/{uid}` | Store a tank event (top-up, feeding…) synced from a device, whose `uid` is `<device>:<seq>`. The newest `updated_at` wins, and `"deleted": true` removes it. Returns 201 when new; otherwise 200 with `result` set to `stored`, `stale`, `deleted` or `absent` |
| `GET /events` | Events newest first: `device`, `days` 1–365 (default 30), `limit` 1–1000 (default 200), `include_rejected` (default false). Returns `{"events": [...]}` |

Timestamps are UTC, as `YYYY-MM-DDTHH:MM:SSZ`.

## Install on the Pi

Everything runs from `~/envmonitor-api`, with every `.py` file at the top level of that folder. From a copy of this repo:

```bash
mkdir -p ~/envmonitor-api/data
cp api/*.py api/schema.sql agent/*.py ~/envmonitor-api/
cp thresholds.example.json ~/envmonitor-api/thresholds.json
cd ~/envmonitor-api
python3 -m venv .venv
.venv/bin/pip install -r /path/to/PiServer/api/requirements.txt
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > api_token
chmod 600 api_token
```

The API creates the database tables when it starts. Then install the API service and the review timer:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/envmonitor-api.service systemd/envmonitor-review.service systemd/envmonitor-review.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now envmonitor-api
systemctl --user enable --now envmonitor-review.timer
loginctl enable-linger pi
```

Linger keeps the service running after you log out and starts it at boot.

`api_token`, `thresholds.json` and `data/` are never committed. Change the ranges with `PUT /thresholds`; they apply straight away, with no restart. If `thresholds.json` is missing or broken (for example after a hand edit), the API and the reviewer use the built-in ranges and raise a `thresholds_invalid` flag until a PUT saves good ones. Give the same token to the device through its `/apiconfig` page.

## Tests

The tests run on any computer and need no Pi, model or token:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

On Windows the venv's programs are in `.venv\Scripts\`.

To time `llm.py` against the live model, run `python3 bench_new.py` from `agent/`.

That benchmark calls the model at `OLLAMA_URL` in `llm.py`, and each run takes about a minute on the Pi.
