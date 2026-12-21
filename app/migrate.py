"""Bring the database schema up to date: python -m app.migrate

Run it once per deploy, before the API and workers start. It is safe to run from several places at once.
"""
import logging
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config

from . import config

ROOT = Path(__file__).parent.parent
log = logging.getLogger("migrate")


def alembic_config() -> Config:
    return Config(str(ROOT / "alembic.ini"))


def _adopt_legacy_schema() -> None:
    """Databases created before Alembic tracked applied files in schema_migrations. Mark them as at 0001."""
    with psycopg.connect(config.DATABASE_URL, autocommit=True) as c:
        legacy = c.execute("SELECT to_regclass('schema_migrations') IS NOT NULL").fetchone()
        tracked = c.execute("SELECT to_regclass('alembic_version') IS NOT NULL").fetchone()
        if legacy and legacy[0] and not (tracked and tracked[0]):
            log.info("adopting a pre-Alembic schema as revision 0001")
            command.stamp(alembic_config(), "0001")


def upgrade(revision: str = "head") -> None:
    _adopt_legacy_schema()
    command.upgrade(alembic_config(), revision)


def main() -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s %(message)s")
    config.validate()
    upgrade()
    log.info("schema is up to date")


if __name__ == "__main__":
    main()
