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


def apply_schema():
    from app.core.db import connect

    with connect() as conn:
        conn.execute(SCHEMA.read_text())


@pytest.fixture(scope="session")
def _schema():
    if not TEST_URL:
        pytest.skip("TEST_DATABASE_URL is not set (see .env.example)")
    try:
        apply_schema()
    except psycopg.OperationalError as e:
        # Exit without a traceback: psycopg's frames show the parsed URL, password included.
        pytest.exit(
            f"Can't connect with TEST_DATABASE_URL ({type(e).__name__}). Check it is the "
            "Session pooler string, the password has no [ ] around it, and characters "
            "like / @ : # ? [ ] in the password are URL-encoded.",
            returncode=2,
        )


@pytest.fixture
def db(_schema):
    from app.core.db import connect

    with connect() as conn:
        conn.execute(f"truncate {TABLES} restart identity cascade")
