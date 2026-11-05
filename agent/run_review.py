"""Reviews the last 24 hours of readings and stores a report when the flags change or a day passes.

Run every 10 minutes by envmonitor-review.timer. Code sets the flags and severity; the model only
writes the headline and summary, and a template is stored when the model can't be reached.
"""
import hashlib
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import db
import llm
import stats

HERE = Path(__file__).parent
STATE_PATH = HERE / "data" / "review_state.json"
WINDOW = timedelta(hours=24)


def utc_text(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(db_path, thresholds_path, state_path, device, now, review=llm.review):
    """Returns the new report's id, or None when the flags are unchanged and a day hasn't passed."""
    db.init_db(db_path)
    start = now - WINDOW
    with db.connect(db_path) as conn:
        rows = db.readings_between(conn, device, utc_text(start), utc_text(now))
    window_stats = stats.window_stats(rows)
    flags = stats.find_flags(rows, window_stats, stats.load_thresholds(thresholds_path), now)
    flag_ids = [flag["id"] for flag in flags]
    if not llm.should_call_model(flag_ids, state_path, now=now.timestamp()):
        return None
    result = review(flag_ids, stats.facts_for(window_stats, flags), few_shot=True)
    report = {
        "device": device,
        "created_at": utc_text(now),
        "window_start": rows[0]["measured_at"] if rows else utc_text(start),
        "window_end": rows[-1]["measured_at"] if rows else utc_text(now),
        "severity": result["severity"].lower(),
        "flags": flags,
        "headline": result["headline"],
        "summary": result["summary"],
        "source": result["source"],
        "model": llm.MODEL if result["source"] == "model" else None,
        "duration_s": round(sum(attempt.get("seconds", 0) for attempt in result["attempts"]), 1),
        "flag_hash": hashlib.sha256(",".join(sorted(flag_ids)).encode()).hexdigest(),
    }
    with db.connect(db_path) as conn:
        return db.insert_report(conn, report)


def main():
    db_path = Path(os.environ.get("ENVMONITOR_DB", HERE / "data" / "readings.db"))
    thresholds_path = Path(os.environ.get("ENVMONITOR_THRESHOLDS", HERE / "thresholds.json"))
    device = os.environ.get("ENVMONITOR_DEVICE", "envmonitor-1")
    report_id = run(db_path, thresholds_path, STATE_PATH, device, datetime.now(timezone.utc))
    print(f"stored report {report_id}" if report_id else "flags unchanged; no report")
    return 0


if __name__ == "__main__":
    sys.exit(main())
