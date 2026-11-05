"""Window statistics and flags for EnvMonitor readings. Pure functions: no database or network."""
import json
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


def validate_thresholds(data):
    """Raises ValueError naming the metric when a range is reversed or target isn't inside valid."""
    for metric in METRICS:
        valid, target = data[metric]["valid"], data[metric]["target"]
        for name, (low, high) in (("valid", valid), ("target", target)):
            if low > high:
                raise ValueError(f"{metric}: {name} low {low} is above high {high}")
        if target[0] < valid[0] or target[1] > valid[1]:
            raise ValueError(f"{metric}: target {target[0]}-{target[1]} must sit inside valid {valid[0]}-{valid[1]}")


def load_thresholds(path):
    data = json.loads(Path(path).read_text())
    validate_thresholds(data)
    return data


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
    if s["std"] > limits["noisy_std"]:
        flags.append({"id": f"{prefix}_noisy", "evidence":
                      f"{name} noisy: standard deviation {n(s['std'])}{unit} over {s['count']} readings."})
    if s["count"] >= stuck_min_count and s["max"] == s["min"]:
        flags.append({"id": f"{prefix}_stuck", "evidence":
                      f"{name} stuck: {s['count']} readings all {n(s['latest'])}{unit}."})
    return flags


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
