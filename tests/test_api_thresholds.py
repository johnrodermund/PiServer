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


def test_nan_range_is_rejected(client, auth):
    body = client.get("/thresholds", headers=auth).text.replace("[5.5,6.5]", "[NaN,6.5]")
    assert "NaN" in body
    r = client.put("/thresholds", content=body, headers={**auth, "Content-Type": "application/json"})
    assert r.status_code == 422
    assert client.get("/thresholds", headers=auth).status_code == 200


def test_broken_file_still_serves_stats_and_defaults(client, auth):
    app.THRESHOLDS_PATH.write_text("{bad")
    body = client.get("/stats", headers=auth).json()
    assert "thresholds_invalid" in [f["id"] for f in body["flags"]]
    assert client.get("/thresholds", headers=auth).json()["ph"]["target"] == [5.5, 6.5]
    good = {"ph": {"valid": [2, 10], "target": [5.5, 6.5], "drift_per_hour": 0.05, "noisy_std": 0.3},
            "ec": {"valid": [0, 5000], "target": [200, 1000], "drift_per_hour": 10, "noisy_std": 50},
            "temp": {"valid": [30, 99], "target": [60, 80], "drift_per_hour": 1.0, "noisy_std": 2.0},
            "stuck_min_count": 6, "silent_intervals": 3, "default_interval_s": 600}
    assert client.put("/thresholds", json=good, headers=auth).status_code == 200  # PUT repairs the file
    assert "thresholds_invalid" not in [f["id"] for f in client.get("/stats", headers=auth).json()["flags"]]
