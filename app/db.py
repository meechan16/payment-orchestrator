"""Postgres pool, transactions and migrations."""
import hashlib
import secrets
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config

pool = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=20, open=False, timeout=5,
                      kwargs={"row_factory": dict_row})


@contextmanager
def tx():
    """Commit on success, roll back on any exception."""
    with pool.connection() as conn:
        yield conn


def new_id(prefix):
    return f"{prefix}_{secrets.token_hex(12)}"


def hash_key(api_key):
    return hashlib.sha256(api_key.encode()).hexdigest()


def migrate():
    with tx() as c:
        c.execute("SELECT pg_advisory_xact_lock(727274)")  # several processes may boot together
        c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {r["name"] for r in c.execute("SELECT name FROM schema_migrations")}
        for f in sorted((Path(__file__).parent.parent / "migrations").glob("*.sql")):
            if f.name not in done:
                c.execute(f.read_text())
                c.execute("INSERT INTO schema_migrations VALUES (%s)", (f.name,))


def create_merchant(merchant_id, name, api_key, webhook_url, webhook_secret):
    with tx() as c:
        c.execute("INSERT INTO merchants VALUES (%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
                  (merchant_id, name, hash_key(api_key), webhook_url, webhook_secret))
