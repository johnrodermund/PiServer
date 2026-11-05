import json
from datetime import datetime, timedelta, timezone

import pytest

import llm
from helpers import REPO_EXAMPLE as EXAMPLE, rows, utc
from stats import facts_for, find_flags, load_thresholds, median_interval_s, parse_utc, window_stats

NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)
T = load_thresholds(EXAMPLE)


def ending(r, last_reading_minutes_ago=10):
    """The same rows, shifted so the last one is the given minutes before NOW."""
    if not r:
        return r
    shift = NOW - timedelta(minutes=last_reading_minutes_ago) - parse_utc(r[-1]["measured_at"])
    return [{**row, "measured_at": utc(parse_utc(row["measured_at"]) + shift)} for row in r]


def flags_of(r, last_reading_minutes_ago=10):
    r = ending(r, last_reading_minutes_ago)
    return find_flags(r, window_stats(r), T, NOW)


def ids(r, last_reading_minutes_ago=10):
    return [f["id"] for f in flags_of(r, last_reading_minutes_ago)]


def evidence(r, flag_id):
    return next(f["evidence"] for f in flags_of(r) if f["id"] == flag_id)


def test_example_thresholds_hold_the_users_ranges():
    assert T["ph"]["target"] == [5.5, 6.5] and T["ec"]["target"] == [200, 1000] and T["temp"]["target"] == [60, 80]
    assert T["ph"]["valid"] == [2, 10] and T["ec"]["valid"] == [0, 5000] and T["temp"]["valid"] == [30, 99]


def test_target_outside_valid_is_rejected(tmp_path):
    bad = json.loads(EXAMPLE.read_text())
    bad["temp"]["target"] = [10, 99]
    (tmp_path / "t.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="temp"):
        load_thresholds(tmp_path / "t.json")


def test_low_above_high_is_rejected(tmp_path):
    bad = json.loads(EXAMPLE.read_text())
    bad["ec"]["target"] = [900, 300]
    (tmp_path / "t.json").write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="ec"):
        load_thresholds(tmp_path / "t.json")


def test_median_interval():
    assert median_interval_s(rows(ph=[6.0, 6.0, 6.0])) == 600
    assert median_interval_s(rows(ph=[6.0])) is None


def test_ph_sensor_fault_from_the_real_failure():
    flags = ids(rows(ph=[15.5, 15.6, 15.7]))
    assert "ph_out_of_range" in flags and "ph_off_target" not in flags


def test_evidence_numbers_are_formatted_per_metric():
    ev = evidence(rows(ph=[15.5, 15.6, 15.7]), "ph_out_of_range")
    assert ev == "pH sensor fault: read 15.50-15.70, 3 of 3 readings outside the valid range 2.00-10.00."


def test_off_target_drift_noisy_stuck():
    assert "ph_off_target" in ids(rows(ph=[7.0] * 3))
    assert "ec_drift" in ids(rows(ec=[200, 300, 400]))  # +600 uS/cm per hour
    assert "temp_noisy" in ids(rows(water_temp_f=[60, 75, 90, 60, 75, 90]))
    assert "ph_stuck" in ids(rows(ph=[6.2] * 6))


def test_healthy_readings_raise_no_flags():
    assert ids(rows(ph=[6.0, 6.1, 6.0], ec=[500, 505, 500], water_temp_f=[70.0, 70.2, 70.0])) == []


def test_device_silent_after_three_intervals():
    assert "device_silent" in ids(rows(ph=[6.2] * 3), last_reading_minutes_ago=31)
    assert "device_silent" not in ids(rows(ph=[6.2] * 3), last_reading_minutes_ago=29)


def test_no_rows_is_silent_using_default_interval():
    assert ids([]) == ["device_silent"]


def test_flags_sorted_act_first():
    flags = ids(rows(ph=[15.6] * 3, ec=[200, 300, 400]))
    assert flags[0] == "ph_out_of_range"


def test_facts_add_normal_lines_for_unflagged_metrics():
    r = ending(rows(ph=[15.6] * 3, ec=[250, 251, 252], water_temp_f=[75.0, 74.0, 75.0]))
    facts = facts_for(window_stats(r), find_flags(r, window_stats(r), T, NOW))
    assert "EC normal: 250-252 uS/cm." in facts and "Water temperature normal: 74.0-75.0 F." in facts
    assert facts[0].startswith("pH sensor fault")


def test_every_flag_id_is_in_flag_table():
    for m in ("ph", "ec", "temp"):
        for kind in ("out_of_range", "off_target", "drift", "noisy", "stuck"):
            assert f"{m}_{kind}" in llm.FLAG_TABLE
    assert "device_silent" in llm.FLAG_TABLE


def test_reservoir_step_change_is_not_noise():
    flags = ids(rows(ec=[400] * 72 + [900] * 72))
    assert "ec_noisy" not in flags


def test_daily_temperature_swing_is_not_noise():
    import math
    swing = [round(70 + 3 * math.sin(2 * math.pi * i / 144), 1) for i in range(1008)]  # 7 days, +-3 F a day
    assert "temp_noisy" not in ids(rows(water_temp_f=swing))


def test_example_file_matches_built_in_defaults():
    from stats import DEFAULT_THRESHOLDS
    assert T == DEFAULT_THRESHOLDS


@pytest.mark.parametrize("content", ["{bad", '{"ph": {}}', ""])
def test_broken_thresholds_fall_back_to_defaults_with_a_flag(tmp_path, content):
    from stats import DEFAULT_THRESHOLDS, evaluate
    (tmp_path / "t.json").write_text(content)
    r = ending(rows(ph=[6.2, 6.2, 6.2]))
    thresholds, window, flags = evaluate(r, tmp_path / "t.json", NOW)
    assert thresholds == DEFAULT_THRESHOLDS and [f["id"] for f in flags] == ["thresholds_invalid"]
    assert "thresholds_invalid" in llm.FLAG_TABLE


def test_missing_thresholds_file_falls_back(tmp_path):
    from stats import evaluate
    _, _, flags = evaluate([], tmp_path / "absent.json", NOW)
    assert {f["id"] for f in flags} == {"thresholds_invalid", "device_silent"}
