"""Database access: a connection pool and one transaction per request."""
import atexit
import json
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg.types.string import TextLoader
from psycopg_pool import ConnectionPool

from . import config

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=10, configure=_configure,
                               kwargs={"row_factory": dict_row, "autocommit": False}, open=True)
    return _pool


def _close_pool():
    if _pool is not None:
        _pool.close()


atexit.register(_close_pool)


def _configure(conn):
    # Date ranges travel as their text form, e.g. "[2026-01-01,)", which JSON can carry.
    conn.adapters.register_loader("daterange", TextLoader)


def reset_pool(url: str | None = None):
    global _pool
    if _pool is not None:
        _pool.close()
    _pool = None
    if url:
        config.DATABASE_URL = url


@contextmanager
def transaction():
    with pool().connection() as conn:
        with conn.transaction():
            yield conn


def get_conn():
    """FastAPI dependency: the whole request runs in one transaction (all-or-nothing)."""
    with transaction() as conn:
        yield conn


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def all_(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def setting(conn, key, default=None):
    row = one(conn, "SELECT value FROM settings WHERE key=%s", (key,))
    return row["value"] if row else default


def migrate(url: str | None = None):
    """Apply db/*.sql files in order, once each."""
    with psycopg.connect(url or config.DATABASE_URL, autocommit=False) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for f in sorted(config.MIGRATIONS_DIR.glob("*.sql")):
            if f.name in done:
                continue
            conn.execute(f.read_text())
            conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
        conn.commit()


__all__ = ["Jsonb", "json", "transaction", "get_conn", "one", "all_", "setting", "migrate"]
