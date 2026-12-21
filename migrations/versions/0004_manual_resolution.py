"""Record who settled a payment by hand, and allow an attempt to be closed by a person.

Revision ID: 0004
Revises: 0003
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX payments_needing_review ON payments (created_at) WHERE status = 'requires_review'")


def downgrade() -> None:
    op.execute("DROP INDEX payments_needing_review")
