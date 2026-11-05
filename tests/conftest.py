"""Points the API at a temporary token, database and thresholds file before app is imported."""
import os
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOKEN = "token-for-tests"

_folder = Path(tempfile.mkdtemp(prefix="piserver-tests-"))
(_folder / "api_token").write_text(TOKEN)
os.environ["ENVMONITOR_TOKEN_FILE"] = str(_folder / "api_token")
os.environ["ENVMONITOR_DB"] = str(_folder / "unused.db")
os.environ["ENVMONITOR_THRESHOLDS"] = str(REPO / "thresholds.example.json")

import app  # noqa: E402  (must follow the environment setup)
import db  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB_PATH", tmp_path / "readings.db")
    thresholds = tmp_path / "thresholds.json"  # a copy, so a PUT never touches the repo file
    thresholds.write_text((REPO / "thresholds.example.json").read_text())
    monkeypatch.setattr(app, "THRESHOLDS_PATH", thresholds)
    db.init_db(app.DB_PATH)
    with TestClient(app.app) as test_client:
        yield test_client


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {TOKEN}"}
