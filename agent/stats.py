"""Window statistics and flags for EnvMonitor readings. Pure functions: no database or network."""
import statistics
from datetime import datetime, timedelta, timezone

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
