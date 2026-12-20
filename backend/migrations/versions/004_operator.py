"""Persist the one-way transition to a human conversation across session expiry."""

from alembic import op

revision = "004"
down_revision = "003"


def upgrade() -> None:
    op.execute("ALTER TABLE conversations ADD COLUMN human_only boolean NOT NULL DEFAULT false")
    op.execute("""UPDATE conversations c SET human_only=true WHERE EXISTS
        (SELECT 1 FROM events e WHERE e.conversation_id=c.id AND e.kind='operator.connected')""")


def downgrade() -> None:
    op.drop_column("conversations", "human_only")
