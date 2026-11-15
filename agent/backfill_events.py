"""One-off: finds top-ups in the stored reading history and saves them as suggested events.

Usage: python backfill_events.py [--device envmonitor-1] [--min-drop 3.0]
Uses ENVMONITOR_DB like the API. Safe to run again: events already stored are left as they are.
"""
import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import db
import events

HERE = Path(__file__).parent


def backfill(db_path, device, min_drop, now_text):
    """Stores new backfilled top-ups for device and returns them. A top-up within 2 hours of one already
    backfilled is skipped, so reruns never duplicate or overwrite."""
    db.init_db(db_path)
    with db.connect(db_path) as conn:
        rows = db.readings_between(conn, device, "0000", "9999")
        added = []
        for event in events.detect(rows, topup_min_drop=min_drop):
            uid = db.BACKFILL_PREFIX + event["origin_at"]
            # A rerun can see the same step from a slightly different window once more readings arrive
            nearby = conn.execute(
                "SELECT 1 FROM events WHERE device = ? AND kind = ? AND uid LIKE 'pi-backfill:%'"
                " AND abs(julianday(origin_at) - julianday(?)) <= 2.0 / 24",
                (device, event["kind"], event["origin_at"])).fetchone()
            if nearby:
                continue
            record = {**event, "uid": uid, "device": device, "source": "detected", "status": "suggested",
                      "note": None, "updated_at": now_text}
            db.upsert_event(conn, record)
            added.append(record)
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--device", default=os.environ.get("ENVMONITOR_DEVICE", "envmonitor-1"))
    parser.add_argument("--min-drop", type=float, default=3.0)
    args = parser.parse_args()
    db_path = Path(os.environ.get("ENVMONITOR_DB", HERE / "data" / "readings.db"))
    now_text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    added = backfill(db_path, args.device, args.min_drop, now_text)
    for event in added:
        print(f"{event['occurred_at']}  EC {event['ec_before']:.1f} -> {event['ec_after']:.1f}"
              f"  ({event['ec_after'] - event['ec_before']:+.1f})")
    print(f"{len(added)} new top-up(s) stored")
    return 0


if __name__ == "__main__":
    sys.exit(main())
