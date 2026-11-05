# Android app and LLM reports: design

Date: 2026-11-04. Status: approved in conversation, awaiting written-spec review.

## Goal

An Android app that shows EnvMonitor readings from the Pi, with the breakdown the device dashboard gives (latest value, mean and standard deviation, chart, log), plus the trend statistics and the LLM reviewer's reports. Reports are stored on the Pi so they appear as markers on the chart. A pH-dosing pump comes later. This design keeps room for it but doesn't build it.

## Decisions

| Question | Decision |
|---|---|
| Where the app works | Home Wi-Fi now. The server address is a setting, so a VPN address (for example Tailscale) can replace it later with no app change. |
| View or control | View only now, except that the app can edit the alert ranges stored on the Pi. Device commands come later, and they go through the Pi, never from the app straight to the ESP32. |
| Ranges | Ideal (target) ranges are pH 5.5–6.5, EC 200–1000 uS/cm and temperature 60–80 F. Sensor-fault (valid) ranges are pH 2–10, EC 0–5000 uS/cm and temperature 30–99 F. Both can be changed from the app. |
| Alerts | Local background checks while the phone can reach the Pi. Push alerts come later, with the VPN, using the same severities. |
| Approach | Native Kotlin app as a thin client. The Pi computes all statistics, flags and reports. |
| LLM reports | Stored on the Pi in a `reports` table, one row per review, and drawn as chart markers. |

Alternatives rejected:
- **A web app served by the Pi:** the browser can't reliably check in the background without push, which breaks local alerts.
- **Flutter:** only helps with iOS, which isn't wanted.
- **Statistics computed in the app:** duplicated logic, and the app and the reviewer could disagree.

## Part 1: Pi server (this repo)

### `reports` table

One row each time the review step produces a report, which happens on a flag-set change or once a day. Repeat checks with unchanged flags add no row.

```sql
CREATE TABLE IF NOT EXISTS reports (
  id           INTEGER PRIMARY KEY,
  device       TEXT NOT NULL,
  created_at   TEXT NOT NULL,   -- UTC, YYYY-MM-DDTHH:MM:SSZ
  window_start TEXT NOT NULL,   -- first reading covered
  window_end   TEXT NOT NULL,   -- last reading covered
  severity     TEXT NOT NULL CHECK (severity IN ('ok', 'watch', 'act')),
  flags        TEXT NOT NULL,   -- JSON list of {"id": ..., "evidence": ...}
  headline     TEXT NOT NULL,
  summary      TEXT NOT NULL,
  source       TEXT NOT NULL CHECK (source IN ('model', 'template')),
  model        TEXT,            -- e.g. qwen2.5:1.5b; NULL for template
  duration_s   REAL,
  flag_hash    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_by_time ON reports (device, created_at);
```

Severity is always set by code (`llm.severity_for`). The model only writes `headline` and `summary`.

### Statistics

`agent/stats.py` holds pure functions with no database or network access. For each of pH, EC and water temperature, over a window, it computes the latest value, mean, standard deviation, minimum, maximum, least-squares slope per hour and count. It also computes the flags and their evidence.

Statistics are computed on request and never stored. At one reading per 10 minutes, 30 days is about 4,300 rows.

Ranges for flags come from `thresholds.json` on the Pi, which isn't committed. `thresholds.example.json` is committed and holds the starting ranges from the Decisions table. For each metric there's a `target` range (outside it is `watch`) and a `valid` range (outside it is a sensor fault, `act`). `target` must sit inside `valid`. The file is read on every use, so a change takes effect at once, with no restart.

Flags include at least:
- each metric out of its range;
- drift beyond a slope limit;
- a stuck or noisy sensor;
- `device_silent`: no reading for 3 intervals, using the device interval from the readings themselves (the median gap).

### Endpoints

All of these need the bearer token, like the existing ones.

| Endpoint | Returns |
|---|---|
| `GET /stats?device=&window=24h\|7d\|30d` | Per-metric statistics as above, plus `flags` and code-set `severity` for that window |
| `GET /reports?device=&since=&until=&limit=` | Reports, newest first. `since` is inclusive and `until` exclusive, like `/readings`. `limit` is 1–1000, default 100 |
| `GET /reports/latest?device=` | The newest report, or 404 |
| `GET /readings` | Unchanged, except the `limit` cap rises from 1000 to 5000 so a 30-day chart is one request |
| `GET /thresholds` | The current ranges and flag limits |
| `PUT /thresholds` | Replaces them. The whole object is validated (including target inside valid) and written atomically. Returns 422, leaving the file unchanged, if it's invalid |

`flags` is returned as parsed JSON, not as a string.

### Reviewer runner

`agent/run_review.py` runs from a systemd user timer every 10 minutes, using the same venv and database:

1. Load the window's readings from SQLite.
2. Compute the statistics and flags with `stats.py`.
3. Ask `llm.should_call_model()`: did the flag set change, or has a day passed?
4. If yes, call `llm.review()` and insert a `reports` row. If Ollama fails, the template report is stored with `source = 'template'`.

It holds no state beyond the database and the existing `should_call_model` state file.

Files added under `systemd/`:
- `envmonitor-review.service` (oneshot)
- `envmonitor-review.timer` (`OnCalendar=*:0/10`, `Persistent=true`)

## Part 2: Android app (new repo, `EnvMonitorApp`)

### Stack

- Kotlin, Jetpack Compose with Material 3, minimum API 26.
- OkHttp and Retrofit with kotlinx.serialization.
- Vico for charts.
- WorkManager for background checks.
- No local database. The last successful snapshot of each screen is saved in DataStore, so the app opens instantly with an "updated X ago" label.

### Layers

- **`PiApi`:** Retrofit interface for `/health`, `/readings`, `/stats` and `/reports`. An OkHttp interceptor adds `Authorization: Bearer <token>`.
- **`Repository`:** turns API calls into screen models and maps failures to `Offline`, `TokenRejected` (401) or `ServerError`.
- **One ViewModel per screen,** holding UI state only.

### Screens

1. **Now:**
   - A severity banner (green `ok`, amber `watch`, red `act`) with the latest report's headline.
   - A card each for pH, EC and temperature: latest value, 24-hour mean ± standard deviation, and a drift arrow from the slope.
   - "Last reading N min ago". It becomes a warning when that is longer than two device intervals.
2. **Chart:**
   - Metric tabs for pH, EC and temperature, and window chips for 24h, 7d and 30d.
   - A line chart with a shaded mean ± 1 standard deviation band.
   - Report markers along the top, coloured by severity. Tapping one opens a bottom sheet with the headline, summary and flags.
   - The marker layer takes a marker type, so pump corrections can be added later.
3. **Reports:** newest first, with a severity filter. Tapping one opens a detail view showing the window, flags and source. A template report is labelled "automatic summary".
4. **Settings:**
   - Server address, default `http://192.168.1.50:8000`.
   - Token.
   - Device name, default `envmonitor-1`.
   - Alerts on/off.
   - **Ranges:** ideal low and high for pH, EC and temperature, with the sensor-fault limits in a collapsed "Sensor fault limits" section. Save sends `PUT /thresholds`, and a 422 shows the server's message next to the field.
   - "Test connection": calls `/health`, then `/reports/latest`, so a wrong token shows up immediately.

### Refresh

Pull to refresh, plus an automatic refresh every 60 s while a screen is visible.

### Security

- The token is stored encrypted, with a key in the Android Keystore.
- Cleartext HTTP must be allowed, because the address is configurable. Settings shows a warning when the host isn't a private (RFC 1918) or VPN (100.64.0.0/10) address.

### Alerts

- A WorkManager periodic job runs every 15 minutes, with a network-connected constraint. It requests `/reports?since=<last seen created_at>`. Because `since` is inclusive, it ignores reports whose `id` is at or below the last seen `id`. It shows a notification for each remaining `watch` or `act` report, then saves the newest `id` and `created_at`.
- On first run it saves the latest report without alerting, so installing the app doesn't send a burst of old alerts.
- An unreachable Pi gives no alert, because the phone may simply be away from home. The app shows it when opened.
- A silent device reaches the phone as a `device_silent` report from the Pi, so there's only one alert path.

## Errors

| Condition | App shows |
|---|---|
| Pi unreachable | Last snapshot with an "Offline, updated X ago" banner |
| 401 | "Token rejected", with a button to Settings |
| 5xx | "Server error", keeping the last snapshot |
| Report with `source = 'template'` | The report, labelled "automatic summary" |

## Testing

- **Pi:**
  - pytest for `stats.py`, using recorded rows and checking the expected flags. Cases include the pH ≈ 15.6 sensor fault and a silent device.
  - API tests with FastAPI's TestClient on a temporary database.
  - `run_review.py` tested with a fake `llm.review`: one row per flag change, none for repeats.
  - The existing `selftest.py` moves into pytest.
- **App:**
  - JUnit tests for `Repository` against OkHttp's MockWebServer, including 401, a timeout and an empty database.
  - ViewModel state tests.
  - One Compose smoke test per screen.
  - The alert worker tested with a fake API: alerts once, never repeats, and stays silent on first run.
- **Manual:** on the user's phone against the real Pi, including stopping the API service to see the offline state.

## Build order

1. **Pi:**
   - `thresholds.json` (needs the user's ranges);
   - `stats.py` with tests;
   - `reports` table;
   - `/stats` and `/reports` endpoints;
   - the reviewer runner and timer.
2. **App:** Settings and Now, then Chart, then Reports, then alerts.

Each step is usable on its own: after step 1 the reports can be read with curl.

## Future: pH correction pump (outline only, gets its own spec)

**Where the logic lives:**
- **The Pi decides** whether and how much to dose, since it has the history, statistics and flags.
- **The ESP32 executes and enforces hard limits locally:**
  - a maximum dose per command;
  - a minimum interval between doses;
  - a daily cap;
  - refusing during a calibration hold or when the latest reading is flagged as a sensor fault.

  A Pi bug or a lost link then can't overdose the water.

**Approval:**
- Dosing starts as "suggest, user approves in the app". Automatic dosing comes later.
- The app's approval is sent to the Pi, which sends the command to the ESP32. The app never talks to the device directly.

**Records:**
- Each dose is a `corrections` row: requested and executed times, ml, direction, reason, linked `report_id`, pH before, and pH after (filled in from the next reading).
- It's shown on the chart as a second marker type.

**Prerequisite:** the ESP32 needs an authenticated command endpoint. Its web pages have no login today.

## Out of scope

- iOS.
- Push alerts outside the home network.
- Editing device settings or calibration from the app.
- Multiple devices in the UI. The API supports `device`, but the app shows one device.
