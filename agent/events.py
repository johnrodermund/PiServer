"""Top-up detection from EC readings: the same rule the EnvMonitor device runs, used here to backfill history.

At reading i, compare the median EC of the 6 readings before it with the 6 from it onward. A drop of at
least topup_min_drop µS is a top-up at reading i. Windows with a missing EC or a gap over 25 minutes are
skipped, and only the largest drop within any 2 hours is kept (exact ties go to the larger mean drop).
"""
import statistics
from datetime import datetime, timezone

SIDE = 6
MAX_GAP_S = 25 * 60
MIN_SPACING_S = 2 * 3600


def parse_utc(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def median_or_none(values):
    present = [v for v in values if v is not None]
    return statistics.median(present) if present else None


def detect(rows, topup_min_drop=3.0):
    """Top-ups in rows (oldest first, keys measured_at, ec, ph) as event dicts, oldest first."""
    times = [parse_utc(row["measured_at"]).timestamp() for row in rows]
    candidates = []
    for i in range(SIDE, len(rows) - SIDE + 1):
        window = range(i - SIDE, i + SIDE)
        if any(rows[j]["ec"] is None for j in window):
            continue
        if any(times[j + 1] - times[j] > MAX_GAP_S for j in range(i - SIDE, i + SIDE - 1)):
            continue
        before = [rows[j]["ec"] for j in range(i - SIDE, i)]
        after = [rows[j]["ec"] for j in range(i, i + SIDE)]
        drop = statistics.median(before) - statistics.median(after)
        if drop >= topup_min_drop:
            # On a clean step several windows share the median drop; the mean drop peaks at the step itself
            candidates.append(((drop, statistics.mean(before) - statistics.mean(after)), i))
    kept = []
    for drop, i in sorted(candidates, key=lambda c: (-c[0][0], -c[0][1], c[1])):
        if all(abs(times[i] - times[k]) > MIN_SPACING_S for _, k in kept):
            kept.append((drop, i))
    events = []
    for _, i in sorted(kept, key=lambda c: c[1]):
        at = rows[i]["measured_at"]
        events.append({
            "kind": "topup", "detail": "unknown", "occurred_at": at, "origin_at": at,
            "ec_before": statistics.median(rows[j]["ec"] for j in range(i - SIDE, i)),
            "ec_after": statistics.median(rows[j]["ec"] for j in range(i, i + SIDE)),
            "ph_before": median_or_none(rows[j].get("ph") for j in range(i - SIDE, i)),
            "ph_after": median_or_none(rows[j].get("ph") for j in range(i, i + SIDE)),
        })
    return events
