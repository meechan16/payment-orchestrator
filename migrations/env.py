"""Alembic environment. Migrations are plain SQL, so there is no SQLAlchemy model metadata."""
from alembic import context
from sqlalchemy import create_engine, pool, text

from app import config

# Several processes may start at once (API replicas, workers, a deploy job); only one migrates at a time.
MIGRATION_LOCK = 727274


def sqlalchemy_url(url: str) -> str:
    """DATABASE_URL is a libpq URL; SQLAlchemy needs to be told to use psycopg 3."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def run_offline() -> None:
    context.configure(url=sqlalchemy_url(config.DATABASE_URL), literal_binds=True, transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(sqlalchemy_url(config.DATABASE_URL), poolclass=pool.NullPool)
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": MIGRATION_LOCK})
        conn.commit()
        try:
            context.configure(connection=conn, transaction_per_migration=True)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": MIGRATION_LOCK})
            conn.commit()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
