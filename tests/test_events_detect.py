from datetime import timedelta

from events import detect
from helpers import START, rows, utc


def test_step_down_gives_one_topup_at_first_lower_reading():
    r = rows(ec=[250] * 12 + [244] * 12, ph=[5.6] * 12 + [5.5] * 12)
    [e] = detect(r)
    assert e["kind"] == "topup" and e["detail"] == "unknown"
    assert e["occurred_at"] == r[12]["measured_at"] and e["origin_at"] == r[12]["measured_at"]
    assert e["ec_before"] == 250 and e["ec_after"] == 244
    assert e["ph_before"] == 5.6 and e["ph_after"] == 5.5


def test_noise_below_threshold_gives_nothing():
    assert detect(rows(ec=[243, 244.5] * 20)) == []


def test_threshold_is_configurable():
    r = rows(ec=[250] * 12 + [247] * 12)
    assert len(detect(r)) == 1
    assert detect(r, topup_min_drop=4.0) == []


def test_two_drops_within_two_hours_keep_largest():
    r = rows(ec=[250] * 12 + [246] * 6 + [238] * 12)  # a 4 µS drop, then an 8 µS drop an hour later
    [e] = detect(r)
    assert e["occurred_at"] == r[18]["measured_at"]


def test_drops_more_than_two_hours_apart_are_both_kept():
    r = rows(ec=[250] * 12 + [244] * 18 + [238] * 12)
    assert [e["occurred_at"] for e in detect(r)] == [r[12]["measured_at"], r[30]["measured_at"]]


def test_rise_is_not_a_topup():
    assert detect(rows(ec=[240] * 12 + [250] * 12)) == []


def test_null_ec_in_window_is_skipped():
    ec = [250] * 12 + [244] * 12
    ec[12] = None
    ec[13] = None
    assert detect(rows(ec=ec)) == []  # every window that spans the step has a missing value


def test_gap_over_25_minutes_is_skipped():
    r = rows(ec=[250] * 12 + [244] * 12)
    for row in r[12:]:  # a 40-minute gap right at the step
        row["measured_at"] = utc(START + timedelta(minutes=10 * r.index(row) + 30))
    assert detect(r) == []


def test_ph_median_ignores_missing_values():
    r = rows(ec=[250] * 12 + [244] * 12, ph=[None] * 24)
    [e] = detect(r)
    assert e["ph_before"] is None and e["ph_after"] is None


def test_fewer_than_twelve_rows_gives_nothing():
    assert detect(rows(ec=[250] * 6 + [240] * 5)) == []


def test_backfill_twice_stores_once(tmp_path):
    import backfill_events
    import db
    path = tmp_path / "readings.db"
    db.init_db(path)
    with db.connect(path) as conn:
        for row in rows(ec=[250] * 12 + [244] * 12, ph=[5.6] * 24):
            conn.execute("INSERT INTO readings (device, measured_at, ec, ph) VALUES ('envmonitor-1', ?, ?, ?)",
                         (row["measured_at"], row["ec"], row["ph"]))
    first = backfill_events.backfill(path, "envmonitor-1", 3.0, "2026-11-16T00:00:00Z")
    second = backfill_events.backfill(path, "envmonitor-1", 3.0, "2026-11-16T00:01:00Z")
    assert [e["uid"] for e in first] == ["pi-backfill:2026-11-04T02:00:00Z"]
    assert second == []
    with db.connect(path) as conn:
        [e] = db.list_events(conn, None, "2026-11-01T00:00:00Z", 10, True)
    assert e["source"] == "detected" and e["status"] == "suggested" and e["device"] == "envmonitor-1"


def test_backfill_rerun_after_new_readings_stores_once(tmp_path):
    import backfill_events
    import db
    path = tmp_path / "readings.db"
    db.init_db(path)
    all_rows = rows(ec=[250] * 12 + [244] * 12, ph=[5.6] * 24)

    def add(subset):
        with db.connect(path) as conn:
            for row in subset:
                conn.execute("INSERT INTO readings (device, measured_at, ec, ph) VALUES ('envmonitor-1', ?, ?, ?)",
                             (row["measured_at"], row["ec"], row["ph"]))
    add(all_rows[:16])  # only 4 readings after the step so far
    backfill_events.backfill(path, "envmonitor-1", 3.0, "2026-11-16T00:00:00Z")
    add(all_rows[16:])
    backfill_events.backfill(path, "envmonitor-1", 3.0, "2026-11-16T01:00:00Z")
    with db.connect(path) as conn:
        assert len(db.list_events(conn, None, "2026-11-01T00:00:00Z", 10, True)) == 1
