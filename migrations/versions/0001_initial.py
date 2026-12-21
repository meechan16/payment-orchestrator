"""Initial schema: merchants, payments, attempts, refunds, ledger, events, webhooks and the job queue.

Revision ID: 0001
Revises:
"""
from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = ("jobs", "webhook_deliveries", "events", "ledger_entries", "refunds", "attempts", "idempotency_keys",
          "payments", "merchants")


def upgrade() -> None:
    # Straight to the psycopg cursor with no parameters, so the plpgsql body and comments are sent untouched.
    op.get_bind().connection.cursor().execute((Path(__file__).parent / "0001_initial.sql").read_text())


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(TABLES)}")
    op.execute("DROP FUNCTION ledger_must_balance()")
