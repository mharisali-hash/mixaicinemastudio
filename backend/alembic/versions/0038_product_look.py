"""Product Shoot saved looks

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-18 12:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0038'
down_revision = '0037'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'product_look',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('workspace_id', sa.String(36), sa.ForeignKey('workspace.id', ondelete='CASCADE'), nullable=False),
        sa.Column('created_by', sa.String(36), nullable=True),
        sa.Column('name', sa.String(80), nullable=False),
        sa.Column('recipe', sa.JSON(), nullable=False),
        sa.Column('preview_generation_id', sa.String(36), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_product_look_workspace_id', 'product_look', ['workspace_id'])


def downgrade() -> None:
    op.drop_index('ix_product_look_workspace_id', 'product_look')
    op.drop_table('product_look')
