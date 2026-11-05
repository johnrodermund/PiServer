"""Builds reading rows for the statistics and flag tests."""
from datetime import datetime, timedelta, timezone

START = datetime(2026, 11, 4, tzinfo=timezone.utc)


def utc(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def rows(ph=None, ec=None, water_temp_f=None, start=START, step_min=10):
    """One row per position, 10 minutes apart; a metric left out is None in every row."""
    columns = {"ph": ph, "ec": ec, "water_temp_f": water_temp_f}
    count = max(len(v) for v in columns.values() if v is not None) if any(v is not None for v in columns.values()) else 0
    out = []
    for i in range(count):
        row = {"measured_at": utc(start + timedelta(minutes=step_min * i))}
        for name, values in columns.items():
            row[name] = values[i] if values is not None else None
        out.append(row)
    return out

REPO_EXAMPLE = __import__("pathlib").Path(__file__).resolve().parent.parent / "thresholds.example.json"
