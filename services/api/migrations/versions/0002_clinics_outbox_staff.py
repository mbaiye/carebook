"""Clinics and schedules, the email outbox, staff accounts and the audit log.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    # --- The clinic domain, seeded with the same rows as app/domain.py ---
    op.execute("""
        CREATE TABLE clinics (
            id INT PRIMARY KEY,
            name TEXT NOT NULL,
            timezone TEXT NOT NULL,
            slot_minutes INT NOT NULL DEFAULT 30 CHECK (slot_minutes BETWEEN 5 AND 240),
            address TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE clinicians (
            id INT PRIMARY KEY,
            clinic_id INT NOT NULL REFERENCES clinics(id),
            name TEXT NOT NULL,
            specialty TEXT NOT NULL,
            active BOOLEAN NOT NULL DEFAULT true
        );
        CREATE TABLE working_hours (
            clinician_id INT NOT NULL REFERENCES clinicians(id) ON DELETE CASCADE,
            weekday INT NOT NULL CHECK (weekday BETWEEN 0 AND 6),
            start_time TIME NOT NULL,
            end_time TIME NOT NULL CHECK (end_time > start_time),
            PRIMARY KEY (clinician_id, weekday, start_time)
        );
        INSERT INTO clinics (id, name, timezone, slot_minutes, address) VALUES
            (1, 'Carebook Lagos', 'Africa/Lagos', 30, '12 Marina Road, Lagos Island, Lagos'),
            (2, 'Carebook London', 'Europe/London', 30, '40 Bloomsbury Way, London');
        INSERT INTO clinicians (id, clinic_id, name, specialty) VALUES
            (1, 1, 'Dr. Ada Okafor', 'General practice'),
            (2, 1, 'Dr. Tunde Bello', 'Paediatrics'),
            (3, 1, 'Dr. Maria Santos', 'Dermatology'),
            (4, 2, 'Dr. James Carter', 'General practice'),
            (5, 2, 'Dr. Priya Shah', 'Cardiology');
        INSERT INTO working_hours (clinician_id, weekday, start_time, end_time)
            SELECT c, d, '08:00', '18:00' FROM generate_series(1, 3) c, generate_series(0, 6) d;
        INSERT INTO working_hours (clinician_id, weekday, start_time, end_time)
            SELECT c, d, '09:00', '17:00' FROM generate_series(4, 5) c, generate_series(0, 4) d;
    """)

    # --- Appointments: link to clinicians, idempotent booking, reminder tracking ---
    op.execute("""
        ALTER TABLE appointments
            ADD CONSTRAINT appointments_clinician_fk FOREIGN KEY (clinician_id) REFERENCES clinicians(id),
            ADD COLUMN idempotency_key TEXT UNIQUE,
            ADD COLUMN request_hash TEXT,
            ADD COLUMN reminder_queued_at TIMESTAMPTZ,
            ADD COLUMN updated_at TIMESTAMPTZ NOT NULL DEFAULT now();
        CREATE INDEX appointments_slot ON appointments (slot);
    """)

    # --- The transactional outbox: an email job is saved in the same transaction as its booking ---
    op.execute("""
        CREATE TABLE outbox (
            id BIGSERIAL PRIMARY KEY,
            appointment_id UUID NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (kind IN ('confirmation', 'reminder', 'rescheduled')),
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'dead')),
            attempts INT NOT NULL DEFAULT 0,
            next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_error TEXT,
            traceparent TEXT,
            request_id TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            sent_at TIMESTAMPTZ
        );
        CREATE INDEX outbox_due ON outbox (next_attempt_at) WHERE status = 'pending';
        -- Bookings made before the outbox still get their confirmation.
        INSERT INTO outbox (appointment_id, kind)
            SELECT id, 'confirmation' FROM appointments WHERE confirmation_sent_at IS NULL;
    """)

    # --- Staff accounts, the audit log, and app settings ---
    op.execute("""
        CREATE TABLE staff_users (
            id SERIAL PRIMARY KEY,
            email TEXT NOT NULL UNIQUE CHECK (email = lower(email)),
            name TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'receptionist', 'clinician')),
            clinician_id INT REFERENCES clinicians(id),
            password_hash TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_login_at TIMESTAMPTZ,
            CHECK (role <> 'clinician' OR clinician_id IS NOT NULL)
        );
        CREATE TABLE audit_log (
            id BIGSERIAL PRIMARY KEY,
            at TIMESTAMPTZ NOT NULL DEFAULT now(),
            staff_user_id INT REFERENCES staff_users(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            detail JSONB NOT NULL DEFAULT '{}',
            request_id TEXT
        );
        CREATE INDEX audit_log_at ON audit_log (at DESC);
        CREATE TABLE app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    """)


def downgrade():
    op.execute("""
        DROP TABLE app_settings, audit_log, staff_users, outbox;
        DROP INDEX appointments_slot;
        ALTER TABLE appointments DROP CONSTRAINT appointments_clinician_fk,
            DROP COLUMN idempotency_key, DROP COLUMN request_hash,
            DROP COLUMN reminder_queued_at, DROP COLUMN updated_at;
        DROP TABLE working_hours, clinicians, clinics;
    """)
