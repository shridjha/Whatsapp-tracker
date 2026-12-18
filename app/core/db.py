from collections.abc import Iterator
from contextlib import contextmanager

import psycopg

from app.config import env


def connect() -> psycopg.Connection:
    # prepare_threshold=None: Supabase's transaction pooler cannot keep prepared statements.
    return psycopg.connect(env("DATABASE_URL"), prepare_threshold=None)


@contextmanager
def transaction() -> Iterator[psycopg.Cursor]:
    """Commit if the block finishes, roll back if it raises."""
    # shortcut: one connection per call, fine for one user; add psycopg_pool before phase 2.
    with connect() as conn, conn.cursor() as cur:
        yield cur
