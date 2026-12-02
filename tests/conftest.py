"""Test configuration.

Environment variables are set BEFORE the app is imported so tests use a throw-away
SQLite database and Chroma folder, run in rule-based mode (no OpenAI calls), and are
not slowed down by rate limits.
"""
import os
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp(prefix="support-bot-tests-"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_tmp / 'test.db').as_posix()}",
    "CHROMA_DIR": (_tmp / "chroma").as_posix(),
    "OPENAI_API_KEY": "",
    "RATE_LIMIT_PER_MINUTE": "1000",
    "LOGIN_RATE_LIMIT_PER_MINUTE": "1000",
    "USE_INPROCESS_MOCK_APIS": "true",
    "INTERNAL_API_KEY": "test-internal-key",
    "LOG_LEVEL": "WARNING",
})

PASSWORD = "password123"


@pytest.fixture(scope="session")
def _app_client():
    for module in ("fastapi", "sqlalchemy", "jose", "httpx", "pydantic_settings", "langchain_core"):
        pytest.importorskip(module)
    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as client:  # runs startup: creates tables, seeds, builds the RAG index
        yield client


@pytest.fixture
def client(_app_client):
    """The shared client, with the database reset to the seed data for every test."""
    from backend.database.seed import reset_and_seed

    reset_and_seed()
    return _app_client


@pytest.fixture
def login(client):
    def _login(email="priya@example.com"):
        r = client.post("/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return _login


@pytest.fixture
def chat(client):
    def _chat(headers, message, conversation_id=None, **extra):
        body = {"message": message, **extra}
        if conversation_id:
            body["conversation_id"] = conversation_id
        r = client.post("/chat", json=body, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    return _chat
