# Tank Events (Pi long-term store) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Pi the permanent store for tank events that devices sync up, and load the historical top-ups from past readings.

**Architecture:** A new `events` table keyed by a device-made `uid`. `PUT /events/{uid}` adds or updates an event, with the newest `updated_at` winning, and `GET /events` lists them. A one-off backfill script runs the shared detection rule over past readings. No detector runs on the Pi regularly; the device does that.

**Tech Stack:** Python 3, FastAPI, pydantic v2, SQLite, pytest (`pythonpath = api agent`).

**Spec:** `docs/superpowers/specs/2026-11-15-tank-events-design.md` (device-first revision). The device side is `C:\Users\user\ClaudeProjects\EnvMonitor\docs\superpowers\plans\2026-11-15-tank-events-device.md`.

## Global Constraints

- Timestamps are UTC text `YYYY-MM-DDTHH:MM:SSZ` (use `utc_text`).
- `kind` is `topup`, `feeding`, `buffer`, `water_change` or `other`. `detail` is `di`, `tap`, `unknown` or null, and only non-null for `topup`. `source` is `detected` or `manual`. `status` is `suggested`, `confirmed` or `rejected`.
- `uid` is 1–80 characters from `[A-Za-z0-9._:-]`. Device uids look like `envmonitor-1:42`. Backfilled uids look like `pi-backfill:2026-11-08T14:33:11Z`.
- `note` is 200 characters or fewer.
- The schema change applies to the live DB through `init_db` (`CREATE TABLE IF NOT EXISTS`) and doesn't touch `readings` or `reports`.
- Every endpoint needs the bearer token.
- Deploying to the Pi needs the owner's explicit OK at that step.

## Review Focus

1. **A device resends an older version after a newer one was stored** (a retry arriving late). Expect: the stored row is unchanged and the reply is 200, so the device clears its dirty flag (Task 2).
2. **A delete tombstone arrives for a uid the Pi never stored.** Expect: 200, nothing stored, no error (Task 2).
3. **A device sends an `occurred_at` with an offset.** Expect: it's stored as UTC (Task 2).
4. **The backfill runs twice.** Expect: no duplicates, because the uid is unique (Task 3).
5. **The backfill runs after the device has already synced an event for the same top-up.** Accept the duplicate: different uids, same `origin_at`. `GET /events` drops a `pi-backfill:` row when a device row of the same kind sits within 2 hours (Task 2).

---

### Task 1: Events table and DB functions

**Files:**
- Modify: `api/schema.sql`, `api/db.py`
- Test: `tests/test_events_db.py`

**Interfaces:**
- Produces, in `db`:
  - `upsert_event(conn, event: dict) -> str`. `event` holds every record field from the spec plus `deleted: bool`. It returns `"stored"`, `"stale"` (an existing row has a newer `updated_at`, so nothing changes), `"deleted"` or `"absent"` (a delete for a uid that doesn't exist).
  - `list_events(conn, device: str | None, since: str, limit: int, include_rejected: bool) -> list[dict]`: newest `occurred_at` first. It leaves out `pi-backfill:` rows that have a non-backfill row of the same kind within 2 hours.

- [ ] **Step 1: Write the failing tests**

```python
def test_init_db_twice_keeps_readings(tmp_path): ...
def test_upsert_inserts_then_updates_newer(conn):
    assert db.upsert_event(conn, ev(updated_at="2026-11-15T10:00:00Z")) == "stored"
    assert db.upsert_event(conn, ev(updated_at="2026-11-15T11:00:00Z", status="confirmed")) == "stored"
def test_upsert_ignores_older(conn): ...          # newer stored, older sent -> "stale", row unchanged
def test_delete_and_delete_absent(conn): ...       # "deleted", then the same again -> "absent"
def test_list_hides_rejected_and_shadowed_backfill(conn): ...
```

- [ ] **Step 2: Run them and check they fail**

Run: `pytest tests/test_events_db.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement the table and functions**

The table has the spec fields, `received_at` defaulting to now, `uid TEXT UNIQUE NOT NULL`, CHECK constraints for the enums, and an index on `(device, occurred_at)`.

- [ ] **Step 4: Run them and check they pass**

Run: `pytest`. Expected: all PASS.

- [ ] **Step 5: Commit**

`git commit -m "Add events table for synced device events"`

---

### Task 2: Events API

**Files:**
- Modify: `api/app.py`, `README.md` (API section)
- Test: `tests/test_api_events.py`

**Interfaces:**
- Consumes: Task 1.
- Produces (the device plan depends on these exact shapes):
  - `PUT /events/{uid}` takes a JSON body `{device, occurred_at: AwareDatetime, origin_at?: AwareDatetime, kind, detail?, source, status, ec_before?, ec_after?, ph_before?, ph_after?, note?, updated_at: AwareDatetime, deleted?: bool}`. It returns 201 when created and 200 otherwise (updated, stale, deleted or absent), with `{"result": "<upsert result>"}`. It returns 422 for an invalid uid, enum value or note length, or for a non-null `detail` on a kind other than `topup`.
  - `GET /events?device=&days=30&limit=200&include_rejected=false` returns `{"events": [ {uid, device, occurred_at, origin_at, kind, detail, source, status, ec_before, ec_after, ph_before, ph_after, note, updated_at} ]}`. `days` is 1–365 and `limit` is 1–1000.

- [ ] **Step 1: Write the failing tests**

```python
def test_put_creates_201_then_updates_200(client, auth): ...
def test_put_stale_returns_200_and_keeps_newer(client, auth): ...
def test_put_offset_times_stored_utc(client, auth):
    # occurred_at "2026-11-15T09:30:00-05:00" -> GET shows "2026-11-15T14:30:00Z"
def test_put_deleted_removes_row_and_absent_is_200(client, auth): ...
def test_put_bad_uid_kind_or_detail_is_422(client, auth): ...
def test_get_newest_first_hides_rejected(client, auth): ...
def test_events_need_token(client): ...
```

- [ ] **Step 2: Run them and check they fail**

Run: `pytest tests/test_api_events.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement the `EventIn` pydantic model and the two endpoints**

- [ ] **Step 4: Run them and check they pass**

Run: `pytest`. Expected: all PASS.

- [ ] **Step 5: Document both endpoints in the README, then commit**

`git commit -am "Add events sync and list API"`

---

### Task 3: Backfill script

**Files:**
- Create: `agent/events.py` (detection rule), `agent/backfill_events.py`
- Test: `tests/test_events_detect.py` (uses `helpers.rows`)

**Interfaces:**
- Produces: `events.detect(rows: list[dict], topup_min_drop: float = 3.0) -> list[dict]`, with keys `kind="topup"`, `occurred_at`, `origin_at`, `detail="unknown"`, `ec_before`, `ec_after`, `ph_before` and `ph_after`. It's the same rule the device uses (spec, Device, Detection), top-ups only: at index i with 6 ≤ i ≤ len−6, the median EC of rows[i−6:i] against rows[i:i+6]; skip any window with a null EC or a gap over 25 minutes; keep the largest drop within any 2 hours.
- `backfill_events.py [--device envmonitor-1] [--min-drop 3.0]` upserts each event with uid `pi-backfill:<origin_at>`, `source="detected"`, `status="suggested"` and `updated_at=now`, and prints `occurred_at` and ΔEC for each.

- [ ] **Step 1: Write the failing tests**

```python
def test_step_down_gives_one_topup_at_first_lower_reading():
    r = rows(ec=[250]*12 + [244]*12, ph=[5.6]*24)
    [e] = detect(r)
    assert e["occurred_at"] == r[12]["measured_at"] and e["ec_before"] == 250 and e["ec_after"] == 244
def test_noise_below_threshold_gives_nothing(): ...
def test_two_drops_within_two_hours_keep_largest(): ...
def test_null_or_gap_window_skipped(): ...
```

- [ ] **Step 2: Run them and check they fail**

Run: `pytest tests/test_events_detect.py -v`. Expected: FAIL.

- [ ] **Step 3: Implement `detect` and the script**

- [ ] **Step 4: Run them and check they pass**

Run: `pytest`. Expected: PASS.

- [ ] **Step 5: Run the acceptance check on a copy of the real data**

```bash
cp C:/Users/user/ClaudeProjects/Llama/ph-review/data/readings.db* "$TMP/" && ENVMONITOR_DB="$TMP/readings.db" python agent/backfill_events.py
```

Expected: exactly the 9 top-ups at 11-05 21:16, 11-06 12:56, 11-07 15:56, 11-08 14:33, 11-10 01:23, 11-10 19:43, 11-11 18:23, 11-13 01:53 and 11-13 21:23 UTC. Running it a second time stores nothing new.

- [ ] **Step 6: Commit**

`git add agent tests && git commit -m "Add events backfill from reading history"`

---

### Task 4: Deploy to the Pi (needs the owner's OK)

- [ ] **Step 1: Ask the owner to approve the deploy and the backfill on the live DB**

- [ ] **Step 2: Back up the live DB**

`ssh pi@192.168.1.50 'cd ~/envmonitor-api && .venv/bin/python -c "import sqlite3;s=sqlite3.connect(\"data/readings.db\");d=sqlite3.connect(\"data/readings-backup-$(date +%F).db\");s.backup(d)"'`. Expected: a non-empty backup file.

- [ ] **Step 3: Copy the files into the flat `~/envmonitor-api/` folder, then restart**

Copy `api/app.py`, `api/db.py`, `api/schema.sql`, `agent/events.py` and `agent/backfill_events.py`, then run `systemctl --user restart envmonitor-api`.

- [ ] **Step 4: Run the backfill on the Pi**

`.venv/bin/python backfill_events.py`. Expected: the 9 historical top-ups plus any found since.

- [ ] **Step 5: Check the live API**

`curl -H "Authorization: Bearer $(cat api_token)" "localhost:8000/events?days=60"`. Expected: `{"events": [...]}` with those events, and `envmonitor-api` active.
