import pytest

import db


@pytest.fixture
def conn(tmp_path):
    path = tmp_path / "readings.db"
    db.init_db(path)
    with db.connect(path) as connection:
        yield connection


def ev(**overrides):
    event = {
        "uid": "envmonitor-1:1", "device": "envmonitor-1",
        "occurred_at": "2026-11-15T14:00:00Z", "origin_at": "2026-11-15T14:00:00Z",
        "kind": "topup", "detail": "unknown", "source": "detected", "status": "suggested",
        "ec_before": 250.0, "ec_after": 244.0, "ph_before": 5.6, "ph_after": 5.5,
        "note": None, "updated_at": "2026-11-15T15:00:00Z", "deleted": False,
    }
    event.update(overrides)
    return event


def stored(conn, uid="envmonitor-1:1"):
    row = conn.execute("SELECT * FROM events WHERE uid = ?", (uid,)).fetchone()
    return dict(row) if row else None


def test_init_db_twice_keeps_readings(tmp_path):
    path = tmp_path / "readings.db"
    db.init_db(path)
    with db.connect(path) as conn:
        conn.execute("INSERT INTO readings (device, measured_at, ec) VALUES ('d', '2026-11-15T00:00:00Z', 1)")
    db.init_db(path)
    with db.connect(path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_upsert_inserts_then_updates_newer(conn):
    assert db.upsert_event(conn, ev()) == "created"
    assert db.upsert_event(conn, ev(updated_at="2026-11-15T16:00:00Z", status="confirmed", detail="di")) == "stored"
    row = stored(conn)
    assert row["status"] == "confirmed" and row["detail"] == "di"
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1


def test_upsert_ignores_older(conn):
    db.upsert_event(conn, ev(updated_at="2026-11-15T16:00:00Z", status="confirmed"))
    assert db.upsert_event(conn, ev(updated_at="2026-11-15T15:00:00Z", status="rejected")) == "stale"
    assert stored(conn)["status"] == "confirmed"


def test_delete_and_delete_absent(conn):
    db.upsert_event(conn, ev(source="manual", status="confirmed"))
    assert db.upsert_event(conn, ev(deleted=True, updated_at="2026-11-15T16:00:00Z")) == "deleted"
    assert stored(conn)["deleted"] == 1
    assert db.list_events(conn, None, "2026-11-01T00:00:00Z", 10, True) == []
    assert db.upsert_event(conn, ev(deleted=True, updated_at="2026-11-15T17:00:00Z")) == "deleted"
    assert db.upsert_event(conn, ev(uid="never:1", deleted=True)) == "absent"
    assert stored(conn, "never:1") is None


def test_list_hides_rejected_unless_asked(conn):
    db.upsert_event(conn, ev(uid="d:1", occurred_at="2026-11-15T10:00:00Z", origin_at="2026-11-15T10:00:00Z"))
    db.upsert_event(conn, ev(uid="d:2", occurred_at="2026-11-15T12:00:00Z", origin_at="2026-11-15T12:00:00Z",
                             status="rejected"))
    uids = [e["uid"] for e in db.list_events(conn, None, "2026-11-01T00:00:00Z", 100, False)]
    assert uids == ["d:1"]
    uids = [e["uid"] for e in db.list_events(conn, None, "2026-11-01T00:00:00Z", 100, True)]
    assert uids == ["d:2", "d:1"]


def test_list_newest_first_limited_and_by_device(conn):
    for i, hour in enumerate((8, 12, 16)):
        db.upsert_event(conn, ev(uid=f"d:{i}", occurred_at=f"2026-11-15T{hour:02d}:00:00Z",
                                 origin_at=f"2026-11-15T{hour:02d}:00:00Z"))
    db.upsert_event(conn, ev(uid="other:1", device="other"))
    events = db.list_events(conn, "envmonitor-1", "2026-11-01T00:00:00Z", 2, False)
    assert [e["uid"] for e in events] == ["d:2", "d:1"]
    assert "deleted" not in events[0]


def test_list_drops_backfill_shadowed_by_device_event(conn):
    db.upsert_event(conn, ev(uid="pi-backfill:2026-11-15T14:00:00Z"))
    db.upsert_event(conn, ev(uid="envmonitor-1:7", occurred_at="2026-11-15T15:10:00Z",
                             origin_at="2026-11-15T15:10:00Z"))
    db.upsert_event(conn, ev(uid="pi-backfill:2026-11-14T02:00:00Z", occurred_at="2026-11-14T02:00:00Z",
                             origin_at="2026-11-14T02:00:00Z"))
    uids = [e["uid"] for e in db.list_events(conn, None, "2026-11-01T00:00:00Z", 100, False)]
    assert uids == ["envmonitor-1:7", "pi-backfill:2026-11-14T02:00:00Z"]


def test_late_older_version_does_not_revive_deleted_event(conn):
    db.upsert_event(conn, ev(source="manual", status="confirmed", updated_at="2026-11-15T15:00:00Z"))
    assert db.upsert_event(conn, ev(deleted=True, updated_at="2026-11-15T16:00:00Z")) == "deleted"
    assert db.upsert_event(conn, ev(source="manual", status="confirmed", updated_at="2026-11-15T15:30:00Z")) == "stale"
    assert db.list_events(conn, None, "2026-11-01T00:00:00Z", 10, True) == []


def test_backfill_not_shadowed_by_other_device(conn):
    db.upsert_event(conn, ev(uid="pi-backfill:2026-11-15T14:00:00Z"))
    db.upsert_event(conn, ev(uid="tank2:1", device="tank2", occurred_at="2026-11-15T14:30:00Z",
                             origin_at="2026-11-15T14:30:00Z"))
    uids = [e["uid"] for e in db.list_events(conn, "envmonitor-1", "2026-11-01T00:00:00Z", 10, False)]
    assert uids == ["pi-backfill:2026-11-15T14:00:00Z"]


def test_init_db_migrates_old_kind_check(tmp_path):
    path = tmp_path / "readings.db"
    old = db.SCHEMA.read_text().replace(", 'ph_swing', 'nutrients'", "")
    with db.connect(path) as conn:
        conn.executescript(old)
        db.upsert_event(conn, ev())
    db.init_db(path)
    db.init_db(path)
    with db.connect(path) as conn:
        assert stored(conn)["kind"] == "topup"
        assert db.upsert_event(conn, ev(uid="envmonitor-1:2", kind="ph_swing", detail=None)) == "created"
        assert db.upsert_event(conn, ev(uid="envmonitor-1:3", kind="nutrients", detail=None)) == "created"
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'events'").fetchone()[0]
        assert "ph_swing" in sql
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'events_by_time'").fetchone()[0] == 1
