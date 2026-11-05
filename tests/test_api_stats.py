from datetime import datetime, timedelta, timezone

import pytest

import app
from helpers import utc

NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(app, "now", lambda: NOW)


def post_ph(client, auth, values, last_minutes_ago=10):
    """Posts one reading per pH value, 10 minutes apart, the last one last_minutes_ago before NOW."""
    for i, ph in enumerate(values):
        at = NOW - timedelta(minutes=last_minutes_ago + 10 * (len(values) - 1 - i))
        r = client.post("/readings", json={"device": "envmonitor-1", "measured_at": utc(at), "ph": ph,
                                           "ec": 500, "water_temp_f": 70.0}, headers=auth)
        assert r.status_code == 201


def test_stats_for_24h_window(client, auth):
    post_ph(client, auth, [6.2, 6.3, 6.2])  # steady: no drift
    body = client.get("/stats?window=24h", headers=auth).json()
    assert body["stats"]["ph"]["count"] == 3 and body["severity"] == "ok" and body["flags"] == []
    assert body["window"] == "24h" and body["end"] == "2026-11-05T00:00:00Z" and body["start"] == "2026-11-04T00:00:00Z"


def test_readings_outside_the_window_are_left_out(client, auth):
    post_ph(client, auth, [6.0], last_minutes_ago=25 * 60)
    post_ph(client, auth, [6.2, 6.2])
    assert client.get("/stats", headers=auth).json()["stats"]["ph"]["count"] == 2


def test_stats_flags_and_severity_lowercase(client, auth):
    post_ph(client, auth, [15.6] * 3)
    body = client.get("/stats", headers=auth).json()
    assert body["severity"] == "act" and body["flags"][0]["id"] == "ph_out_of_range"


def test_empty_database_is_200_and_silent(client, auth):
    body = client.get("/stats", headers=auth).json()
    assert body["stats"] == {"ph": None, "ec": None, "water_temp_f": None}
    assert [f["id"] for f in body["flags"]] == ["device_silent"] and body["severity"] == "watch"


def test_unknown_window_is_422(client, auth):
    assert client.get("/stats?window=1y", headers=auth).status_code == 422


def test_stats_needs_token(client):
    assert client.get("/stats").status_code == 401


def test_readings_limit_is_5000(client, auth):
    assert client.get("/readings?limit=5000", headers=auth).status_code == 200
    assert client.get("/readings?limit=5001", headers=auth).status_code == 422
