# Tank events: top-ups and feedings (device-first)

Date: 2026-11-15, revised the same day from a Pi-centred design to device-first. Spans two repos: EnvMonitor (detection, recent events, UI, sync) and PiServer (long-term store).

## Why

The tank owner tops up with deionized water most of the time, sometimes with tap water, and feeds rarely. Each changes the water chemistry: a DI top-up dilutes EC and the tank's already near-zero buffering, a tap top-up raises pH, and food raises EC. Without a record of what was done and when, pH and EC swings can't be told apart from biology (the daily CO₂ dip after lights-off) or from sensor faults.

The owner may sell this as a product. Each unit must work on its own, with no Pi, and send its records to long-term storage. That's the Pi today and a cloud service later. Moving to the cloud should mean building the same small API there and changing the device's URL setting.

The end goal, not part of this build, is for the reviewer's LLM step (upstream, on the Pi or in the cloud) to use events to suggest actions such as "top up", "add buffer" or "the dip after Tuesday's DI top-up was deeper than usual".

## Goals

1. The device detects top-ups (and later feedings) from its own readings, and keeps its recent events on flash.
2. The owner can log events and confirm, relabel, reject or delete them from the device web app, with or without the Pi.
3. The web app shows events as markers on the pH and EC charts and in an events table.
4. The device syncs every event, including later edits and deletions, to the Pi through the same configurable URL and token it already uses for readings. The Pi keeps them permanently.
5. Each record carries the EC and pH change around it, so the upstream reviewer can use it later.

## Non-goals

- LLM suggestions that use events (a later build).
- The Android app. It will be revised to match the web app later.
- Editing events on the Pi or in the cloud. The device is the only writer for now, so sync is one-way: device to Pi. Two-way sync becomes a design question when a cloud UI exists.
- Multi-device accounts and cloud hosting. The API is shaped to allow them later; nothing more.
- Detecting buffer doses or water changes. They can be logged by hand as their own kinds.

## Anti-goals (a failure even if it works)

- A detector that sprays false events from noisy readings.
- Losing the owner's corrections. A rejected event stays rejected and is never recreated. An edit is never overwritten by the detector.
- Losing events that haven't synced yet because the device's store filled up or the Pi was down.
- Breaking the device's limits: one slow step per `loop()` pass, no I/O under locks, little RAM (ESP32-C3, see EnvMonitor `CLAUDE.md`).

## Evidence from real data (Nov 5–15, 2026, 1,609 readings, 10-minute interval)

- EC is about 234–257 µS. The median change between consecutive readings is 0.43 µS.
- Top-ups appear as a step-down of 4–11 µS in EC, about once a day. The rule below finds exactly 9 on this data, at a threshold of either 3.0 or 4.0 µS (UTC): 11-05 21:16, 11-06 12:56, 11-07 15:56, 11-08 14:33, 11-10 01:23, 11-10 19:43, 11-11 18:23, 11-13 01:53, 11-13 21:23.
- Tap versus DI can't be read from pH yet: most top-ups fell inside the daily CO₂ dip (08:00–16:00 local) or its recovery. A pH rule mislabelled 4 of 9.
- No feeding happened in this period, so the feeding signature is unknown.
- pH readings were noisy (a median of 0.11 between consecutive readings). A firmware fix is on EnvMonitor branch `ph-hum-sampling` and hasn't been verified on the device yet.

The analysis script and data copy are in `C:\Users\user\ClaudeProjects\Llama\ph-review\`.

## Approaches considered

- **A. The Pi detects and stores; the device displays.** This was the first design. The device depends on the Pi for the feature, which doesn't suit a product sold on its own.
- **B. The device is the only database.** Rejected: there's room for only about 33 hours of readings, a reflash or board failure loses everything, and a business needs one central store across many devices.
- **C. Device-first, with upstream long-term storage (chosen).** The device does detection, recent storage and the UI, and works offline. The Pi, later the cloud, is the permanent record and runs the heavy analysis. The device already syncs readings this way.

## Design

### Event record (shared by the device and the Pi)

| Field | Notes |
|---|---|
| `uid` | Globally unique text. Device events: `<device>:<seq>`, where `seq` is a counter that's never reused and is saved with the events. Pi backfill: `pi-backfill:<origin_at>` |
| `device` | the device name from its API settings |
| `occurred_at` | UTC `YYYY-MM-DDTHH:MM:SSZ`. For detected events, the time of the first reading after the step |
| `origin_at` | the time a detected event was first found. Edits never change it. It stops the detector recreating an event whose time the owner moved |
| `kind` | `topup`, `feeding`, `buffer`, `water_change` or `other` |
| `detail` | for top-ups: `di`, `tap` or `unknown`. Otherwise null |
| `source` | `detected` or `manual` |
| `status` | `suggested` (detected and unreviewed), `confirmed` or `rejected`. Manual events start `confirmed` |
| `ec_before`, `ec_after`, `ph_before`, `ph_after` | medians of 6 readings before and 6 from the event onward. Filled for manual events once those readings exist |
| `note` | optional, 200 characters or fewer |
| `updated_at` | UTC, set on every change (device NTP clock) |

### Device

- **Detection:** runs after each recorded reading, over the last 12 readings in the reading log. Comparing the median EC of readings 1–6 with readings 7–12, a drop of at least `topup_min_drop` means a top-up at reading 7. A rise of at least `feeding_min_rise`, only when `feeding_enabled` is on, means a feeding. Windows with a missing value or a gap over 25 minutes are skipped.
  - Because it needs 6 readings after the step, an event appears about an hour after it happened.
  - A candidate within 2 hours (by `occurred_at` or `origin_at`) of an existing event of the same kind, including rejected ones, is dropped.
  - When two candidates fall within 2 hours, the larger median drop wins, and an exact tie goes to the larger mean drop, which peaks at the step itself. Since the window slides one reading at a time, a new candidate within 2 hours of a weaker suggested event replaces it, but only while that event is still `suggested` and unedited.
  - Detected top-ups get `detail = unknown`. The owner sets DI or tap when confirming.
- **Settings:** `topup_min_drop` (default 3.0), `feeding_min_rise` (5.0) and `feeding_enabled` (false) are stored in NVS. They're read and saved through the device's settings, so changing them needs no firmware update.
- **Storage:** up to 100 events in `/events.txt` on LittleFS, plus the next `seq`. The list is changed in RAM under a lock and saved from `loop()` as a slow step, the same way readings are. When full, the oldest synced event is dropped first. An unsynced event is dropped only if every event is unsynced, and that's counted and shown in Diagnostics.
- **Sync:** every event changed since its last successful sync is marked dirty. `loop()` sends one dirty event per pass as a slow step: `PUT <url>/events/<uid>` with the full record as JSON and the existing token, 3 s timeouts and backoff.
  - A 200 or 201 clears the dirty flag, unless the event changed again while the request was in flight.
  - Deleting a manual event locally keeps a tombstone (`deleted: true`) until a successful PUT, then removes it.
  - Readings keep their own queue. Slow-step order: readings upload, then event save, then event sync, then settings write, then Pi fetch.
- **Device API:** `GET /api/events` returns the stored events, newest first, without tombstones. `POST /api/events` creates, updates or deletes events with a form body. Detected events can be rejected but not deleted. Handlers change RAM only and reply at once.
- **Web app:** event markers on the pH and EC charts, with suggested events dashed. Below the charts, an events table with Confirm, Reject or Delete, and Edit, plus a "Log event" form. All of it reads and writes the device, so it works with the Pi down. Each row shows a small "not yet backed up" mark while it's dirty.

### Pi (long-term store)

- **`events` table:** the record above, plus `received_at`. `uid` is unique.
- **`PUT /events/{uid}`:** adds or updates an event; the device sends it with the token. The latest change wins: an update whose `updated_at` is older than the stored one is ignored and still returns 200, so the device stops resending. `deleted: true` keeps a hidden tombstone, so a late older version can't bring the event back.
- **`GET /events?device=&days=30&limit=200`:** newest first. For the future Android app, cloud dashboards and the reviewer. Rejected events are included only with `include_rejected=true`.
- **Backfill:** a one-off script runs the same detection rule over the Pi's full reading history. It adds the 9 historical top-ups (uid `pi-backfill:<origin_at>`, `suggested`, `unknown`). These exist only upstream; the device only covers about 33 hours and doesn't need them.
- **Later:** the reviewer reads events from this table. The cloud implements the same two endpoints.

## Constraints

- EnvMonitor: follow its `CLAUDE.md`: locks, one slow step per pass, no I/O under locks, `npm run build && npm run embed` with a 61440-byte gzip cap, host tests with `pio test -e native`, and never upload `data/` to the live device.
- **Sequencing:** the device work builds on branch `ph-hum-sampling` (commit `821dc93`, the pH sampling fix). It starts once the owner has run that build on the device and is happy with it, either merged or branched from its tip.
- PiServer: FastAPI + SQLite on the Pi (`~/envmonitor-api`). The schema change goes through `init_db` without touching existing tables. Deploying needs the owner's OK.
- Thresholds are retuned after the sampling fix is verified.

## Left to the builder

- Exact colours, marker style and table layout, within the web app's existing look.
- The `/events.txt` line format (it must round-trip a note containing spaces and punctuation).
- Test structure, file splits and naming.
