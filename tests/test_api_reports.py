import sqlite3

import pytest

import app
import db

FLAGS = [{"id": "ph_out_of_range", "evidence": "pH sensor fault: read 15.50-15.70, 3 of 3 readings outside the valid range 2.00-10.00."}]


def report(created_at, severity="act", device="envmonitor-1", **extra):
    return {"device": device, "created_at": created_at, "window_start": "2026-11-04T00:00:00Z",
            "window_end": created_at, "severity": severity, "flags": FLAGS, "headline": "pH sensor fault",
            "summary": "pH read 15.50-15.70.", "source": "model", "model": "qwen2.5:1.5b", "duration_s": 76.0,
            "flag_hash": "abc", **extra}


def store(*reports):
    with db.connect(app.DB_PATH) as conn:
        return [db.insert_report(conn, r) for r in reports]


def test_reports_newest_first_with_parsed_flags(client, auth):
    store(report("2026-11-04T10:00:00Z"), report("2026-11-04T20:00:00Z"))
    body = client.get("/reports", headers=auth).json()
    assert [r["created_at"] for r in body] == ["2026-11-04T20:00:00Z", "2026-11-04T10:00:00Z"]
    assert body[0]["flags"] == FLAGS and body[0]["severity"] == "act"


def test_since_is_inclusive_until_exclusive(client, auth):
    store(report("2026-11-04T10:00:00Z"), report("2026-11-04T20:00:00Z"))
    got = client.get("/reports", params={"since": "2026-11-04T10:00:00Z", "until": "2026-11-04T20:00:00Z"}, headers=auth).json()
    assert [r["created_at"] for r in got] == ["2026-11-04T10:00:00Z"]


def test_since_with_offset_is_converted_to_utc(client, auth):
    store(report("2026-11-04T23:30:00Z"))
    assert len(client.get("/reports", params={"since": "2026-11-04T18:30:00-05:00"}, headers=auth).json()) == 1
    assert client.get("/reports", params={"since": "2026-11-04T18:31:00-05:00"}, headers=auth).json() == []


def test_device_and_limit_filters(client, auth):
    store(report("2026-11-04T10:00:00Z"), report("2026-11-04T11:00:00Z", device="other"), report("2026-11-04T12:00:00Z"))
    assert len(client.get("/reports", params={"device": "envmonitor-1"}, headers=auth).json()) == 2
    assert len(client.get("/reports", params={"limit": 1}, headers=auth).json()) == 1
    assert client.get("/reports", params={"limit": 1001}, headers=auth).status_code == 422


def test_latest_report_and_404_when_empty(client, auth):
    r = client.get("/reports/latest", headers=auth)
    assert r.status_code == 404 and r.json()["detail"] == "No reports yet"
    store(report("2026-11-04T10:00:00Z"), report("2026-11-04T20:00:00Z", severity="watch"))
    assert client.get("/reports/latest", headers=auth).json()["severity"] == "watch"


def test_reports_need_token(client):
    assert client.get("/reports").status_code == 401 and client.get("/reports/latest").status_code == 401


def test_bad_severity_is_rejected_by_the_database(client):
    with pytest.raises(sqlite3.IntegrityError):
        store(report("2026-11-04T10:00:00Z", severity="ACT"))
