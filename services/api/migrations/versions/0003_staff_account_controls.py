"""Staff account controls: disabling accounts, locking after repeated wrong passwords, and
ending every session of an account (on sign-out, a password change, or when it's disabled).
Also indexes the outbox by appointment.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade():
    op.execute("""
        ALTER TABLE staff_users
            ADD COLUMN active BOOLEAN NOT NULL DEFAULT true,
            ADD COLUMN failed_logins INT NOT NULL DEFAULT 0,
            ADD COLUMN locked_until TIMESTAMPTZ,
            ADD COLUMN sessions_valid_after TIMESTAMPTZ NOT NULL DEFAULT now();
        -- Cancelling or rescheduling a booking deletes its outbox rows: without this index, each one
        -- scans the whole outbox.
        CREATE INDEX outbox_appointment ON outbox (appointment_id);
    """)


def downgrade():
    op.execute("""
        DROP INDEX outbox_appointment;
        ALTER TABLE staff_users DROP COLUMN active, DROP COLUMN failed_logins,
            DROP COLUMN locked_until, DROP COLUMN sessions_valid_after;
    """)
