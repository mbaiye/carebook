"""Where data lives. MemoryStore needs nothing and forgets on restart; PostgresStore is for real use.

Both offer the same methods, so the API code doesn't care which one it has. A booking and its
confirmation email job are written together, in one transaction: either both exist or neither does.
"""
import hashlib
import json
import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, domain
from .telemetry import span

logging.getLogger("alembic").setLevel(logging.WARNING)  # keep every log line JSON


class SlotTaken(Exception):
    pass


class IdempotencyConflict(Exception):
    """The same Idempotency-Key was sent with a different booking."""


class IdempotentReplay(Exception):
    def __init__(self, row):
        self.row = row


def request_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _clinician(c, clinic, hours):
    return domain.Clinician(
        id=c["id"], clinic_id=c["clinic_id"], name=c["name"], specialty=c["specialty"],
        timezone=clinic["timezone"], slot_minutes=clinic["slot_minutes"], hours=tuple(hours),
    )


def _now():
    return datetime.now(timezone.utc)


class MemoryStore:
    """For local development with no dependencies: data is lost when the process stops.
    Holds the sample clinics, and one local admin account (admin@carebook.example, local-only-password)."""

    def __init__(self):
        self.rows, self.outbox, self.staff, self.audit_log = {}, [], {}, []
        self.secret = config.APP_SECRET or secrets.token_hex(32)
        from .security import hash_password
        self.staff[1] = self._new_staff(1, "admin@carebook.example", "Local Admin", "admin", None,
                                        hash_password("local-only-password"))
        logging.getLogger("carebook.api").warning(json.dumps(
            {"level": "warning", "event": "memory_store", "detail": "no DATABASE_URL: data is kept in memory only"}))

    @staticmethod
    def _new_staff(staff_id, email, name, role, clinician_id, password_hash):
        return {"id": staff_id, "email": email, "name": name, "role": role, "clinician_id": clinician_id,
                "password_hash": password_hash, "active": True, "failed_logins": 0, "locked_until": None,
                "sessions_valid_after": _now()}

    def ping(self):
        return True

    def app_secret(self):
        return self.secret

    def clinics(self):
        return domain.CLINICS

    def clinicians(self, clinic_id=None):
        return [c for c in domain.CLINICIANS if clinic_id in (None, c["clinic_id"])]

    def clinician(self, clinician_id):
        found = next((c for c in domain.CLINICIANS if c["id"] == clinician_id), None)
        if not found:
            return None
        clinic = next(k for k in domain.CLINICS if k["id"] == found["clinic_id"])
        hours = [(d, s, e) for c, d, s, e in domain.WORKING_HOURS if c == clinician_id]
        return _clinician(found, clinic, hours)

    def booked(self, clinician_id, start, end):
        return {r["slot"] for r in self.rows.values() if r["clinician_id"] == clinician_id and start <= r["slot"] < end}

    def create(self, row, idempotency_key, payload_hash, traceparent, request_id):
        if idempotency_key:
            existing = next((r for r in self.rows.values() if r.get("idempotency_key") == idempotency_key), None)
            if existing:
                if existing["request_hash"] != payload_hash:
                    raise IdempotencyConflict()
                raise IdempotentReplay(existing)
        if any(r["clinician_id"] == row["clinician_id"] and r["slot"] == row["slot"] for r in self.rows.values()):
            raise SlotTaken()
        self.rows[row["id"]] = {**row, "idempotency_key": idempotency_key, "request_hash": payload_hash,
                                "created_at": datetime.now(timezone.utc)}
        self.outbox.append({"id": len(self.outbox) + 1, "appointment_id": row["id"], "kind": "confirmation",
                            "status": "pending", "attempts": 0, "last_error": None, "traceparent": traceparent,
                            "request_id": request_id, "created_at": datetime.now(timezone.utc)})

    def get(self, appointment_id):
        return self.rows.get(appointment_id)

    def reschedule(self, appointment_id, slot, traceparent, request_id):
        row = self.rows.get(appointment_id)
        if not row:
            return None
        if any(r["clinician_id"] == row["clinician_id"] and r["slot"] == slot and r["id"] != appointment_id
               for r in self.rows.values()):
            raise SlotTaken()
        row.update(slot=slot, reminder_sent_at=None, reminder_queued_at=None)
        self.outbox.append({"id": len(self.outbox) + 1, "appointment_id": appointment_id, "kind": "rescheduled",
                            "status": "pending", "attempts": 0, "last_error": None, "traceparent": traceparent,
                            "request_id": request_id, "created_at": datetime.now(timezone.utc)})
        return row

    def delete(self, appointment_id):
        self.outbox = [o for o in self.outbox if o["appointment_id"] != appointment_id]
        return self.rows.pop(appointment_id, None) is not None

    def staff_by_email(self, email):
        return next((dict(s) for s in self.staff.values() if s["email"] == email), None)

    def staff_by_id(self, staff_id):
        found = self.staff.get(staff_id)
        return dict(found) if found else None

    def create_staff(self, email, name, role, clinician_id, password_hash):
        existing = next((s for s in self.staff.values() if s["email"] == email), None)
        if existing:
            # A new password ends every session and clears any lock.
            existing.update(name=name, role=role, clinician_id=clinician_id, password_hash=password_hash,
                            failed_logins=0, locked_until=None, sessions_valid_after=_now())
            return existing["id"]
        new_id = max(self.staff) + 1
        self.staff[new_id] = self._new_staff(new_id, email, name, role, clinician_id, password_hash)
        return new_id

    def set_staff_active(self, email, active):
        found = next((s for s in self.staff.values() if s["email"] == email), None)
        if not found:
            return False
        found.update(active=active, sessions_valid_after=_now())
        return True

    def touch_login(self, staff_id):
        self.staff[staff_id].update(failed_logins=0, locked_until=None)

    def login_failed(self, staff_id, max_failures, lock_minutes):
        found = self.staff[staff_id]
        found["failed_logins"] += 1
        if found["failed_logins"] >= max_failures:
            found.update(failed_logins=0, locked_until=_now() + timedelta(minutes=lock_minutes))
            return True
        return False

    def end_sessions(self, staff_id):
        if staff_id in self.staff:
            self.staff[staff_id]["sessions_valid_after"] = _now()

    def staff_appointments(self, start, end, clinic_id=None, clinician_id=None):
        result = []
        for r in sorted(self.rows.values(), key=lambda r: r["slot"]):
            c = next(c for c in domain.CLINICIANS if c["id"] == r["clinician_id"])
            if start <= r["slot"] < end and clinic_id in (None, c["clinic_id"]) and clinician_id in (None, c["id"]):
                result.append({**r, "clinician_name": c["name"], "clinic_id": c["clinic_id"]})
        return result

    def audit(self, staff_id, action, detail, request_id):
        self.audit_log.append({"id": len(self.audit_log) + 1, "at": datetime.now(timezone.utc),
                               "staff_user_id": staff_id, "action": action, "detail": detail, "request_id": request_id})

    def audit_entries(self, limit):
        return list(reversed(self.audit_log))[:limit]

    def outbox_list(self, status, limit):
        return [o for o in reversed(self.outbox) if o["status"] == status][:limit]

    def outbox_retry(self, outbox_id):
        for o in self.outbox:
            if o["id"] == outbox_id and o["status"] == "dead":
                o.update(status="pending", attempts=0, last_error=None)
                return True
        return False


APPOINTMENT_COLUMNS = ("id::text", "clinician_id", "slot", "patient_name", "patient_email",
                       "confirmation_sent_at", "reminder_sent_at", "created_at", "idempotency_key", "request_hash")
APPOINTMENT_KEYS = ("id", "clinician_id", "slot", "patient_name", "patient_email",
                    "confirmation_sent_at", "reminder_sent_at", "created_at", "idempotency_key", "request_hash")
SELECT_APPOINTMENT = f"SELECT {', '.join(APPOINTMENT_COLUMNS)} FROM appointments"
MIGRATION_LOCK = 4242


def migrate(url):
    """Bring the schema up to date. Safe to run from several replicas at once: they take turns."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "migrations"))
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    with engine.connect() as conn:
        conn.execute(text(f"SELECT pg_advisory_lock({MIGRATION_LOCK})"))
        try:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            conn.commit()
            logging.getLogger("carebook.api").info(json.dumps(
                {"level": "info", "event": "migrations_complete", "revision": revision}))
        finally:
            conn.execute(text(f"SELECT pg_advisory_unlock({MIGRATION_LOCK})"))
            conn.commit()
    engine.dispose()


class PostgresStore:
    def __init__(self, url):
        import psycopg
        from psycopg_pool import ConnectionPool

        self.url, self.errors = url, psycopg.errors
        # The pool opens lazily, so the API starts even if the database isn't up yet: readiness says so.
        self.pool = ConnectionPool(url, min_size=1, max_size=10, open=False, timeout=3,
                                   kwargs={"connect_timeout": 2, "autocommit": True})
        self.ready, self._secret, self._reference, self._reference_at = False, None, None, 0.0

    def _conn(self):
        if not self.ready:
            self.pool.open(wait=False)
            migrate(self.url)
            self.ready = True
        return self.pool.connection()

    def ping(self):
        with self._conn() as conn:
            conn.execute("SELECT 1")

    def app_secret(self):
        if config.APP_SECRET:
            return config.APP_SECRET
        if not self._secret:
            with self._conn() as conn:
                conn.execute("INSERT INTO app_settings (key, value) VALUES ('app_secret', %s) ON CONFLICT DO NOTHING",
                             (secrets.token_hex(32),))
                self._secret = conn.execute("SELECT value FROM app_settings WHERE key = 'app_secret'").fetchone()[0]
        return self._secret

    def _load_reference(self):
        # Clinics change rarely, so cache them for a minute rather than query on every request.
        if self._reference and time.monotonic() - self._reference_at < 60:
            return self._reference
        with self._conn() as conn:
            clinics = [dict(zip(("id", "name", "timezone", "slot_minutes", "address"), r)) for r in
                       conn.execute("SELECT id, name, timezone, slot_minutes, address FROM clinics ORDER BY id")]
            clinicians = [dict(zip(("id", "clinic_id", "name", "specialty"), r)) for r in
                          conn.execute("SELECT id, clinic_id, name, specialty FROM clinicians WHERE active ORDER BY id")]
            hours = conn.execute("SELECT clinician_id, weekday, start_time, end_time FROM working_hours").fetchall()
        self._reference, self._reference_at = (clinics, clinicians, hours), time.monotonic()
        return self._reference

    def clinics(self):
        return self._load_reference()[0]

    def clinicians(self, clinic_id=None):
        return [c for c in self._load_reference()[1] if clinic_id in (None, c["clinic_id"])]

    def clinician(self, clinician_id):
        clinics, clinicians, hours = self._load_reference()
        found = next((c for c in clinicians if c["id"] == clinician_id), None)
        if not found:
            return None
        clinic = next(k for k in clinics if k["id"] == found["clinic_id"])
        return _clinician(found, clinic, [(d, s, e) for c, d, s, e in hours if c == clinician_id])

    def booked(self, clinician_id, start, end):
        with span("db.select booked_slots"), self._conn() as conn:
            rows = conn.execute("SELECT slot FROM appointments WHERE clinician_id = %s AND slot >= %s AND slot < %s",
                                (clinician_id, start, end)).fetchall()
        return {r[0].astimezone(timezone.utc) for r in rows}

    def _row(self, found):
        return dict(zip(APPOINTMENT_KEYS, found)) if found else None

    def create(self, row, idempotency_key, payload_hash, traceparent, request_id):
        with span("db.insert appointment_and_outbox"), self._conn() as conn:
            if idempotency_key:
                existing = self._row(conn.execute(f"{SELECT_APPOINTMENT} WHERE idempotency_key = %s",
                                                  (idempotency_key,)).fetchone())
                if existing:
                    if existing["request_hash"] != payload_hash:
                        raise IdempotencyConflict()
                    raise IdempotentReplay(existing)
            try:
                with conn.transaction():
                    conn.execute(
                        "INSERT INTO appointments (id, clinician_id, slot, patient_name, patient_email, idempotency_key, request_hash) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (row["id"], row["clinician_id"], row["slot"], row["patient_name"], row["patient_email"],
                         idempotency_key, payload_hash))
                    conn.execute("INSERT INTO outbox (appointment_id, kind, traceparent, request_id) VALUES (%s, 'confirmation', %s, %s)",
                                 (row["id"], traceparent, request_id))
            except self.errors.UniqueViolation as exc:
                if "idempotency_key" in str(exc):
                    # Two identical requests raced: the other one won, so return what it saved.
                    existing = self._row(conn.execute(f"{SELECT_APPOINTMENT} WHERE idempotency_key = %s",
                                                      (idempotency_key,)).fetchone())
                    if existing and existing["request_hash"] == payload_hash:
                        raise IdempotentReplay(existing) from None
                    raise IdempotencyConflict() from None
                raise SlotTaken() from None

    def get(self, appointment_id):
        with span("db.select appointment"), self._conn() as conn:
            return self._row(conn.execute(f"{SELECT_APPOINTMENT} WHERE id = %s", (appointment_id,)).fetchone())

    def reschedule(self, appointment_id, slot, traceparent, request_id):
        with span("db.update appointment_and_outbox"), self._conn() as conn:
            try:
                with conn.transaction():
                    updated = conn.execute(
                        "UPDATE appointments SET slot = %s, reminder_sent_at = NULL, reminder_queued_at = NULL, updated_at = now() "
                        "WHERE id = %s", (slot, appointment_id)).rowcount
                    if not updated:
                        return None
                    conn.execute("DELETE FROM outbox WHERE appointment_id = %s AND kind = 'reminder' AND status = 'pending'",
                                 (appointment_id,))
                    conn.execute("INSERT INTO outbox (appointment_id, kind, traceparent, request_id) VALUES (%s, 'rescheduled', %s, %s)",
                                 (appointment_id, traceparent, request_id))
            except self.errors.UniqueViolation:
                raise SlotTaken() from None
            return self._row(conn.execute(f"{SELECT_APPOINTMENT} WHERE id = %s", (appointment_id,)).fetchone())

    def delete(self, appointment_id):
        # The outbox rows go too (ON DELETE CASCADE): nothing about the patient is left behind.
        with span("db.delete appointment"), self._conn() as conn:
            return conn.execute("DELETE FROM appointments WHERE id = %s", (appointment_id,)).rowcount == 1

    STAFF_COLUMNS = ("id", "email", "name", "role", "clinician_id", "password_hash", "active", "failed_logins",
                     "locked_until", "sessions_valid_after")

    def _staff(self, where, value):
        with self._conn() as conn:
            found = conn.execute(f"SELECT {', '.join(self.STAFF_COLUMNS)} FROM staff_users WHERE {where} = %s",
                                 (value,)).fetchone()
        return dict(zip(self.STAFF_COLUMNS, found)) if found else None

    def staff_by_email(self, email):
        return self._staff("email", email)

    def staff_by_id(self, staff_id):
        return self._staff("id", staff_id)

    def create_staff(self, email, name, role, clinician_id, password_hash):
        # Running it again for the same email sets a new password: that ends every session and clears any lock.
        with self._conn() as conn:
            return conn.execute(
                "INSERT INTO staff_users (email, name, role, clinician_id, password_hash) VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (email) DO UPDATE SET name = EXCLUDED.name, role = EXCLUDED.role, "
                "clinician_id = EXCLUDED.clinician_id, password_hash = EXCLUDED.password_hash, "
                "failed_logins = 0, locked_until = NULL, sessions_valid_after = now() RETURNING id",
                (email, name, role, clinician_id, password_hash)).fetchone()[0]

    def set_staff_active(self, email, active):
        with self._conn() as conn:
            return conn.execute("UPDATE staff_users SET active = %s, sessions_valid_after = now() WHERE email = %s",
                                (active, email)).rowcount == 1

    def touch_login(self, staff_id):
        with self._conn() as conn:
            conn.execute("UPDATE staff_users SET last_login_at = now(), failed_logins = 0, locked_until = NULL "
                         "WHERE id = %s", (staff_id,))

    def login_failed(self, staff_id, max_failures, lock_minutes):
        """Counts a wrong password. Returns True if this one locked the account."""
        with self._conn() as conn:
            locked = conn.execute(
                "UPDATE staff_users SET "
                "  locked_until = CASE WHEN failed_logins + 1 >= %s THEN now() + make_interval(mins => %s) END, "
                "  failed_logins = CASE WHEN failed_logins + 1 >= %s THEN 0 ELSE failed_logins + 1 END "
                "WHERE id = %s RETURNING locked_until IS NOT NULL",
                (max_failures, lock_minutes, max_failures, staff_id)).fetchone()
        return bool(locked and locked[0])

    def end_sessions(self, staff_id):
        with self._conn() as conn:
            conn.execute("UPDATE staff_users SET sessions_valid_after = now() WHERE id = %s", (staff_id,))

    def staff_appointments(self, start, end, clinic_id=None, clinician_id=None):
        with span("db.select staff_appointments"), self._conn() as conn:
            rows = conn.execute(
                f"SELECT {', '.join('a.' + c for c in APPOINTMENT_COLUMNS)}, c.name, c.clinic_id "
                "FROM appointments a JOIN clinicians c ON c.id = a.clinician_id "
                "WHERE a.slot >= %s AND a.slot < %s AND (%s::int IS NULL OR c.clinic_id = %s) "
                "AND (%s::int IS NULL OR c.id = %s) ORDER BY a.slot",
                (start, end, clinic_id, clinic_id, clinician_id, clinician_id)).fetchall()
        return [{**dict(zip(APPOINTMENT_KEYS, r[:-2])), "clinician_name": r[-2], "clinic_id": r[-1]} for r in rows]

    def audit(self, staff_id, action, detail, request_id):
        with self._conn() as conn:
            conn.execute("INSERT INTO audit_log (staff_user_id, action, detail, request_id) VALUES (%s, %s, %s, %s)",
                         (staff_id, action, json.dumps(detail), request_id))

    def audit_entries(self, limit):
        keys = ("id", "at", "staff_user_id", "action", "detail", "request_id")
        with self._conn() as conn:
            return [dict(zip(keys, r)) for r in conn.execute(
                "SELECT id, at, staff_user_id, action, detail, request_id FROM audit_log ORDER BY at DESC LIMIT %s", (limit,))]

    def outbox_list(self, status, limit):
        keys = ("id", "appointment_id", "kind", "status", "attempts", "last_error", "created_at")
        with self._conn() as conn:
            return [dict(zip(keys, r)) for r in conn.execute(
                "SELECT id, appointment_id::text, kind, status, attempts, last_error, created_at FROM outbox "
                "WHERE status = %s ORDER BY id DESC LIMIT %s", (status, limit))]

    def outbox_retry(self, outbox_id):
        with self._conn() as conn:
            return conn.execute(
                "UPDATE outbox SET status = 'pending', attempts = 0, last_error = NULL, next_attempt_at = now() "
                "WHERE id = %s AND status = 'dead'", (outbox_id,)).rowcount == 1


def new_id():
    return str(uuid.uuid4())


def make_store():
    return PostgresStore(config.DATABASE_URL) if config.DATABASE_URL else MemoryStore()
