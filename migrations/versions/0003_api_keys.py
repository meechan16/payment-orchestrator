"""API keys get their own table, so a merchant can hold several, rotate them and revoke one without downtime.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE api_keys (
          id           text PRIMARY KEY,
          merchant_id  text NOT NULL REFERENCES merchants,
          prefix       text NOT NULL,                 -- the first characters, to tell keys apart; never the key
          key_hash     text NOT NULL UNIQUE,          -- sha256 of a 256-bit random key
          created_at   timestamptz NOT NULL DEFAULT now(),
          last_used_at timestamptz,
          revoked_at   timestamptz
        );
        CREATE INDEX ON api_keys (merchant_id);
        INSERT INTO api_keys (id, merchant_id, prefix, key_hash)
          SELECT 'key_' || substr(md5(random()::text || id), 1, 24), id, '(migrated)', api_key_hash FROM merchants;
        ALTER TABLE merchants DROP COLUMN api_key_hash;
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE merchants ADD COLUMN api_key_hash text UNIQUE;
        UPDATE merchants m SET api_key_hash = (SELECT key_hash FROM api_keys k WHERE k.merchant_id = m.id
                                               AND revoked_at IS NULL ORDER BY created_at DESC LIMIT 1);
        UPDATE merchants SET api_key_hash = 'revoked:' || id WHERE api_key_hash IS NULL;
        ALTER TABLE merchants ALTER COLUMN api_key_hash SET NOT NULL;
        DROP TABLE api_keys;
    """)
