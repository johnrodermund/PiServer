# PiServer

Code that runs on the Raspberry Pi (`llamapi`, 192.168.1.50) for [EnvMonitor](https://github.com/johnrodermund/EnvMonitor): a readings API that stores what the device sends, and the start of an agent that reviews those readings with a local LLM through Ollama.

## Layout

| Path | What it is |
|---|---|
| `api/app.py` | FastAPI app that stores readings in SQLite |
| `api/db.py` | SQLite connection and schema setup, run at API start |
| `api/schema.sql` | The `readings` and `reports` tables |
| `api/requirements.txt` | Python packages for the API |
| `systemd/envmonitor-api.service` | systemd user service that runs the API on port 8000 |
| `agent/llm.py` | Turns trend flags into a short report. Code sets severity, and the model only writes the headline and summary |
| `agent/bench_new.py` | Times `llm.py` against the live Ollama server |

The trend agent isn't finished: the statistics and flag code and its scheduler are still to be written.

## API

All endpoints except `/health` need `Authorization: Bearer <token>`.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Status and reading count |
| `POST /readings` | Store one reading. 201 when stored, 200 if it's a duplicate (same device and `measured_at`) |
| `GET /readings` | Newest first. Query `device`, `since` (inclusive), `until` (exclusive), `limit` (1–1000, default 100) |
| `GET /readings/latest` | The newest reading, or 404 if there are none |

Timestamps are UTC, as `YYYY-MM-DDTHH:MM:SSZ`.

## Install on the Pi

The service runs from `~/envmonitor-api`, with `app.py` and `schema.sql` at the top level of that folder.

```bash
mkdir -p ~/envmonitor-api/data
cp api/app.py api/schema.sql ~/envmonitor-api/
cd ~/envmonitor-api
python3 -m venv .venv
.venv/bin/pip install -r /path/to/PiServer/api/requirements.txt
sqlite3 data/readings.db < schema.sql
python3 -c "import secrets; print(secrets.token_urlsafe(32))" > api_token
chmod 600 api_token
```

Then install the service:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/envmonitor-api.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now envmonitor-api
loginctl enable-linger pi
```

Linger keeps the service running after you log out and starts it at boot.

`api_token` and `data/` are never committed. Give the same token to the device through its `/apiconfig` page.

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
