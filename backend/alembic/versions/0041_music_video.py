"""Music videos

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-28 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'music_video',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspace.id', ondelete='CASCADE'), nullable=False),
        sa.Column('via_api', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('title', sa.String(200), nullable=False, server_default=''),
        sa.Column('language', sa.String(12), nullable=False, server_default='auto'),
        sa.Column('stage', sa.String(20), nullable=False, server_default='song'),
        sa.Column('stages', sa.JSON(), nullable=False),
        sa.Column('settings', sa.JSON(), nullable=False),
        sa.Column('song', sa.JSON(), nullable=False),
        sa.Column('story', sa.JSON(), nullable=False),
        sa.Column('shots', sa.JSON(), nullable=False),
        sa.Column('outputs', sa.JSON(), nullable=False),
        sa.Column('job_id', sa.String(36), nullable=True),
        sa.Column('created_by', sa.String(36), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_music_video_workspace_id', 'music_video', ['workspace_id'])
    op.create_index('ix_music_video_ws_updated', 'music_video', ['workspace_id', 'updated_at'])


def downgrade() -> None:
    op.drop_index('ix_music_video_ws_updated', 'music_video')
    op.drop_index('ix_music_video_workspace_id', 'music_video')
    op.drop_table('music_video')
