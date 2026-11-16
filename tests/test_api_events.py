from datetime import datetime, timezone

import pytest

import app

NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(app, "now", lambda: NOW)


def body(**overrides):
    event = {
        "device": "envmonitor-1", "occurred_at": "2026-11-15T14:00:00Z", "origin_at": "2026-11-15T14:00:00Z",
        "kind": "topup", "detail": "unknown", "source": "detected", "status": "suggested",
        "ec_before": 250.0, "ec_after": 244.0, "ph_before": 5.6, "ph_after": 5.5,
        "note": None, "updated_at": "2026-11-15T15:00:00Z",
    }
    event.update(overrides)
    return event


def put(client, auth, uid="envmonitor-1:1", **overrides):
    return client.put(f"/events/{uid}", json=body(**overrides), headers=auth)


def listed(client, auth, query="days=30"):
    r = client.get(f"/events?{query}", headers=auth)
    assert r.status_code == 200
    return r.json()["events"]


def test_put_creates_201_then_updates_200(client, auth):
    r = put(client, auth)
    assert r.status_code == 201 and r.json() == {"result": "created"}
    r = put(client, auth, status="confirmed", detail="di", updated_at="2026-11-15T16:00:00Z")
    assert r.status_code == 200 and r.json() == {"result": "stored"}
    [e] = listed(client, auth)
    assert e["uid"] == "envmonitor-1:1" and e["status"] == "confirmed" and e["detail"] == "di"


def test_put_stale_returns_200_and_keeps_newer(client, auth):
    put(client, auth, status="confirmed", updated_at="2026-11-15T16:00:00Z")
    r = put(client, auth, status="rejected", updated_at="2026-11-15T15:00:00Z")
    assert r.status_code == 200 and r.json() == {"result": "stale"}
    assert listed(client, auth)[0]["status"] == "confirmed"


def test_put_offset_times_stored_utc(client, auth):
    put(client, auth, occurred_at="2026-11-15T09:30:00-05:00", origin_at="2026-11-15T09:30:00-05:00",
        updated_at="2026-11-15T10:00:00-05:00")
    [e] = listed(client, auth)
    assert e["occurred_at"] == "2026-11-15T14:30:00Z"
    assert e["origin_at"] == "2026-11-15T14:30:00Z" and e["updated_at"] == "2026-11-15T15:00:00Z"


def test_put_deleted_removes_row_and_absent_is_200(client, auth):
    put(client, auth, source="manual", status="confirmed", kind="feeding", detail=None)
    r = put(client, auth, source="manual", status="confirmed", kind="feeding", detail=None, deleted=True,
            updated_at="2026-11-15T16:00:00Z")
    assert r.status_code == 200 and r.json() == {"result": "deleted"}
    assert listed(client, auth) == []
    r = put(client, auth, uid="envmonitor-1:99", deleted=True)
    assert r.status_code == 200 and r.json() == {"result": "absent"}


@pytest.mark.parametrize("uid, overrides", [
    ("bad uid!", {}),
    ("x" * 81, {}),
    ("envmonitor-1:1", {"kind": "snack"}),
    ("envmonitor-1:1", {"status": "maybe"}),
    ("envmonitor-1:1", {"kind": "feeding", "detail": "di"}),
    ("envmonitor-1:1", {"note": "n" * 201}),
    ("envmonitor-1:1", {"occurred_at": "2026-11-15T14:00:00"}),
])
def test_put_invalid_is_422(client, auth, uid, overrides):
    assert put(client, auth, uid=uid, **overrides).status_code == 422


def test_get_newest_first_hides_rejected(client, auth):
    put(client, auth, uid="d:1", occurred_at="2026-11-15T10:00:00Z")
    put(client, auth, uid="d:2", occurred_at="2026-11-15T12:00:00Z")
    put(client, auth, uid="d:3", occurred_at="2026-11-15T13:00:00Z", status="rejected")
    assert [e["uid"] for e in listed(client, auth)] == ["d:2", "d:1"]
    assert [e["uid"] for e in listed(client, auth, "days=30&include_rejected=true")] == ["d:3", "d:2", "d:1"]


def test_get_filters_by_device_and_days(client, auth):
    put(client, auth, uid="a:1", device="a", occurred_at="2026-11-15T10:00:00Z")
    put(client, auth, uid="a:2", device="a", occurred_at="2026-10-01T10:00:00Z")
    put(client, auth, uid="b:1", device="b", occurred_at="2026-11-15T10:00:00Z")
    assert [e["uid"] for e in listed(client, auth, "device=a&days=7")] == ["a:1"]


@pytest.mark.parametrize("query", ["days=0", "days=366", "limit=0", "limit=1001"])
def test_get_bounds_are_422(client, auth, query):
    assert client.get(f"/events?{query}", headers=auth).status_code == 422


def test_events_need_token(client):
    assert client.get("/events").status_code == 401
    assert client.put("/events/envmonitor-1:1", json=body()).status_code == 401


def test_new_kinds_are_stored(client, auth):
    r = put(client, auth, uid="envmonitor-1:20", kind="ph_swing", detail=None, status="confirmed",
            ec_before=None, ec_after=None)
    assert r.status_code == 201
    r = put(client, auth, uid="envmonitor-1:21", kind="nutrients", detail=None, status="suggested")
    assert r.status_code == 201
    kinds = {e["kind"] for e in listed(client, auth)}
    assert {"ph_swing", "nutrients"} <= kinds
