from datetime import datetime, timezone

import pytest

import app

NOW = datetime(2026, 11, 5, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(app, "now", lambda: NOW)


def current(client, auth):
    return client.get("/thresholds", headers=auth).json()


def test_get_returns_current_ranges(client, auth):
    assert current(client, auth)["ph"]["target"] == [5.5, 6.5]


def test_put_saves_and_stats_use_it_at_once(client, auth):
    client.post("/readings", json={"device": "envmonitor-1", "measured_at": "2026-11-04T23:50:00Z", "ph": 6.4}, headers=auth)
    ids = lambda: [f["id"] for f in client.get("/stats", headers=auth).json()["flags"]]  # noqa: E731
    assert "ph_off_target" not in ids()
    body = current(client, auth)
    body["ph"]["target"] = [5.5, 6.0]
    r = client.put("/thresholds", json=body, headers=auth)
    assert r.status_code == 200 and r.json()["ph"]["target"] == [5.5, 6.0]
    assert "ph_off_target" in ids()
    assert current(client, auth)["ph"]["target"] == [5.5, 6.0]


def test_target_outside_valid_is_422_and_file_unchanged(client, auth):
    body = current(client, auth)
    body["ph"]["target"] = [1, 6.5]
    r = client.put("/thresholds", json=body, headers=auth)
    assert r.status_code == 422 and "ph" in str(r.json()["detail"])
    assert current(client, auth)["ph"]["target"] == [5.5, 6.5]


def test_missing_field_is_422(client, auth):
    body = current(client, auth)
    del body["ec"]
    assert client.put("/thresholds", json=body, headers=auth).status_code == 422


def test_range_must_be_two_numbers(client, auth):
    body = current(client, auth)
    body["temp"]["target"] = [60]
    assert client.put("/thresholds", json=body, headers=auth).status_code == 422


def test_limits_must_be_positive(client, auth):
    body = current(client, auth)
    body["ph"]["drift_per_hour"] = 0
    assert client.put("/thresholds", json=body, headers=auth).status_code == 422


def test_thresholds_need_token(client):
    assert client.get("/thresholds").status_code == 401 and client.put("/thresholds", json={}).status_code == 401
