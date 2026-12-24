import atexit
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

import psycopg
from psycopg_pool import ConnectionPool

from app.config import env

# Connecting to Supabase takes about half a second, so connections stay open between requests: one always, three at most
# (Supabase's free plan has 15). `check` replaces one that dropped while idle; the TCP settings notice that in seconds.
pool = ConnectionPool(
    lambda: env("DATABASE_URL"),
    min_size=1,
    max_size=3,
    timeout=15,
    open=False,
    check=ConnectionPool.check_connection,
    kwargs={
        "prepare_threshold": None,  # Supabase's transaction pooler cannot keep prepared statements
        "connect_timeout": 10,
        "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3, "tcp_user_timeout": 10_000,
    },
)
atexit.register(pool.close)


def connect() -> AbstractContextManager[psycopg.Connection]:
    """A connection from the pool: commits if the block finishes, rolls back if it raises."""
    pool.open()  # does nothing if it is open
    return pool.connection()


@contextmanager
def transaction() -> Iterator[psycopg.Cursor]:
    """Commit if the block finishes, roll back if it raises."""
    with connect() as conn, conn.cursor() as cur:
        yield cur
