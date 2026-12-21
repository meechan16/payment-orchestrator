"""Postgres pool and transactions. Schema changes live in migrations/ and run with python -m app.migrate."""
import hashlib
import secrets
from contextlib import contextmanager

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


def check_schema():
    """Refuse to serve against a database that has not been migrated to this code's version."""
    from alembic.script import ScriptDirectory

    from .migrate import alembic_config
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    with tx() as c:
        exists = c.execute("SELECT to_regclass('alembic_version') IS NOT NULL AS t").fetchone()["t"]
        current = exists and c.execute("SELECT version_num FROM alembic_version").fetchone()
    if not current or current["version_num"] != head:
        found = current["version_num"] if current else "none"
        raise RuntimeError(f"Database schema is at {found}, this code needs {head}. Run: python -m app.migrate")


def create_merchant(merchant_id, name, api_key, webhook_url, webhook_secret):
    with tx() as c:
        c.execute("""INSERT INTO merchants (id, name, api_key_hash, webhook_url, webhook_secret)
                     VALUES (%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING""",
                  (merchant_id, name, hash_key(api_key), webhook_url, webhook_secret))


def disable_merchant(merchant_id):
    """Switch a merchant's API key off. Its payments and history stay."""
    with tx() as c:
        c.execute("UPDATE merchants SET disabled_at=now() WHERE id=%s AND disabled_at IS NULL", (merchant_id,))
