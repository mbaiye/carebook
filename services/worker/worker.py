"""Sends booking emails from the outbox, schedules reminders, and purges old records.

    python worker.py          run the email loop
    python worker.py purge    delete appointments older than RETENTION_DAYS, and old audit entries

How emails stay reliable:
  * The API writes each email job to the outbox table in the same transaction as the booking,
    so a booking can never exist without its confirmation email being queued.
  * This worker claims jobs with FOR UPDATE SKIP LOCKED and a short lease, so several workers can
    run at once without sending the same email twice, and a crashed worker's jobs are retried.
  * A failed send is retried with exponential backoff. After EMAIL_MAX_ATTEMPTS it's marked dead,
    raises an alert, and waits for a person to retry it from the staff page.
  * Redis is only a wake-up signal for speed. If it's down, the worker polls the outbox anyway.

Emails go over plain SMTP: Mailpit on a laptop, Amazon SES on AWS, or any provider. With no
SMTP_HOST, emails are only simulated.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import signal
import smtplib
import sys
import threading
import time
from datetime import timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from zoneinfo import ZoneInfo

import psycopg
import redis
from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Gauge, start_http_server

DATABASE_URL = os.environ.get("DATABASE_URL", "")
REDIS_URL = os.getenv("REDIS_URL", "")
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "5"))
SWEEP_SECONDS = float(os.getenv("SWEEP_SECONDS", "15"))
RETENTION_DAYS = int(os.getenv("RETENTION_DAYS", "30"))
AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "365"))
REMINDER_LEAD_MINUTES = int(os.getenv("REMINDER_LEAD_MINUTES", "1440"))  # 24 hours
EMAIL_MAX_ATTEMPTS = int(os.getenv("EMAIL_MAX_ATTEMPTS", "6"))
EMAIL_RETRY_BASE_SECONDS = float(os.getenv("EMAIL_RETRY_BASE_SECONDS", "30"))
LEASE_SECONDS = 120
APP_SECRET = os.getenv("APP_SECRET", "")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8080").rstrip("/")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_STARTTLS = os.getenv("SMTP_STARTTLS", "true").lower() == "true"
EMAIL_FROM = os.getenv("EMAIL_FROM", "Carebook <bookings@carebook.example>")
# Where patients' replies go. Defaults to the sender.
EMAIL_REPLY_TO = os.getenv("EMAIL_REPLY_TO", "")
OTEL_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
log = logging.getLogger("carebook.worker")

SENT = Counter("emails_sent_total", "Emails sent", ["kind"])
FAILED = Counter("emails_failed_total", "Failed send attempts, each of which will be retried or dead-lettered", ["kind"])
DEAD = Counter("emails_dead_total", "Emails that failed every retry", ["kind"])
ERRORS = Counter("worker_errors_total", "Worker errors", ["source"])
CONFIRMATIONS_PENDING = Gauge("confirmations_pending", "Confirmation emails waiting in the outbox")
REMINDERS_DUE = Gauge("reminders_due", "Reminder emails waiting in the outbox")
OUTBOX_DEAD = Gauge("outbox_dead", "Emails that failed every retry and need a person")
OUTBOX_OLDEST = Gauge("outbox_oldest_pending_seconds", "Age of the oldest email still waiting")

if OTEL_ENDPOINT:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    _provider = TracerProvider(resource=Resource.create({"service.name": "carebook-worker"}))
    _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{OTEL_ENDPOINT.rstrip('/')}/v1/traces")))
    trace.set_tracer_provider(_provider)
tracer = trace.get_tracer("carebook.worker")

stopping = threading.Event()


def emit(level, **fields):
    # Never pass names, email addresses, appointment IDs or tokens here.
    log.info(json.dumps({"level": level, **fields}))


def connect():
    return psycopg.connect(DATABASE_URL, connect_timeout=2, autocommit=True)


# ---------------------------------------------------------------- pure helpers (unit tested)

def manage_token(app_secret, appointment_id):
    """Must match the API's app/security.py manage_token."""
    key = hmac.new(app_secret.encode(), b"manage-link", hashlib.sha256).digest()
    signature = hmac.new(key, appointment_id.encode(), hashlib.sha256).digest()
    return f"{appointment_id}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def backoff_seconds(attempts):
    """30s, 1m, 2m, 4m, 8m... capped at an hour."""
    return min(EMAIL_RETRY_BASE_SECONDS * 2 ** max(attempts - 1, 0), 3600)


def compose(job, app_secret):
    """Builds the email for one outbox job. job holds the appointment, clinician and clinic details."""
    zone = ZoneInfo(job["timezone"])
    when = job["slot"].astimezone(zone).strftime("%A %d %B %Y at %H:%M") + f" ({job['timezone']})"
    # The token goes after #, so it never reaches a server log: browsers don't send fragments.
    link = f"{PUBLIC_BASE_URL}/manage#token={manage_token(app_secret, job['appointment_id'])}"
    subjects = {
        "confirmation": f"Your appointment with {job['clinician']} is booked",
        "reminder": f"Reminder: your appointment with {job['clinician']}",
        "rescheduled": f"Your appointment with {job['clinician']} has moved",
    }
    intros = {
        "confirmation": "Your appointment is confirmed.",
        "reminder": "This is a reminder about your upcoming appointment.",
        "rescheduled": "Your appointment has been moved to a new time.",
    }
    message = EmailMessage()
    message["From"] = EMAIL_FROM
    message["To"] = job["email"]
    if EMAIL_REPLY_TO:
        message["Reply-To"] = EMAIL_REPLY_TO
    message["Subject"] = subjects[job["kind"]]
    # Mail providers mark messages without these as likely spam. The ID is the same on every retry
    # of one job, so a retried send after a timeout shows up once, not twice.
    message["Date"] = formatdate(localtime=False, usegmt=True)
    domain = EMAIL_FROM.rsplit("@", 1)[-1].strip("> ") if "@" in EMAIL_FROM else "carebook.local"
    message["Message-ID"] = f"<carebook-outbox-{job['outbox_id']}@{domain}>" if job.get("outbox_id") \
        else make_msgid(domain=domain)
    message.set_content(
        f"Hello {job['name']},\n\n{intros[job['kind']]}\n\n"
        f"Clinician: {job['clinician']}\nWhen: {when}\nWhere: {job['clinic']}, {job['address']}\n\n"
        f"To reschedule or cancel, use this private link. Anyone with it can change your booking, so don't share it:\n"
        f"{link}\n\n"
        f"If you can't make it, please cancel with the link above so someone else can have the time.\n\n"
        f"{job['clinic']}\n"
    )
    return message


def deliver(message):
    if not SMTP_HOST:
        return  # Simulated: nothing is sent.
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as smtp:
        if SMTP_STARTTLS:
            smtp.starttls()
        if SMTP_USER:
            smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(message)


# ---------------------------------------------------------------- the outbox

_secret = None


def app_secret(conn):
    """The same secret the API uses: from the environment, or created once in the database."""
    global _secret
    if APP_SECRET:
        return APP_SECRET
    if not _secret:
        conn.execute("INSERT INTO app_settings (key, value) VALUES ('app_secret', %s) ON CONFLICT DO NOTHING",
                     (secrets.token_hex(32),))
        _secret = conn.execute("SELECT value FROM app_settings WHERE key = 'app_secret'").fetchone()[0]
    return _secret


CLAIM = """
UPDATE outbox o SET attempts = o.attempts + 1, next_attempt_at = now() + make_interval(secs => %s)
FROM appointments a JOIN clinicians c ON c.id = a.clinician_id JOIN clinics k ON k.id = c.clinic_id
WHERE a.id = o.appointment_id AND o.id IN (
    SELECT id FROM outbox WHERE status = 'pending' AND next_attempt_at <= now()
    ORDER BY id LIMIT 10 FOR UPDATE SKIP LOCKED)
RETURNING o.id, o.kind, o.attempts, o.traceparent, o.request_id, a.id::text, a.patient_name,
          a.patient_email, a.slot, c.name, k.name, k.timezone, k.address
"""
JOB_KEYS = ("outbox_id", "kind", "attempts", "traceparent", "request_id", "appointment_id", "name",
            "email", "slot", "clinician", "clinic", "timezone", "address")


def process_batch():
    """Claims up to ten due emails and sends them. Returns how many it claimed."""
    with connect() as conn:
        secret = app_secret(conn)
        # Claiming sets a lease: if this worker dies mid-send, the job becomes due again.
        jobs = [dict(zip(JOB_KEYS, r)) for r in conn.execute(CLAIM, (LEASE_SECONDS,)).fetchall()]
        for job in jobs:
            send(conn, job, secret)
    return len(jobs)


def send(conn, job, secret):
    parent = propagate.extract({"traceparent": job["traceparent"]} if job["traceparent"] else {})
    with tracer.start_as_current_span("send_email", context=parent, attributes={
            "carebook.email.kind": job["kind"], "carebook.email.attempt": job["attempts"],
            "carebook.outbox.id": job["outbox_id"], "carebook.request_id": job["request_id"] or ""}) as span:
        try:
            message = compose(job, secret)
        except Exception as exc:
            # A job that can't even be written (a bad time zone, an unknown kind) will fail the same way
            # every time, so retrying only delays the others. It goes straight to dead-letter for a person.
            span.set_status(trace.StatusCode.ERROR, type(exc).__name__)
            conn.execute("UPDATE outbox SET status = 'dead', last_error = %s WHERE id = %s",
                         (f"compose: {type(exc).__name__}", job["outbox_id"]))
            DEAD.labels(job["kind"]).inc()
            emit("error", event="email_dead", kind=job["kind"], attempt=job["attempts"],
                 error=type(exc).__name__, request_id=job["request_id"])
            return
        try:
            deliver(message)
        except (OSError, smtplib.SMTPException) as exc:
            FAILED.labels(job["kind"]).inc()
            span.set_status(trace.StatusCode.ERROR, type(exc).__name__)
            dead = job["attempts"] >= EMAIL_MAX_ATTEMPTS
            conn.execute(
                "UPDATE outbox SET status = %s, last_error = %s, next_attempt_at = now() + make_interval(secs => %s) WHERE id = %s",
                ("dead" if dead else "pending", type(exc).__name__, backoff_seconds(job["attempts"]), job["outbox_id"]))
            if dead:
                DEAD.labels(job["kind"]).inc()
            emit("error", event="email_dead" if dead else "email_failed", kind=job["kind"], attempt=job["attempts"],
                 error=type(exc).__name__, request_id=job["request_id"])
            return
        with conn.transaction():
            conn.execute("UPDATE outbox SET status = 'sent', sent_at = now(), last_error = NULL WHERE id = %s",
                         (job["outbox_id"],))
            column = {"confirmation": "confirmation_sent_at", "reminder": "reminder_sent_at"}.get(job["kind"])
            if column:
                conn.execute(f"UPDATE appointments SET {column} = now() WHERE id = %s", (job["appointment_id"],))
    SENT.labels(job["kind"]).inc()
    emit("info", event="email_sent", kind=job["kind"], attempt=job["attempts"], simulated=not SMTP_HOST,
         request_id=job["request_id"])


def sweep():
    """Queues reminders that have come due, and updates the outbox gauges."""
    lead = timedelta(minutes=REMINDER_LEAD_MINUTES)
    with connect() as conn:
        # People who book inside the reminder window already have a fresh confirmation, so they're skipped.
        conn.execute("""
            WITH due AS (
                UPDATE appointments SET reminder_queued_at = now()
                WHERE reminder_queued_at IS NULL AND reminder_sent_at IS NULL AND slot > now()
                  AND slot - %s <= now() AND created_at <= slot - %s
                RETURNING id)
            INSERT INTO outbox (appointment_id, kind) SELECT id, 'reminder' FROM due
        """, (lead, lead))
        counts = dict(conn.execute(
            "SELECT kind || ':' || status, count(*) FROM outbox WHERE status <> 'sent' GROUP BY 1").fetchall())
        oldest = conn.execute(
            "SELECT coalesce(extract(epoch FROM now() - min(created_at)), 0) FROM outbox WHERE status = 'pending'").fetchone()[0]
    CONFIRMATIONS_PENDING.set(counts.get("confirmation:pending", 0))
    REMINDERS_DUE.set(counts.get("reminder:pending", 0))
    OUTBOX_DEAD.set(sum(v for k, v in counts.items() if k.endswith(":dead")))
    OUTBOX_OLDEST.set(float(oldest))


def wait_for_work(queue):
    """Sleeps until woken by Redis or POLL_SECONDS pass, whichever is first."""
    if queue is not None:
        try:
            queue.blpop("notifications", timeout=max(1, int(POLL_SECONDS)))
            return
        except redis.RedisError as exc:
            ERRORS.labels("redis").inc()
            emit("warning", event="queue_unavailable", error=type(exc).__name__)
    stopping.wait(POLL_SECONDS)


def run():
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    start_http_server(9100)
    queue = redis.Redis.from_url(REDIS_URL, socket_connect_timeout=2, socket_timeout=POLL_SECONDS + 2) if REDIS_URL else None
    last_sweep = 0.0
    emit("info", event="worker_started", email="smtp" if SMTP_HOST else "simulated")
    while not stopping.is_set():
        claimed = 0
        try:
            if time.monotonic() - last_sweep >= SWEEP_SECONDS:
                last_sweep = time.monotonic()
                sweep()
            claimed = process_batch()
        except psycopg.Error as exc:
            ERRORS.labels("database").inc()
            emit("error", event="database_unavailable", error=type(exc).__name__)
            stopping.wait(2)
        except Exception as exc:
            # Anything else: log its type only (its message may quote a patient's details), wait, and carry
            # on. A crash here would only restart the container into the same problem.
            ERRORS.labels("unexpected").inc()
            emit("error", event="worker_error", error=type(exc).__name__)
            stopping.wait(5)
        if not claimed and not stopping.is_set():
            wait_for_work(queue)
    # SIGTERM finishes the current batch first, so a deploy never cuts an email in half.
    emit("info", event="worker_stopped")
    provider = trace.get_tracer_provider()
    if hasattr(provider, "shutdown"):
        provider.shutdown()  # flush the last spans


def purge():
    with connect() as conn:
        deleted = conn.execute(
            "DELETE FROM appointments WHERE slot < now() - make_interval(days => %s)", (RETENTION_DAYS,)).rowcount
        audit = conn.execute(
            "DELETE FROM audit_log WHERE at < now() - make_interval(days => %s)", (AUDIT_RETENTION_DAYS,)).rowcount
    emit("info", event="purge_complete", deleted=deleted, retention_days=RETENTION_DAYS, audit_deleted=audit)


if __name__ == "__main__":
    if not DATABASE_URL:
        sys.exit("DATABASE_URL is required")
    purge() if sys.argv[1:] == ["purge"] else run()
