import os
from pathlib import Path

import psycopg
import pytest

SCHEMA = Path(__file__).parents[1] / "app" / "core" / "schema.sql"
TABLES = "login_tokens, processed_messages, expenses, categories, users"
TEST_URL = os.environ.get("TEST_DATABASE_URL")


def pytest_configure(config):
    # Every DB test empties all tables, so never point the app at the real database.
    if TEST_URL and TEST_URL == os.environ.get("DATABASE_URL"):
        pytest.exit("TEST_DATABASE_URL equals DATABASE_URL; tests would wipe real data.", returncode=2)
    if TEST_URL:
        os.environ["DATABASE_URL"] = TEST_URL


class _SharedConnection:
    """One connection for the whole run: `with` commits or rolls back but never closes.

    The app's own connection pool has its own test in test_core.py.
    """

    def __init__(self, conn: psycopg.Connection):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type:
            self._conn.rollback()
        else:
            self._conn.commit()


def apply_schema():
    from app.core.db import connect

    with connect() as conn:
        conn.execute(SCHEMA.read_text())


@pytest.fixture(scope="session")
def _schema():
    if not TEST_URL:
        pytest.skip("TEST_DATABASE_URL is not set (see .env.example)")
    from app.core import db

    real_connect = db.connect
    try:
        conn = psycopg.connect(TEST_URL, prepare_threshold=None)
    except psycopg.OperationalError as e:
        # Exit without a traceback: psycopg's frames show the parsed URL, password included.
        pytest.exit(
            f"Can't connect with TEST_DATABASE_URL ({type(e).__name__}). Check it is the "
            "Session pooler string, the password has no [ ] around it, and characters "
            "like / @ : # ? [ ] in the password are URL-encoded.",
            returncode=2,
        )
    db.connect = lambda: _SharedConnection(conn)
    apply_schema()
    yield
    db.connect = real_connect
    conn.close()


@pytest.fixture
def db(_schema):
    from app.core.db import connect

    with connect() as conn:
        conn.execute(f"truncate {TABLES} restart identity cascade")


# --- bot: environment, client, WhatsApp payloads ---

BOT_ENV = {
    "ALLOWED_NUMBERS": "16505551234",
    "WHATSAPP_TOKEN": "test-token",
    "WHATSAPP_PHONE_ID": "106540352242922",
    "WHATSAPP_APP_SECRET": "test-app-secret",
    "WHATSAPP_VERIFY_TOKEN": "test-verify-token",
    "GEMINI_API_KEY": "test-gemini-key",
    "GEMINI_MODEL": "test-model",
    "BASE_URL": "https://bot.example.test",
    "SESSION_SECRET": "test-session-secret-not-for-real-use",
}
OWNER = "16505551234"


@pytest.fixture
def bot_env(monkeypatch):
    for name, value in BOT_ENV.items():
        monkeypatch.setenv(name, value)
    if not os.environ.get("DATABASE_URL"):
        monkeypatch.setenv("DATABASE_URL", "postgresql://unused")  # tests that skip the DB still start the app


@pytest.fixture
def client(bot_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:  # `with` runs startup, including the env check
        yield c


def sign(body: bytes, secret: str = BOT_ENV["WHATSAPP_APP_SECRET"]) -> str:
    import hashlib
    import hmac

    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def wa_payload(*messages: dict, statuses: list | None = None) -> dict:
    """Envelope shaped like Meta's webhook examples (whatsapp_business_account → changes → value)."""
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"display_phone_number": "15550783881", "phone_number_id": BOT_ENV["WHATSAPP_PHONE_ID"]},
    }
    if messages:
        value["contacts"] = [{"profile": {"name": "Owner"}, "wa_id": messages[0]["from"]}]
        value["messages"] = list(messages)
    if statuses:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account", "entry": [{"id": "102290129340398", "changes": [{"field": "messages", "value": value}]}]}


def text_msg(body: str, msg_id: str = "wamid.in.1", sender: str = OWNER, reply_to: str | None = None) -> dict:
    msg = {"from": sender, "id": msg_id, "timestamp": "1749416383", "type": "text", "text": {"body": body}}
    if reply_to:
        msg["context"] = {"from": "15550783881", "id": reply_to}
    return msg


def post_webhook(client, payload: dict, signature: str | None = "auto"):
    import json

    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json"}
    if signature == "auto":
        signature = sign(body)
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return client.post("/webhook", content=body, headers=headers)


@pytest.fixture
def handled(monkeypatch):
    """Records (user, message) instead of handling, for tests of the webhook itself."""
    from app.bot import handle

    calls = []
    monkeypatch.setattr(handle, "handle_message", lambda user, message: calls.append((user, message)))
    return calls


# --- bot: fakes for Gemini and WhatsApp ---


@pytest.fixture
def sent(monkeypatch):
    """Records outgoing WhatsApp texts; each gets an id like wamid.out.1."""
    from app.bot import whatsapp

    messages = []

    def fake_send_text(to: str, body: str, reply_to: str | None = None) -> str:
        messages.append({"to": to, "body": body, "reply_to": reply_to, "id": f"wamid.out.{len(messages) + 1}"})
        return messages[-1]["id"]

    monkeypatch.setattr(whatsapp, "send_text", fake_send_text)
    return messages


class FakeGemini:
    def __init__(self):
        self.answer = None  # an Understanding, or an Exception to raise
        self.calls = []

    def __call__(self, text, categories, today, audio=None, candidates=()):
        self.calls.append({"text": text, "categories": categories, "today": today, "audio": audio, "candidates": list(candidates)})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def gemini(monkeypatch):
    from app.bot import gemini as gemini_module

    fake = FakeGemini()
    monkeypatch.setattr(gemini_module, "understand", fake)
    return fake


def audio_msg(msg_id: str = "wamid.in.v1", sender: str = OWNER, media_id: str = "1908647269898587") -> dict:
    """Voice note shaped like Meta's audio webhook example."""
    return {
        "from": sender, "id": msg_id, "timestamp": "1744344496", "type": "audio",
        "audio": {"mime_type": "audio/ogg; codecs=opus", "sha256": "abc", "id": media_id, "voice": True},
    }


@pytest.fixture
def media(monkeypatch):
    """Fake media download: returns fixed OGG bytes and records the media ids asked for."""
    from app.bot import whatsapp

    asked = []

    def fake_download(media_id: str) -> tuple[bytes, str]:
        asked.append(media_id)
        return b"OggS-fake-voice", "audio/ogg"

    monkeypatch.setattr(whatsapp, "download_media", fake_download)
    return asked


# --- dashboard ---


@pytest.fixture
def web(bot_env):
    """Browser-like client on https, so the Secure session cookie is sent back."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="https://testserver") as c:
        yield c


def login(web, phone: str = OWNER):
    """Log `web` in as the user with this number (created if new); returns the user."""
    from app.core import repo

    user = repo.get_or_create_user(phone)
    r = web.get(f"/login?t={repo.create_login_token(user.id)}", follow_redirects=False)
    assert r.status_code == 303, r.text
    return user
