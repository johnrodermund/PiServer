# Pi statistics, stored reports and reviewer timer: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Pi computes window statistics and flags, stores one LLM report per flag change or day, and serves both through `/stats` and `/reports`, ready for the Android app.

**Architecture:**
- **Pure logic:** `agent/stats.py` holds pure functions shared by the API and the reviewer.
- **Database access:** `api/db.py` owns SQLite access and the schema.
- **Reviewer:** `agent/run_review.py` is a oneshot run every 10 minutes by a systemd user timer. It reuses `llm.review()` and `llm.should_call_model()`.
- **Deployment:** on the Pi, every `.py` file is copied flat into `~/envmonitor-api`, so imports are plain module names. In the repo, pytest's `pythonpath` covers both `api` and `agent`.

**Tech Stack:** Python 3.13, FastAPI 0.162, Uvicorn 0.54, SQLite (WAL), pytest and httpx (dev only), systemd user units.

**Spec:** `docs/superpowers/specs/2026-11-04-android-app-design.md` (Part 1). The Android app (Part 2) gets its own plan after this one ships.

## Global Constraints

- **Timestamps:** UTC text `YYYY-MM-DDTHH:MM:SSZ` everywhere, produced by `utc_text()`.
- **Auth:** every endpoint except `/health` needs `Authorization: Bearer <token>`.
- **Severity:** set by code only (`llm.severity_for`). It's stored and returned in lowercase: `ok`, `watch` or `act`.
- **Report source:** `source` is `model` or `template`.
- **Windows:** `24h`, `7d` and `30d`.
- **Limits:**
  - `/readings` limit: 1–5000, default 100.
  - `/reports` limit: 1–1000, default 100.
- **`since` and `until`:** `since` is inclusive and `until` exclusive.
- **Repo hygiene:** never commit `api_token`, the database, `data/` or `thresholds.json`. Commit `thresholds.example.json`.
- **Changing the Pi:** ask the user before any change on the Pi (global CLAUDE.md). Task 8 is the only task that touches it.
- **Commits:** use the repo identity `johnrodermund <350496271+johnrodermund@users.noreply.github.com>`, and end the message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A metric that is null in some or all rows** (failed sensor). Statistics skip nulls. A metric with no values gives `null` statistics, not a crash. Test in Task 2.
2. **Fewer than 2 readings in a window.** Count 1 gives std `0.0` and slope `null`. Count 0 gives `null` for the metric. Test in Task 2.
3. **An empty database or a long gap.** `/stats` returns 200. `device_silent` fires using the default 600 s interval when no interval can be measured. Test in Task 3.
4. **`since` or `until` with a non-UTC offset** on `/reports`. It's converted to UTC before comparing. Test in Task 5.
5. **Ollama unreachable while the timer runs.** A template report is stored and the run exits 0, so the timer doesn't go into a failed state. Test in Task 7.

---

### Task 1: Test harness, configurable paths, schema on startup

**Files:**
- Create: `pytest.ini`, `requirements-dev.txt`, `tests/conftest.py`, `tests/test_llm.py`, `api/db.py`
- Modify: `api/app.py`, `api/schema.sql`, `agent/bench_new.py`, `.gitignore`, `README.md`
- Delete: `agent/selftest.py`

**Interfaces:**
- Produces:
  - `db.connect(path: Path) -> sqlite3.Connection`, with `row_factory = sqlite3.Row`.
  - `db.init_db(path: Path) -> None`, which runs `schema.sql` (found next to `db.py`). The schema is idempotent.
  - `app.DB_PATH`, `app.TOKEN_FILE`, `app.THRESHOLDS_PATH` from the environment variables `ENVMONITOR_DB`, `ENVMONITOR_TOKEN_FILE` and `ENVMONITOR_THRESHOLDS`. Each defaults to its current location next to `app.py` (`data/readings.db`, `api_token`, `thresholds.json`).

- [ ] **Step 1: Write the harness**

  - **`pytest.ini`:**
    ```ini
    [pytest]
    pythonpath = api agent
    testpaths = tests
    ```
  - **`requirements-dev.txt`:** `-r api/requirements.txt`, `pytest==8.4.2` and `httpx==0.28.1`.
  - **`tests/conftest.py`:**
    - When the module loads, before `app` is imported, create a temporary folder.
    - Write `token-for-tests` to a token file there.
    - Set the three environment variables to paths in that folder. The thresholds file is a copy of `thresholds.example.json` once Task 3 adds it; until then, point the variable at a path that doesn't exist.
    - Fixtures:
      - `client`: a `TestClient(app.app)` with a fresh database file per test, made by setting `app.DB_PATH` and calling `db.init_db`.
      - `auth`: `{"Authorization": "Bearer token-for-tests"}`.
- [ ] **Step 2: Move `selftest.py` into `tests/test_llm.py`**

  Keep every assertion as its own `test_*` function, with the same values. The `OLLAMA_URL` override goes in a `monkeypatch` inside the template test. In `agent/bench_new.py`, define `FLAGS` and `FACTS` locally (copied from `selftest.py`), remove the selftest import and the `LIVE_URL` restore, then delete `agent/selftest.py`.
- [ ] **Step 3: Write `tests/test_api_health.py`**

  ```python
  def test_health_needs_no_token(client):
      r = client.get("/health")
      assert r.status_code == 200 and r.json() == {"status": "ok", "readings": 0}

  def test_reports_table_exists_after_startup(client):
      import app, db
      with db.connect(app.DB_PATH) as conn:
          assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0

  def test_wrong_token_is_401(client):
      assert client.get("/readings", headers={"Authorization": "Bearer nope"}).status_code == 401
  ```
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: the `test_api_health` tests fail, because `db` isn't there yet and the `reports` table is missing.
- [ ] **Step 5: Implement**
  - Add the spec's `reports` table and the `reports_by_time` index to `api/schema.sql`, exactly as in the spec.
  - Move `connect` into `db.py` and add `init_db`.
  - In `app.py`, read the paths from the environment, read the token from `TOKEN_FILE` when the module loads, and call `db.init_db(DB_PATH)` in a FastAPI lifespan handler.
  - Add `thresholds.json` to `.gitignore`.
  - Add a "Tests" section to `README.md`: `pip install -r requirements-dev.txt`, then `python -m pytest`.
- [ ] **Step 6: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 7: Commit** with the message "Add pytest harness, configurable paths and the reports table".

### Task 2: Window statistics

**Files:**
- Create: `agent/stats.py`, `tests/test_stats.py`

**Interfaces:**
- Produces:
  - `METRICS: dict[str, str] = {"ph": "ph", "ec": "ec", "temp": "water_temp_f"}` (flag prefix to row column).
  - `WINDOWS: dict[str, timedelta] = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}`.
  - `parse_utc(text: str) -> datetime`: aware and in UTC.
  - `metric_stats(rows: list[dict], column: str) -> dict | None`: the keys are `latest`, `mean`, `std`, `min`, `max`, `slope_per_hour` and `count`. Rows are oldest first. Null values are skipped, and it returns `None` when no value remains.
  - `window_stats(rows: list[dict]) -> dict[str, dict | None]`: keyed by column (`ph`, `ec`, `water_temp_f`).

- [ ] **Step 1: Write the failing tests.** Rows are dicts with `measured_at` and the three columns, 10 minutes apart starting at `2026-11-04T00:00:00Z`.
  ```python
  def test_mean_std_min_max_latest():
      s = metric_stats(rows(ph=[6.0, 6.2, 6.4]), "ph")
      assert s["count"] == 3 and s["latest"] == 6.4 and s["min"] == 6.0 and s["max"] == 6.4
      assert s["mean"] == pytest.approx(6.2) and s["std"] == pytest.approx(0.1633, abs=1e-4)  # population std

  def test_slope_is_per_hour():
      # +0.1 every 10 min = +0.6 per hour
      assert metric_stats(rows(ph=[6.0, 6.1, 6.2, 6.3]), "ph")["slope_per_hour"] == pytest.approx(0.6)

  def test_nulls_are_skipped():
      s = metric_stats(rows(ph=[6.0, None, 6.4]), "ph")
      assert s["count"] == 2 and s["mean"] == pytest.approx(6.2)

  def test_all_null_metric_is_none():
      assert metric_stats(rows(ph=[None, None]), "ph") is None

  def test_single_value_has_zero_std_and_no_slope():
      s = metric_stats(rows(ph=[6.5]), "ph")
      assert s["count"] == 1 and s["std"] == 0.0 and s["slope_per_hour"] is None

  def test_window_stats_keys():
      assert set(window_stats(rows(ph=[6.0]))) == {"ph", "ec", "water_temp_f"}
  ```
- [ ] **Step 2: Run `python -m pytest tests/test_stats.py -q`.** Expected: fails on an ImportError.
- [ ] **Step 3: Implement** with `statistics.fmean` and `statistics.pstdev`. The slope is the ordinary least-squares fit of the values against hours since the first value with data. `rows()` is a test helper in `tests/test_stats.py`.
- [ ] **Step 4: Run the tests.** Expected: they pass.
- [ ] **Step 5: Commit** with the message "Add window statistics".

### Task 3: Thresholds, flags and facts

**Files:**
- Create: `thresholds.example.json`, `tests/test_flags.py`
- Modify: `agent/stats.py`, `agent/llm.py` (`FLAG_TABLE`), `tests/conftest.py` (point `ENVMONITOR_THRESHOLDS` at `thresholds.example.json`), `tests/test_llm.py`

**Interfaces:**
- Consumes: `metric_stats`, `window_stats`, `METRICS` and `parse_utc` from Task 2.
- Produces:
  - `validate_thresholds(data: dict) -> None`: raises `ValueError`, naming the metric, if any `target` isn't inside its `valid` range, or if a range's low end is above its high end.
  - `load_thresholds(path: Path) -> dict`: reads the file and calls `validate_thresholds`.
  - `median_interval_s(rows: list[dict]) -> float | None`: the median gap between consecutive `measured_at` values, or `None` with fewer than 2 rows.
  - `find_flags(rows: list[dict], stats: dict, thresholds: dict, now: datetime) -> list[dict]`: each item is `{"id": str, "evidence": str}`, ordered by `FLAG_TABLE` severity (highest first), then by id.
  - `facts_for(stats: dict, flags: list[dict]) -> list[str]`: the evidence strings, then one "normal" line for each metric with no flag.

**`thresholds.example.json`** uses the user's ranges (given 2026-11-04): `target` is the ideal range and `valid` is the sensor-fault limit. The Pi's `thresholds.json` starts as a copy, and the app edits it later through Task 6.
```json
{
  "ph":   {"valid": [2, 10],   "target": [5.5, 6.5], "drift_per_hour": 0.05, "noisy_std": 0.3},
  "ec":   {"valid": [0, 5000], "target": [200, 1000], "drift_per_hour": 10,   "noisy_std": 50},
  "temp": {"valid": [30, 99],  "target": [60, 80],   "drift_per_hour": 1.0,  "noisy_std": 2.0},
  "stuck_min_count": 6,
  "silent_intervals": 3,
  "default_interval_s": 600
}
```

**Flags.** `{m}` is `ph`, `ec` or `temp`. Numbers are formatted with 2 decimals for pH, 0 for EC (`uS/cm`) and 1 for temperature (`F`). Names in the text are `pH`, `EC` and `Water temperature`. The flags are checked against `FLAG_TABLE` in `llm.py`, which this task updates:

| Id | Fires when | Severity | Evidence text |
|---|---|---|---|
| `{m}_out_of_range` | any value outside `valid` | ACT | `{Name} sensor fault: read {min}-{max} {unit}, {n} of {count} readings outside the valid range {lo}-{hi}.` |
| `{m}_off_target` | `latest` outside `target` and no `_out_of_range` | WATCH | `{Name} off target: latest {latest} {unit}, target {lo}-{hi}.` |
| `{m}_drift` | count ≥ 3 and abs(slope) > `drift_per_hour` | WATCH | `{Name} drifting {up\|down}: {slope:+} {unit} per hour over {count} readings.` |
| `{m}_noisy` | std > `noisy_std` | WATCH | `{Name} noisy: standard deviation {std} {unit} over {count} readings.` |
| `{m}_stuck` | count ≥ `stuck_min_count` and max == min | WATCH | `{Name} stuck: {count} readings all {latest} {unit}.` |
| `device_silent` | `now` minus the last `measured_at` > `silent_intervals` × (`median_interval_s` or `default_interval_s`), including when there are no rows | WATCH | `No reading for {minutes} minutes; readings normally arrive every {interval_min} minutes.` |

The normal line is `{Name} normal: {min}-{max} {unit}.`

**`FLAG_TABLE` changes:**
- Rename `readings_missing` to `device_silent`.
- Rename `temp_sensor_fault` to `temp_out_of_range`, keeping its wording.
- Add the remaining ids from the table above, with their severities. Each action is one sentence telling the owner what to check.
- Keep `ph_adc_decay`, even though nothing computes it yet.

- [ ] **Step 1: Write the failing tests.** Use `now = 2026-11-05T00:00:00Z`, with rows built as in Task 2 and ending 10 minutes before `now` unless the test says otherwise.
  ```python
  def test_ph_sensor_fault_from_the_real_failure():
      flags = ids(rows(ph=[15.5, 15.6, 15.7]))
      assert "ph_out_of_range" in flags and "ph_off_target" not in flags

  def test_evidence_numbers_are_formatted_per_metric():
      ev = evidence(rows(ph=[15.5, 15.6, 15.7]), "ph_out_of_range")
      assert ev == "pH sensor fault: read 15.50-15.70, 3 of 3 readings outside the valid range 2.00-10.00."

  def test_target_outside_valid_is_rejected(tmp_path):
      bad = json.loads(EXAMPLE.read_text()); bad["temp"]["target"] = [10, 99]
      (tmp_path / "t.json").write_text(json.dumps(bad))
      with pytest.raises(ValueError, match="temp"):
          load_thresholds(tmp_path / "t.json")

  def test_off_target_drift_noisy_stuck():
      assert "ph_off_target" in ids(rows(ph=[7.0] * 3))
      assert "ec_drift" in ids(rows(ec=[200, 300, 400]))          # +600 uS/cm per hour
      assert "temp_noisy" in ids(rows(water_temp_f=[60, 75, 90, 60, 75, 90]))
      assert "ph_stuck" in ids(rows(ph=[6.2] * 6))

  def test_device_silent_after_three_intervals():
      assert "device_silent" in ids(rows(ph=[6.2] * 3), last_reading_minutes_ago=31)
      assert "device_silent" not in ids(rows(ph=[6.2] * 3), last_reading_minutes_ago=29)

  def test_no_rows_is_silent_using_default_interval():
      assert ids([]) == ["device_silent"]

  def test_flags_sorted_act_first():
      flags = ids(rows(ph=[15.6] * 3, ec=[200, 300, 400]))
      assert flags[0] == "ph_out_of_range"

  def test_facts_add_normal_lines_for_unflagged_metrics():
      r = rows(ph=[15.6] * 3, ec=[250, 251, 252], water_temp_f=[74.0, 74.5, 75.0])
      facts = facts_for(window_stats(r), find_flags(r, window_stats(r), T, NOW))
      assert "EC normal: 250-252 uS/cm." in facts and "Water temperature normal: 74.0-75.0 F." in facts

  def test_every_flag_id_is_in_flag_table():
      import llm
      for m in ("ph", "ec", "temp"):
          for kind in ("out_of_range", "off_target", "drift", "noisy", "stuck"):
              assert f"{m}_{kind}" in llm.FLAG_TABLE
      assert "device_silent" in llm.FLAG_TABLE
  ```
  `ids`, `evidence`, `T` and `NOW` are test helpers. `T` loads `thresholds.example.json`. In `tests/test_llm.py`, update any assertion that names a renamed id.
- [ ] **Step 2: Run `python -m pytest -q`.** Expected: the new tests fail.
- [ ] **Step 3: Implement** `load_thresholds`, `median_interval_s`, `find_flags` and `facts_for`, update `FLAG_TABLE`, and add `thresholds.example.json`.
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 5: Commit** with the message "Add thresholds, flags and facts for the reviewer".

### Task 4: `/stats` endpoint and the larger `/readings` limit

**Files:**
- Modify: `api/db.py`, `api/app.py`
- Create: `tests/test_api_stats.py`

**Interfaces:**
- Consumes: `stats.WINDOWS`, `window_stats`, `find_flags`, `load_thresholds`, `llm.severity_for`.
- Produces:
  - `db.readings_between(conn, device: str | None, start: str, end: str) -> list[dict]`, oldest first, with `start <= measured_at < end`.
  - `GET /stats?device=&window=24h` (the default window), returning:
    `{"device": str|null, "window": str, "start": str, "end": str, "stats": {column: {...}|null}, "flags": [...], "severity": "ok"|"watch"|"act"}`.
  - `app.now()`: returns the current UTC `datetime`. Tests monkeypatch it.

- [ ] **Step 1: Write the failing tests.** Post readings through `POST /readings` with `auth`, and monkeypatch `app.now`.
  ```python
  def test_stats_for_24h_window(client, auth, ...):
      # 3 readings, ph 6.0/6.2/6.4, last one 10 min before now
      body = client.get("/stats?window=24h", headers=auth).json()
      assert body["stats"]["ph"]["count"] == 3 and body["severity"] == "ok" and body["flags"] == []

  def test_stats_flags_and_severity_lowercase(client, auth, ...):
      # ph 15.6 x3
      body = client.get("/stats", headers=auth).json()
      assert body["severity"] == "act" and body["flags"][0]["id"] == "ph_out_of_range"

  def test_empty_database_is_200_and_silent(client, auth):
      body = client.get("/stats", headers=auth).json()
      assert body["stats"] == {"ph": None, "ec": None, "water_temp_f": None}
      assert [f["id"] for f in body["flags"]] == ["device_silent"]

  def test_unknown_window_is_422(client, auth):
      assert client.get("/stats?window=1y", headers=auth).status_code == 422

  def test_stats_needs_token(client):
      assert client.get("/stats").status_code == 401

  def test_readings_limit_is_5000(client, auth):
      assert client.get("/readings?limit=5000", headers=auth).status_code == 200
      assert client.get("/readings?limit=5001", headers=auth).status_code == 422
  ```
- [ ] **Step 2: Run `python -m pytest tests/test_api_stats.py -q`.** Expected: these tests fail.
- [ ] **Step 3: Implement.**
  - `window` is a `Literal["24h", "7d", "30d"]`.
  - Thresholds are loaded from `THRESHOLDS_PATH` on each request. The file is small, and an edit then needs no restart.
  - Raise the `/readings` `le` to 5000.
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 5: Commit** with the message "Add /stats and raise the /readings limit".

### Task 5: Report storage and the `/reports` endpoints

**Files:**
- Modify: `api/db.py`, `api/app.py`
- Create: `tests/test_api_reports.py`

**Interfaces:**
- Produces:
  - `db.insert_report(conn, report: dict) -> int`: the keys are the spec's `reports` columns except `id`. `flags` is a Python list and is stored as JSON text.
  - `db.list_reports(conn, device: str | None, since: str | None, until: str | None, limit: int) -> list[dict]`: newest first, by `created_at` then `id`, with `flags` parsed back into a list.
  - `GET /reports?device=&since=&until=&limit=`, which takes `AwareDatetime` values passed through `utc_text`, like `/readings`.
  - `GET /reports/latest?device=`, which returns 404 `"No reports yet"` when empty.

- [ ] **Step 1: Write the failing tests.** Insert rows with `db.insert_report` directly.
  ```python
  def test_reports_newest_first_with_parsed_flags(client, auth): ...
      # two reports; body[0]["created_at"] is the later; body[0]["flags"] == [{"id": "ph_out_of_range", "evidence": "..."}]

  def test_since_is_inclusive_until_exclusive(client, auth): ...

  def test_since_with_offset_is_converted_to_utc(client, auth):
      # report at 2026-11-04T23:30:00Z; since=2026-11-04T18:30:00-05:00 includes it, since=...18:31:00-05:00 excludes it

  def test_latest_report_and_404_when_empty(client, auth): ...

  def test_reports_need_token(client):
      assert client.get("/reports").status_code == 401 and client.get("/reports/latest").status_code == 401

  def test_bad_severity_is_rejected_by_the_database(client):
      # insert_report with severity "ACT" raises sqlite3.IntegrityError (CHECK constraint)
  ```
- [ ] **Step 2: Run the tests.** Expected: they fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 5: Commit** with the message "Store reports and serve /reports".

### Task 6: Range settings endpoints

**Files:**
- Modify: `agent/stats.py`, `api/app.py`
- Create: `tests/test_api_thresholds.py`

**Interfaces:**
- Consumes: `stats.validate_thresholds`, `stats.load_thresholds` (Task 3), `app.THRESHOLDS_PATH` (Task 1).
- Produces:
  - `stats.save_thresholds(path: Path, data: dict) -> None`: validates, then writes atomically (a temp file in the same folder, then `os.replace`).
  - `GET /thresholds`: the file's contents.
  - `PUT /thresholds`: the body is the whole object. Pydantic models check the shape:
    - each range is 2 numbers;
    - `drift_per_hour` and `noisy_std` are > 0;
    - `stuck_min_count` is ≥ 2;
    - `silent_intervals` is ≥ 1;
    - `default_interval_s` is > 0.

    A `ValueError` from `validate_thresholds` becomes 422, with its message in `detail`. On success it returns the saved object.

  Both endpoints need the token.

- [ ] **Step 1: Write the failing tests.**
  ```python
  def test_get_returns_current_ranges(client, auth):
      assert client.get("/thresholds", headers=auth).json()["ph"]["target"] == [5.5, 6.5]

  def test_put_saves_and_stats_use_it_at_once(client, auth, ...):
      # reading ph 6.4 -> /stats has no ph_off_target; PUT ph target [5.5, 6.0]; /stats now flags ph_off_target
      # GET /thresholds returns [5.5, 6.0]

  def test_target_outside_valid_is_422_and_file_unchanged(client, auth):
      body = client.get("/thresholds", headers=auth).json(); body["ph"]["target"] = [1, 6.5]
      r = client.put("/thresholds", json=body, headers=auth)
      assert r.status_code == 422 and "ph" in str(r.json()["detail"])
      assert client.get("/thresholds", headers=auth).json()["ph"]["target"] == [5.5, 6.5]

  def test_missing_field_is_422(client, auth): ...

  def test_thresholds_need_token(client):
      assert client.get("/thresholds").status_code == 401 and client.put("/thresholds", json={}).status_code == 401
  ```
  The `client` fixture copies `thresholds.example.json` into the test's temporary folder for each test, so a PUT never touches the repo file.
- [ ] **Step 2: Run `python -m pytest tests/test_api_thresholds.py -q`.** Expected: these tests fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 5: Commit** with the message "Add range settings endpoints".

### Task 7: Reviewer runner and systemd timer

**Files:**
- Create: `agent/run_review.py`, `tests/test_run_review.py`, `systemd/envmonitor-review.service`, `systemd/envmonitor-review.timer`
- Modify: `README.md`

**Interfaces:**
- Consumes: `db.connect`, `db.init_db`, `db.readings_between`, `db.insert_report`, `stats.*`, `llm.review`, `llm.should_call_model`, `llm.MODEL`.
- Produces: `run(db_path: Path, thresholds_path: Path, state_path: Path, device: str, now: datetime, review=llm.review) -> int | None`. It returns the new report id, or `None` when the model call was skipped.
  - **Window:** the last 24 hours before `now`.
  - **`window_start` and `window_end`:** the first and last `measured_at` in the window, or the window bounds when there are none.
  - **`created_at`:** `now`.
  - **Severity:** lowercased.
  - **`model`:** `None` when `source` is `template`.
  - **`duration_s`:** the sum of the attempts' seconds.
  - **`flag_hash`:** SHA-256 of the sorted flag ids joined with `,` (the same digest as `should_call_model`).
  - **`main()`:** reads `ENVMONITOR_DB` and `ENVMONITOR_THRESHOLDS` with the same defaults as `app.py`, plus `ENVMONITOR_DEVICE` (default `envmonitor-1`). The state file is `data/review_state.json`. It always exits 0 after storing a report, template reports included, and exits non-zero only on an unexpected exception.

- [ ] **Step 1: Write the failing tests** with a fake `review` that records its calls.
  ```python
  def test_first_run_stores_one_report(tmp_path): ...
      # readings ph 15.6 x3; run(...) returns an id; the stored row has severity "act", source "model", flags[0]["id"] == "ph_out_of_range"

  def test_same_flags_within_a_day_store_nothing(tmp_path): ...
      # second run 10 min later returns None and the fake was called once

  def test_changed_flags_store_a_new_report(tmp_path): ...

  def test_template_report_is_stored_when_model_unreachable(tmp_path, monkeypatch):
      # real llm.review with llm.OLLAMA_URL = "http://127.0.0.1:9/api/chat"
      # the row has source "template", model None, and severity still set by code

  def test_facts_passed_to_review_include_normal_lines(tmp_path): ...
  ```
- [ ] **Step 2: Run `python -m pytest tests/test_run_review.py -q`.** Expected: these tests fail.
- [ ] **Step 3: Implement** `run` and `main`, then write the units.
  - **`envmonitor-review.service`:** `Type=oneshot`, `WorkingDirectory=%h/envmonitor-api`, `ExecStart=%h/envmonitor-api/.venv/bin/python run_review.py`, `NoNewPrivileges=true`.
  - **`envmonitor-review.timer`:** `OnCalendar=*:0/10`, `Persistent=true`, `WantedBy=timers.target`.
- [ ] **Step 4: Run `python -m pytest -q`.** Expected: all tests pass.
- [ ] **Step 5: Update `README.md`.**
  - Add the new endpoints to the API table.
  - Add `stats.py`, `run_review.py` and the two units to the layout table.
  - Install steps: copy all `api/*.py`, `api/schema.sql` and `agent/*.py` flat into `~/envmonitor-api`; copy `thresholds.example.json` to `thresholds.json` and set the real ranges; enable the timer with `systemctl --user enable --now envmonitor-review.timer`.
  - Remove the "trend agent isn't finished" line.
- [ ] **Step 6: Commit** with the message "Add the reviewer runner and its systemd timer".

### Task 8: Deploy to the Pi and verify (needs the user)

Ask the user before each change on the Pi. The target ranges are already in `thresholds.example.json`. Confirm them with the user before Step 2.

- [ ] **Step 1: Back up the database.**
  ```bash
  ssh pi@192.168.1.50 'cp ~/envmonitor-api/data/readings.db ~/readings-backup-$(date +%F).db'
  ```
  Expected: the backup file exists.
- [ ] **Step 2: Copy the files and create `thresholds.json`** from the example, with the user's ranges.
  - `scp` `api/*.py`, `api/schema.sql` and `agent/*.py` into `~/envmonitor-api/`.
  - Copy the two units into `~/.config/systemd/user/`.
  - Copy `thresholds.example.json` to `~/envmonitor-api/thresholds.json`.
- [ ] **Step 3: Restart the API and start the timer.**
  ```bash
  systemctl --user daemon-reload
  systemctl --user restart envmonitor-api
  systemctl --user enable --now envmonitor-review.timer
  ```
  Expected: `systemctl --user is-active envmonitor-api envmonitor-review.timer` prints `active` twice.
- [ ] **Step 4: Verify with curl from the PC**, reading the token on the Pi and never printing it.
  - `GET /health` returns 200.
  - `GET /stats?window=24h` has `ph`, `ec` and `water_temp_f` statistics that match the device dashboard.
  - After the first timer run (up to 10 min, plus about 76 s for the model), `GET /reports/latest` returns one report with `source` `model`.
  - `systemctl --user list-timers` shows the next run.
- [ ] **Step 5: Push** the PiServer commits to `origin/main` once the user confirms.
