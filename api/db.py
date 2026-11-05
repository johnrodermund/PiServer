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
        conn.executescript(SCHEMA.read_text())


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
