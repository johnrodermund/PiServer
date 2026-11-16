"""SQLite access for the readings API and the reviewer."""
import json
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).parent / "schema.sql"


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path):
    """Creates any missing tables and indexes. Safe to run on every start."""
    with connect(path) as conn:
        _migrate_event_kinds(conn)
        conn.executescript(SCHEMA.read_text())


def _migrate_event_kinds(conn):
    """Rebuilds an events table whose kind CHECK predates ph_swing and nutrients (SQLite can't alter a CHECK)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'events'").fetchone()
    if row is None or "'ph_swing'" in row[0]:
        return
    columns = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(events)"))
    conn.executescript(
        "BEGIN; ALTER TABLE events RENAME TO events_old; DROP INDEX IF EXISTS events_by_time; "
        + SCHEMA.read_text()
        + f"; INSERT INTO events ({columns}) SELECT {columns} FROM events_old; DROP TABLE events_old; COMMIT;")


def readings_between(conn, device, start, end):
    """Readings with start <= measured_at < end (UTC text), oldest first; all devices when device is None."""
    query = "SELECT * FROM readings WHERE measured_at >= ? AND measured_at < ?"
    values = [start, end]
    if device is not None:
        query += " AND device = ?"
        values.append(device)
    return [dict(row) for row in conn.execute(query + " ORDER BY measured_at", values).fetchall()]


REPORT_COLUMNS = ("device", "created_at", "window_start", "window_end", "severity", "flags", "headline",
                  "summary", "source", "model", "duration_s", "flag_hash")


def insert_report(conn, report):
    """Stores one report; flags is a list and is saved as JSON text. Returns the new id."""
    values = [json.dumps(report["flags"]) if column == "flags" else report[column] for column in REPORT_COLUMNS]
    cursor = conn.execute(
        f"INSERT INTO reports ({', '.join(REPORT_COLUMNS)}) VALUES ({', '.join('?' * len(REPORT_COLUMNS))})", values)
    return cursor.lastrowid


def list_reports(conn, device, since, until, limit):
    """Reports newest first, with since inclusive and until exclusive (UTC text); flags parsed back to a list."""
    conditions, values = [], []
    for clause, value in (("device = ?", device), ("created_at >= ?", since), ("created_at < ?", until)):
        if value is not None:
            conditions.append(clause)
            values.append(value)
    where = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = conn.execute(f"SELECT * FROM reports{where} ORDER BY created_at DESC, id DESC LIMIT ?",
                        (*values, limit)).fetchall()
    return [{**dict(row), "flags": json.loads(row["flags"])} for row in rows]


EVENT_COLUMNS = ("uid", "device", "occurred_at", "origin_at", "kind", "detail", "source", "status",
                 "ec_before", "ec_after", "ph_before", "ph_after", "note", "updated_at")
BACKFILL_PREFIX = "pi-backfill:"


def upsert_event(conn, event):
    """Stores a synced event; the newest updated_at wins. deleted=True keeps a hidden tombstone, so a late
    older version can't bring the event back.
    Returns "created", "stored", "stale" (a newer version is already stored), "deleted" or "absent"."""
    existing = conn.execute("SELECT updated_at FROM events WHERE uid = ?", (event["uid"],)).fetchone()
    if existing is not None and existing["updated_at"] > event["updated_at"]:
        return "stale"
    if event.get("deleted"):
        if existing is None:
            return "absent"
        conn.execute("UPDATE events SET deleted = 1, updated_at = ? WHERE uid = ?",
                     (event["updated_at"], event["uid"]))
        return "deleted"
    values = [event.get(column) for column in EVENT_COLUMNS]
    if existing is None:
        conn.execute(f"INSERT INTO events ({', '.join(EVENT_COLUMNS)}) "
                     f"VALUES ({', '.join('?' * len(EVENT_COLUMNS))})", values)
        return "created"
    assignments = ", ".join(f"{column} = ?" for column in EVENT_COLUMNS[1:])
    conn.execute(f"UPDATE events SET {assignments}, deleted = 0 WHERE uid = ?", (*values[1:], event["uid"]))
    return "stored"


def list_events(conn, device, since, limit, include_rejected):
    """Events newest first with occurred_at >= since (UTC text); all devices when device is None.
    A backfilled event is left out when a device event of the same kind sits within 2 hours of it."""
    conditions, values = ["e.occurred_at >= ?", "e.deleted = 0"], [since]
    if device is not None:
        conditions.append("e.device = ?")
        values.append(device)
    if not include_rejected:
        conditions.append("e.status != 'rejected'")
    shadowed = (
        "e.uid LIKE 'pi-backfill:%' AND EXISTS (SELECT 1 FROM events d WHERE d.kind = e.kind"
        " AND d.device = e.device AND d.deleted = 0 AND d.uid NOT LIKE 'pi-backfill:%'"
        " AND abs(julianday(d.occurred_at) - julianday(e.occurred_at)) <= 2.0 / 24)"
    )
    conditions.append(f"NOT ({shadowed})")
    columns = ", ".join(f"e.{column}" for column in EVENT_COLUMNS)
    rows = conn.execute(f"SELECT {columns} FROM events e WHERE {' AND '.join(conditions)}"
                        " ORDER BY e.occurred_at DESC, e.id DESC LIMIT ?", (*values, limit)).fetchall()
    return [dict(row) for row in rows]
