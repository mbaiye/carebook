"""Baseline: the schema the app created before migrations existed.

Uses IF NOT EXISTS, so databases created by earlier versions of the app upgrade in place.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.execute("""
        CREATE TABLE IF NOT EXISTS appointments (
            id UUID PRIMARY KEY,
            clinician_id INT NOT NULL,
            slot TIMESTAMPTZ NOT NULL,
            patient_name TEXT NOT NULL,
            patient_email TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            confirmation_sent_at TIMESTAMPTZ,
            reminder_sent_at TIMESTAMPTZ,
            UNIQUE (clinician_id, slot)
        )
    """)
    op.execute("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS confirmation_sent_at TIMESTAMPTZ")
    op.execute("ALTER TABLE appointments ADD COLUMN IF NOT EXISTS reminder_sent_at TIMESTAMPTZ")


def downgrade():
    op.execute("DROP TABLE IF EXISTS appointments")
