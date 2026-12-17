"""Release MiniMax H3 to everyone (owner asked 17 Dec, after the server trial)

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-17 12:00:00
"""
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = '0037'
down_revision = '0036'
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # an empty table means a fresh install: app.rights.ensure_baseline releases every model on first start,
    # and a row here would make it skip that
    if not bind.execute(sa.text("SELECT 1 FROM right_release LIMIT 1")).first():
        return
    if bind.execute(sa.text("SELECT 1 FROM right_release WHERE kind = 'model' AND key = 'minimax_h3'")).first():
        return
    bind.execute(sa.text("INSERT INTO right_release (id, kind, key, released_by, released_at) "
                         "VALUES (:id, 'model', 'minimax_h3', NULL, :at)"),
                 {"id": str(uuid.uuid4()), "at": datetime.now(timezone.utc).replace(tzinfo=None)})


def downgrade() -> None:
    op.execute("DELETE FROM right_release WHERE kind = 'model' AND key = 'minimax_h3'")
