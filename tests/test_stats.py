import pytest

from helpers import rows
from stats import metric_stats, window_stats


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
