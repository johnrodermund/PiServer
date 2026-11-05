"""Window statistics and flags for EnvMonitor readings. Pure functions: no database or network."""
import json
import math
import os
import statistics
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Flag prefix -> readings column
METRICS = {"ph": "ph", "ec": "ec", "temp": "water_temp_f"}

WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def parse_utc(text):
    """UTC text as stored (YYYY-MM-DDTHH:MM:SSZ) to an aware datetime."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def metric_stats(rows, column):
    """Statistics for one column over rows (oldest first); None when the column has no values."""
    points = [(parse_utc(row["measured_at"]), row[column]) for row in rows if row.get(column) is not None]
    if not points:
        return None
    values = [value for _, value in points]
    return {
        "latest": values[-1],
        "mean": statistics.fmean(values),
        "std": statistics.pstdev(values),
        "min": min(values),
        "max": max(values),
        "slope_per_hour": slope_per_hour(points),
        "count": len(values),
    }


def slope_per_hour(points):
    """Least-squares slope of value against hours since the first point; None below 2 distinct times."""
    if len(points) < 2:
        return None
    first = points[0][0]
    hours = [(moment - first).total_seconds() / 3600 for moment, _ in points]
    values = [value for _, value in points]
    mean_h, mean_v = statistics.fmean(hours), statistics.fmean(values)
    spread = sum((h - mean_h) ** 2 for h in hours)
    if spread == 0:
        return None
    return sum((h - mean_h) * (v - mean_v) for h, v in zip(hours, values)) / spread


def window_stats(rows):
    """Statistics for every metric, keyed by readings column."""
    return {column: metric_stats(rows, column) for column in METRICS.values()}


# Flag prefix -> (name in text, decimals, unit with its leading space)
LABELS = {"ph": ("pH", 2, ""), "ec": ("EC", 0, " uS/cm"), "temp": ("Water temperature", 1, " F")}

SEVERITY_RANK = {"OK": 0, "WATCH": 1, "ACT": 2}

# Used when thresholds.json is missing or broken; matches thresholds.example.json (a test checks this)
DEFAULT_THRESHOLDS = {
    "ph": {"valid": [2, 10], "target": [5.5, 6.5], "drift_per_hour": 0.05, "noisy_std": 0.3},
    "ec": {"valid": [0, 5000], "target": [200, 1000], "drift_per_hour": 10, "noisy_std": 50},
    "temp": {"valid": [30, 99], "target": [60, 80], "drift_per_hour": 1.0, "noisy_std": 2.0},
    "stuck_min_count": 6,
    "silent_intervals": 3,
    "default_interval_s": 600,
}


def validate_thresholds(data):
    """Raises ValueError when a key is missing, a number isn't finite, a range is reversed, or target
    isn't inside valid. The message names the metric."""
    for key in ("stuck_min_count", "silent_intervals", "default_interval_s"):
        if not is_number(data.get(key) if isinstance(data, dict) else None):
            raise ValueError(f"{key} is missing or not a number")
    for metric in METRICS:
        limits = data.get(metric)
        if not isinstance(limits, dict):
            raise ValueError(f"{metric}: ranges are missing")
        for key in ("valid", "target"):
            pair = limits.get(key)
            if not (isinstance(pair, list) and len(pair) == 2 and all(is_number(v) for v in pair)):
                raise ValueError(f"{metric}: {key} must be two numbers")
        for key in ("drift_per_hour", "noisy_std"):
            if not is_number(limits.get(key)):
                raise ValueError(f"{metric}: {key} is missing or not a number")
        valid, target = limits["valid"], limits["target"]
        for name, (low, high) in (("valid", valid), ("target", target)):
            if low > high:
                raise ValueError(f"{metric}: {name} low {low} is above high {high}")
        if target[0] < valid[0] or target[1] > valid[1]:
            raise ValueError(f"{metric}: target {target[0]}-{target[1]} must sit inside valid {valid[0]}-{valid[1]}")


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def load_thresholds(path):
    """Reads and checks the ranges file; any problem is a ValueError with a short reason."""
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        raise ValueError("the file is missing") from None
    except json.JSONDecodeError:
        raise ValueError("the file is not valid JSON") from None
    validate_thresholds(data)
    return data


def effective_thresholds(path):
    """The ranges to use and the problem with the file, if any. Falls back to DEFAULT_THRESHOLDS."""
    try:
        return load_thresholds(path), None
    except ValueError as error:
        return json.loads(json.dumps(DEFAULT_THRESHOLDS)), str(error)


def evaluate(rows, thresholds_path, now):
    """Thresholds in use, window statistics and flags, as the API and the reviewer both need them."""
    thresholds, problem = effective_thresholds(thresholds_path)
    window = window_stats(rows)
    flags = find_flags(rows, window, thresholds, now)
    if problem:
        flags.insert(0, {"id": "thresholds_invalid", "evidence":
                         f"Range settings can't be used ({problem}); using the built-in ranges."})
    return thresholds, window, flags


def save_thresholds(path, data):
    """Validates, then replaces the file atomically so a reader never sees half a file."""
    validate_thresholds(data)
    path = Path(path)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(handle, "w") as out:
            json.dump(data, out, indent=2)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def median_interval_s(rows):
    """Median gap between consecutive readings, or None with fewer than 2 rows."""
    times = [parse_utc(row["measured_at"]) for row in rows]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    return statistics.median(gaps) if gaps else None


def find_flags(rows, stats, thresholds, now):
    """Triggered flags as {"id", "evidence"}, highest severity first, then by id."""
    import llm  # severity lives in llm.FLAG_TABLE, which code owns

    flags = []
    for prefix, column in METRICS.items():
        s = stats.get(column)
        if s is None:
            continue
        flags += metric_flags(prefix, column, rows, s, thresholds[prefix], thresholds["stuck_min_count"])
    silent = silent_flag(rows, thresholds, now)
    if silent:
        flags.append(silent)
    rank = {flag_id: SEVERITY_RANK[severity] for flag_id, (severity, _) in llm.FLAG_TABLE.items()}
    return sorted(flags, key=lambda f: (-rank.get(f["id"], 0), f["id"]))


def metric_flags(prefix, column, rows, s, limits, stuck_min_count):
    name, decimals, unit = LABELS[prefix]
    n = lambda value: f"{value:.{decimals}f}"  # noqa: E731
    flags = []
    low, high = limits["valid"]
    outside = sum(1 for row in rows if row.get(column) is not None and not low <= row[column] <= high)
    if outside:
        flags.append({"id": f"{prefix}_out_of_range", "evidence":
                      f"{name} sensor fault: read {n(s['min'])}-{n(s['max'])}{unit}, {outside} of {s['count']}"
                      f" readings outside the valid range {n(low)}-{n(high)}."})
    else:
        t_low, t_high = limits["target"]
        if not t_low <= s["latest"] <= t_high:
            flags.append({"id": f"{prefix}_off_target", "evidence":
                          f"{name} off target: latest {n(s['latest'])}{unit}, target {n(t_low)}-{n(t_high)}."})
    slope = s["slope_per_hour"]
    if s["count"] >= 3 and slope is not None and abs(slope) > limits["drift_per_hour"]:
        direction = "up" if slope > 0 else "down"
        flags.append({"id": f"{prefix}_drift", "evidence":
                      f"{name} drifting {direction}: {slope:+.{decimals}f}{unit} per hour over {s['count']} readings."})
    jitter = reading_to_reading_noise([row[column] for row in rows if row.get(column) is not None])
    if jitter > limits["noisy_std"]:
        flags.append({"id": f"{prefix}_noisy", "evidence":
                      f"{name} noisy: readings jump by {n(jitter)}{unit} from one to the next, over {s['count']} readings."})
    if s["count"] >= stuck_min_count and s["max"] == s["min"]:
        flags.append({"id": f"{prefix}_stuck", "evidence":
                      f"{name} stuck: {s['count']} readings all {n(s['latest'])}{unit}."})
    return flags


def reading_to_reading_noise(values):
    """Noise from consecutive differences (std of the differences / sqrt 2), so a trend or a single
    step, like a reservoir top-up, doesn't count as noise. 0 with fewer than 3 values."""
    diffs = [b - a for a, b in zip(values, values[1:])]
    return statistics.pstdev(diffs) / math.sqrt(2) if len(diffs) >= 2 else 0.0


def silent_flag(rows, thresholds, now):
    interval = median_interval_s(rows) or thresholds["default_interval_s"]
    interval_min = round(interval / 60)
    if not rows:
        return {"id": "device_silent", "evidence":
                f"No readings in this window; readings normally arrive every {interval_min} minutes."}
    quiet = (now - parse_utc(rows[-1]["measured_at"])).total_seconds()
    if quiet > thresholds["silent_intervals"] * interval:
        return {"id": "device_silent", "evidence":
                f"No reading for {int(quiet // 60)} minutes; readings normally arrive every {interval_min} minutes."}
    return None


def facts_for(stats, flags):
    """Evidence for every flag, then a normal line for each metric with data and no flag."""
    facts = [flag["evidence"] for flag in flags]
    flagged = {flag["id"].split("_", 1)[0] for flag in flags}  # ph_drift -> ph
    for prefix, column in METRICS.items():
        s = stats.get(column)
        if s is None or prefix in flagged:
            continue
        name, decimals, unit = LABELS[prefix]
        facts.append(f"{name} normal: {s['min']:.{decimals}f}-{s['max']:.{decimals}f}{unit}.")
    return facts
