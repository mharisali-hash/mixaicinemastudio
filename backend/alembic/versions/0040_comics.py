"""Comics

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-26 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0040'
down_revision = '0039'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'comic',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspace.id', ondelete='CASCADE'), nullable=False),
        sa.Column('via_api', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('language', sa.String(12), nullable=False, server_default='en'),
        sa.Column('stage', sa.String(20), nullable=False, server_default='story'),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('settings', sa.JSON(), nullable=False),
        sa.Column('story', sa.JSON(), nullable=False),
        sa.Column('pages', sa.JSON(), nullable=False),
        sa.Column('job_id', sa.String(36), nullable=True),
        sa.Column('created_by', sa.String(36), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_comic_workspace_id', 'comic', ['workspace_id'])
    op.create_index('ix_comic_ws_updated', 'comic', ['workspace_id', 'updated_at'])


def downgrade() -> None:
    op.drop_index('ix_comic_ws_updated', 'comic')
    op.drop_index('ix_comic_workspace_id', 'comic')
    op.drop_table('comic')
