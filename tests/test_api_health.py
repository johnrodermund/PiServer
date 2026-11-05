import app
import db


def test_health_needs_no_token(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "readings": 0}


def test_reports_table_exists_after_startup(client):
    with db.connect(app.DB_PATH) as conn:
        assert conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0] == 0


def test_wrong_token_is_401(client):
    assert client.get("/readings", headers={"Authorization": "Bearer nope"}).status_code == 401
