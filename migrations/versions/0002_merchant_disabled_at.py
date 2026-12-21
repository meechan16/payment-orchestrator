"""Let a merchant be switched off without deleting its history.

Used to retire the demo merchant whenever DEMO_MODE is off, so its well-known key stops working.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE merchants ADD COLUMN disabled_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE merchants DROP COLUMN disabled_at")
