"""Indexes on the foreign keys that point at generation and job

Deleting a generation made SQLite read all of generation (parent_id) and job (generation_id) to apply
ON DELETE SET NULL, and a bulk run makes both tables large: 20-30 s under the write lock per Library delete
(live error log, 11-19 Dec). The job_id ones do the same for deleting jobs.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-19 12:00:00
"""
from alembic import op


revision = '0039'
down_revision = '0038'
branch_labels = None
depends_on = None

INDEXES = [
    ('ix_generation_parent_id', 'generation', 'parent_id'),
    ('ix_job_generation_id', 'job', 'generation_id'),
    ('ix_usage_ledger_job_id', 'usage_ledger', 'job_id'),
    ('ix_suggestion_job_id', 'suggestion', 'job_id'),
]


def upgrade() -> None:
    for name, table, col in INDEXES:
        op.execute(f'CREATE INDEX IF NOT EXISTS {name} ON {table} ({col})')


def downgrade() -> None:
    for name, _table, _col in INDEXES:
        op.execute(f'DROP INDEX IF EXISTS {name}')
