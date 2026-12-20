"""Publish the embedding space alongside the active knowledge revision."""

import sqlalchemy as sa
from alembic import op

revision = "003"
down_revision = "002"


def upgrade() -> None:
    op.add_column("kb_status", sa.Column("space", sa.Text(), nullable=True))
    # Older revisions cannot prove which space they use. Re-publish from cached vectors.
    op.execute("""
        UPDATE kb_status
        SET state='pending', detail='Ожидаем проверку векторного индекса',
            revision=NULL, updated_at=now()
        WHERE revision IS NOT NULL
    """)


def downgrade() -> None:
    op.drop_column("kb_status", "space")
