"""SQLite access for the readings API and the reviewer."""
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
