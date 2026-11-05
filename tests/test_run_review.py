from datetime import datetime, timedelta, timezone

import pytest

import db
import llm
import run_review
from helpers import REPO_EXAMPLE, utc

NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


class FakeReview:
    """Stands in for llm.review: records each call and answers like the model would."""

    def __init__(self):
        self.calls = []

    def __call__(self, flag_ids, facts, **options):
        self.calls.append({"flag_ids": flag_ids, "facts": facts, **options})
        return {"severity": llm.severity_for(flag_ids), "headline": "Headline", "summary": "Summary.",
                "actions": [], "source": "model", "attempts": [{"seconds": 70.0}, {"seconds": 6.5}]}


@pytest.fixture
def paths(tmp_path):
    database = tmp_path / "readings.db"
    db.init_db(database)
    return {"db_path": database, "thresholds_path": REPO_EXAMPLE, "state_path": tmp_path / "state.json"}


def add_readings(database, ph_values, last_minutes_ago=10, ec=500, temp=70.0):
    with db.connect(database) as conn:
        for i, ph in enumerate(ph_values):
            at = NOW - timedelta(minutes=last_minutes_ago + 10 * (len(ph_values) - 1 - i))
            conn.execute("INSERT INTO readings (device, measured_at, ph, ec, water_temp_f) VALUES (?, ?, ?, ?, ?)",
                         ("envmonitor-1", utc(at), ph, ec, temp))


def stored(database):
    with db.connect(database) as conn:
        return db.list_reports(conn, None, None, None, 100)


def run(paths, review, now=NOW):
    return run_review.run(device="envmonitor-1", now=now, review=review, **paths)


def test_first_run_stores_one_report(paths):
    add_readings(paths["db_path"], [15.6] * 3)
    report_id = run(paths, FakeReview())
    [row] = stored(paths["db_path"])
    assert row["id"] == report_id and row["severity"] == "act" and row["source"] == "model"
    assert row["flags"][0]["id"] == "ph_out_of_range" and row["model"] == llm.MODEL and row["duration_s"] == 76.5
    assert row["created_at"] == "2026-11-05T00:00:00Z"
    assert row["window_start"] == "2026-11-04T23:30:00Z" and row["window_end"] == "2026-11-04T23:50:00Z"


def test_same_flags_within_a_day_store_nothing(paths):
    add_readings(paths["db_path"], [15.6] * 3)
    review = FakeReview()
    run(paths, review)
    assert run(paths, review, now=NOW + timedelta(minutes=10)) is None
    assert len(review.calls) == 1 and len(stored(paths["db_path"])) == 1


def test_changed_flags_store_a_new_report(paths):
    add_readings(paths["db_path"], [15.6] * 3)
    review = FakeReview()
    run(paths, review)
    add_readings(paths["db_path"], [6.2], last_minutes_ago=-5, ec=6000)  # adds an EC fault
    assert run(paths, review, now=NOW + timedelta(minutes=10)) is not None
    assert len(stored(paths["db_path"])) == 2


def test_template_report_is_stored_when_model_unreachable(paths, monkeypatch):
    monkeypatch.setattr(llm, "OLLAMA_URL", "http://127.0.0.1:9/api/chat")  # nothing listens here
    add_readings(paths["db_path"], [15.6] * 3)
    run(paths, llm.review)
    [row] = stored(paths["db_path"])
    assert row["source"] == "template" and row["model"] is None and row["severity"] == "act"


def test_facts_passed_to_review_include_normal_lines(paths):
    add_readings(paths["db_path"], [15.6] * 3)
    review = FakeReview()
    run(paths, review)
    facts = review.calls[0]["facts"]
    assert facts[0].startswith("pH sensor fault") and "EC normal: 500-500 uS/cm." in facts
    assert review.calls[0]["few_shot"] is True


def test_empty_window_uses_window_bounds(paths):
    run(paths, FakeReview())
    [row] = stored(paths["db_path"])
    assert row["window_start"] == "2026-11-04T00:00:00Z" and row["window_end"] == "2026-11-05T00:00:00Z"
    assert [f["id"] for f in row["flags"]] == ["device_silent"] and row["severity"] == "watch"


def test_main_exits_0_with_a_template_report(paths, monkeypatch):
    monkeypatch.setattr(llm, "OLLAMA_URL", "http://127.0.0.1:9/api/chat")
    monkeypatch.setenv("ENVMONITOR_DB", str(paths["db_path"]))
    monkeypatch.setenv("ENVMONITOR_THRESHOLDS", str(REPO_EXAMPLE))
    monkeypatch.setattr(run_review, "STATE_PATH", paths["state_path"])
    add_readings(paths["db_path"], [15.6] * 3, last_minutes_ago=0)
    assert run_review.main() == 0
    assert stored(paths["db_path"])[0]["source"] == "template"


def test_broken_thresholds_still_store_a_report(paths, tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{bad")
    add_readings(paths["db_path"], [6.2] * 3)
    run_review.run(device="envmonitor-1", now=NOW, review=FakeReview(),
                   db_path=paths["db_path"], thresholds_path=broken, state_path=paths["state_path"])
    assert [f["id"] for f in stored(paths["db_path"])[0]["flags"]] == ["thresholds_invalid"]
