"""Carebook booking API.

Uses PostgreSQL and Redis when their URLs are set. With no database it keeps data in memory, for
local development only. The same code runs everywhere; only the environment changes.

Patients book without an account and manage their booking with a signed link. Clinic staff log in,
and every time they view patient details, it's written to an audit log.
"""
import json
import logging
import random
import sys
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import propagate
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field, field_validator

from . import config, security
from .domain import all_slots, is_valid_slot, local_day_bounds
from .store import IdempotencyConflict, IdempotentReplay, SlotTaken, make_store, new_id, request_hash
from .telemetry import current_traceparent, span, trace_id, tracer

logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(message)s")
log = logging.getLogger("carebook.api")
logging.getLogger("uvicorn.access").disabled = True

REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "route", "status"])
LATENCY = Histogram("http_request_duration_seconds", "Request latency", ["route"])
BOOKINGS = Counter("bookings_total", "Booking attempts", ["result"])
QUEUE_FAILURES = Counter("notification_enqueue_failures_total", "Wake-up signals to the worker that could not be sent")
LOGINS = Counter("staff_logins_total", "Staff login attempts", ["result"])
ERRORS = Counter("unhandled_errors_total", "Requests that failed with an unexpected error", ["error"])
STAFF_COOKIE = "carebook_staff"


class Queue:
    """A wake-up signal for the worker, so emails go out within a second. Optional: the outbox
    in the database is the real queue, and the worker polls it anyway. Holds IDs only, never personal data."""

    def __init__(self, url):
        self.client = None
        if url:
            import redis

            self.client = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)

    def wake(self, appointment_id):
        if not self.client:
            return
        try:
            self.client.rpush("notifications", appointment_id)
        except Exception as exc:
            QUEUE_FAILURES.inc()
            emit("warning", event="wake_failed", error=type(exc).__name__)


store = make_store()
queue = Queue(config.REDIS_URL)
app = FastAPI(title="Carebook", version=config.VERSION, docs_url="/docs", redoc_url=None)


def emit(level, **fields):
    # Never pass names, email addresses, appointment IDs or tokens here.
    log.info(json.dumps({"level": level, **fields}))


@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception):
    """Any error nobody planned for. Logs the error's type only: a database error's message can
    quote the row it failed on, which may hold a patient's name or email address."""
    ERRORS.labels(type(exc).__name__).inc()
    emit("error", event="unhandled_error", error=type(exc).__name__,
         request_id=getattr(request.state, "request_id", None), trace_id=trace_id())
    return JSONResponse(status_code=500, content={"detail": "internal error"})


@app.middleware("http")
async def observe(request: Request, call_next):
    """Request IDs, a trace span, metrics and one log line for every request."""
    start = time.perf_counter()
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    request.state.request_id = request_id
    status = 500
    with tracer.start_as_current_span(f"{request.method} {request.url.path.split('/')[1] or '/'}",
                                      context=propagate.extract(dict(request.headers))) as current:
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            duration = time.perf_counter() - start
            route = getattr(request.scope.get("route"), "path", "unmatched")
            current.update_name(f"{request.method} {route}")
            current.set_attributes({"http.request.method": request.method, "http.route": route,
                                    "http.response.status_code": status, "carebook.request_id": request_id})
            REQUESTS.labels(request.method, route, str(status)).inc()
            LATENCY.labels(route).observe(duration)
            # The route pattern only. Never the body, query string, real IDs or tokens: they can identify a patient.
            log.info(json.dumps({
                "level": "info", "method": request.method, "route": route, "status": status,
                "duration_ms": round(duration * 1000, 1), "version": config.VERSION,
                "request_id": request_id, "trace_id": trace_id(),
            }))


# ---------------------------------------------------------------- health and metrics

@app.get("/")
def root():
    return {"app": "carebook-api", "version": config.VERSION}


@app.get("/healthz")
def healthz():
    """Liveness: the process is up. Never check dependencies here."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    """Readiness: can this instance take bookings? Redis isn't required: the outbox is the real queue."""
    try:
        store.ping()
    except Exception as exc:
        emit("error", event="store_unavailable", error=type(exc).__name__)
        raise HTTPException(status_code=503, detail="store unavailable")
    return {"status": "ready"}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


# ---------------------------------------------------------------- clinics and slots

@app.get("/clinics")
def clinics():
    return store.clinics()


@app.get("/clinicians")
def clinicians(clinic_id: Optional[int] = None):
    return store.clinicians(clinic_id)


def clinician_or_404(clinician_id):
    found = store.clinician(clinician_id)
    if not found:
        raise HTTPException(status_code=404, detail="unknown clinician")
    return found


@app.get("/slots")
def slots(clinician_id: int, day: date = Query(..., description="The clinic's local date")):
    """Free slots on the clinic's local date, in UTC. The web page shows them in the clinic's time zone."""
    clinician = clinician_or_404(clinician_id)
    if day > date.today() + timedelta(days=config.BOOKING_HORIZON_DAYS):
        return []
    start, end = local_day_bounds(day, clinician.timezone)
    taken = store.booked(clinician_id, start, end)
    now = datetime.now(timezone.utc)
    return [s.isoformat() for s in all_slots(clinician, day) if s > now and s not in taken]


# ---------------------------------------------------------------- patients: book and manage

class BookingIn(BaseModel):
    clinician_id: int
    slot: datetime
    patient_name: str = Field(min_length=2, max_length=100)
    patient_email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)

    @field_validator("patient_name")
    @classmethod
    def plain_name(cls, value):
        # The name goes into emails and the staff list: no line breaks or other control characters.
        if any(unicodedata.category(ch).startswith("C") for ch in value):
            raise ValueError("enter your name as plain text")
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("enter your name")
        return value

    @field_validator("patient_email")
    @classmethod
    def normal_email(cls, value):
        return value.strip().lower()


class RescheduleIn(BaseModel):
    slot: datetime


def public_view(row, with_token=False):
    """What the patient sees. The email address never leaves the system."""
    clinician = store.clinician(row["clinician_id"])
    view = {
        "id": row["id"], "clinician_id": row["clinician_id"], "slot": row["slot"].isoformat(),
        "timezone": clinician.timezone if clinician else "UTC", "patient_name": row["patient_name"],
        "confirmation_sent": bool(row.get("confirmation_sent_at")), "reminder_sent": bool(row.get("reminder_sent_at")),
    }
    if with_token:
        # Shown once, and in the confirmation email. Whoever holds it can manage the booking.
        view["manage_token"] = security.manage_token(store.app_secret(), row["id"])
    return view


def checked_slot(clinician, slot: datetime):
    if slot.tzinfo is None:
        raise HTTPException(status_code=422, detail="slot needs a timezone")
    slot = slot.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if slot <= now or slot > now + timedelta(days=config.BOOKING_HORIZON_DAYS) or not is_valid_slot(clinician, slot):
        raise HTTPException(status_code=422, detail="slot is not available")
    return slot


@app.post("/appointments", status_code=201)
def book(booking: BookingIn, request: Request, response: Response,
         idempotency_key: Optional[str] = Header(None, max_length=100)):
    """Book a slot. Send an Idempotency-Key header, and a retried request returns the same booking."""
    if random.random() < config.FAIL_RATE:
        BOOKINGS.labels("failed").inc()
        raise HTTPException(status_code=500, detail="injected failure")
    clinician = clinician_or_404(booking.clinician_id)
    slot = checked_slot(clinician, booking.slot)
    row = {"id": new_id(), "clinician_id": booking.clinician_id, "slot": slot,
           "patient_name": booking.patient_name, "patient_email": booking.patient_email.lower()}
    payload = {k: row[k] for k in ("clinician_id", "slot", "patient_name", "patient_email")}
    try:
        store.create(row, idempotency_key, request_hash(payload), current_traceparent(), request.state.request_id)
    except IdempotentReplay as replay:
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
        return public_view(replay.row, with_token=True)
    except IdempotencyConflict:
        raise HTTPException(status_code=422, detail="Idempotency-Key was already used for a different booking")
    except SlotTaken:
        BOOKINGS.labels("conflict").inc()
        raise HTTPException(status_code=409, detail="slot already booked")
    except Exception:
        BOOKINGS.labels("failed").inc()
        raise
    BOOKINGS.labels("booked").inc()
    queue.wake(row["id"])
    return public_view(row, with_token=True)


def managed_appointment(appointment_id: uuid.UUID, x_manage_token: Optional[str] = Header(None)):
    """The booking, if the manage token is right. A wrong token looks the same as no booking."""
    row = store.get(str(appointment_id))
    if not row or not security.verify_manage_token(store.app_secret(), row["id"], x_manage_token or ""):
        raise HTTPException(status_code=404, detail="not found")
    return row


def upcoming_appointment(row=Depends(managed_appointment)):
    """Patients can change or cancel a booking only before it starts."""
    if row["slot"] <= datetime.now(timezone.utc):
        raise HTTPException(status_code=409, detail="this appointment has already started")
    return row


@app.get("/appointments/{appointment_id}")
def get_appointment(row=Depends(managed_appointment)):
    return public_view(row)


@app.patch("/appointments/{appointment_id}")
def reschedule(change: RescheduleIn, request: Request, row=Depends(upcoming_appointment)):
    clinician = clinician_or_404(row["clinician_id"])
    slot = checked_slot(clinician, change.slot)
    try:
        updated = store.reschedule(row["id"], slot, current_traceparent(), request.state.request_id)
    except SlotTaken:
        raise HTTPException(status_code=409, detail="slot already booked")
    if not updated:
        raise HTTPException(status_code=404, detail="not found")
    queue.wake(row["id"])
    return public_view(updated)


@app.delete("/appointments/{appointment_id}", status_code=204)
def cancel(row=Depends(upcoming_appointment)):
    """Cancelling erases the patient's data rather than flagging it."""
    store.delete(row["id"])


# ---------------------------------------------------------------- staff: sessions and roles

class LoginIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(min_length=1, max_length=200)


def secure_cookie(request: Request):
    if config.COOKIE_SECURE in ("true", "false"):
        return config.COOKIE_SECURE == "true"
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


@app.post("/auth/login")
def login(credentials: LoginIn, request: Request, response: Response):
    staff = store.staff_by_email(credentials.email.strip().lower())
    # Always check a hash, so a wrong email takes as long as a wrong password.
    valid = security.verify_password(credentials.password, staff["password_hash"] if staff else security.DUMMY_HASH)
    locked = bool(staff and staff["locked_until"] and staff["locked_until"] > datetime.now(timezone.utc))
    if not staff or not valid or locked or not staff["active"]:
        # Every refusal looks the same, so the answer never reveals whether an account exists,
        # is disabled or is locked. The reason goes to the log, without the email address.
        reason = "unknown" if not staff else "locked" if locked else "disabled" if not staff["active"] else "password"
        if reason == "password" and store.login_failed(staff["id"], config.LOGIN_MAX_FAILURES, config.LOGIN_LOCK_MINUTES):
            reason = "locked_now"
            store.audit(staff["id"], "account_locked", {"minutes": config.LOGIN_LOCK_MINUTES}, request.state.request_id)
        LOGINS.labels("failed").inc()
        emit("warning", event="login_failed", reason=reason, request_id=request.state.request_id)
        raise HTTPException(status_code=401, detail="wrong email or password")
    LOGINS.labels("ok").inc()
    store.touch_login(staff["id"])
    store.audit(staff["id"], "login", {}, request.state.request_id)
    token = security.issue_session(store.app_secret(), staff, config.STAFF_SESSION_HOURS)
    response.set_cookie(STAFF_COOKIE, token, max_age=int(config.STAFF_SESSION_HOURS * 3600), httponly=True,
                        samesite="strict", secure=secure_cookie(request), path="/")
    return {"name": staff["name"], "role": staff["role"], "token": token}


def session_staff(request: Request, authorization: Optional[str]):
    """The signed-in staff member, or None. The account is read on every request, so disabling it,
    a new password, a role change or signing out takes effect at once, not when the token expires."""
    token = request.cookies.get(STAFF_COOKIE)
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:]
    claims = security.read_session(store.app_secret(), token or "")
    if not claims:
        return None
    staff = store.staff_by_id(int(claims["sub"]))
    issued_ms = claims.get("iat_ms", claims["iat"] * 1000)
    if not staff or not staff["active"] or issued_ms < int(staff["sessions_valid_after"].timestamp() * 1000):
        return None
    return {"id": staff["id"], "role": staff["role"], "clinician_id": staff["clinician_id"], "name": staff["name"]}


@app.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, authorization: Optional[str] = Header(None)):
    """Signs this account out everywhere: every session token issued so far stops working."""
    staff = session_staff(request, authorization)
    if staff:
        store.end_sessions(staff["id"])
        store.audit(staff["id"], "logout", {}, request.state.request_id)
    response.delete_cookie(STAFF_COOKIE, path="/")


def current_staff(request: Request, authorization: Optional[str] = Header(None)):
    staff = session_staff(request, authorization)
    if not staff:
        raise HTTPException(status_code=401, detail="log in first")
    return staff


def require(*roles):
    def check(staff=Depends(current_staff)):
        if staff["role"] not in roles:
            raise HTTPException(status_code=403, detail="your role can't do that")
        return staff
    return check


@app.get("/auth/me")
def me(staff=Depends(current_staff)):
    return staff


@app.get("/staff/appointments")
def staff_appointments(request: Request, day: date, clinic_id: Optional[int] = None,
                       staff=Depends(require("admin", "receptionist", "clinician"))):
    """The day's appointments, with patient details. Clinicians see only their own. Every view is audited."""
    clinics = {c["id"]: c for c in store.clinics()}
    if clinic_id is not None and clinic_id not in clinics:
        raise HTTPException(status_code=404, detail="unknown clinic")
    if not clinics:
        return []
    tz = clinics.get(clinic_id, next(iter(clinics.values())))["timezone"]
    start, end = local_day_bounds(day, tz)
    clinician_id = staff["clinician_id"] if staff["role"] == "clinician" else None
    with span("staff.list_appointments", role=staff["role"]):
        rows = store.staff_appointments(start, end, clinic_id, clinician_id)
    store.audit(staff["id"], "view_appointments",
                {"day": day.isoformat(), "clinic_id": clinic_id, "count": len(rows)}, request.state.request_id)
    return [{
        "id": r["id"], "slot": r["slot"].isoformat(), "clinician_id": r["clinician_id"], "clinician": r["clinician_name"],
        "clinic_id": r["clinic_id"], "patient_name": r["patient_name"],
        # Clinicians need to know who's coming; only front-desk roles need contact details.
        "patient_email": r["patient_email"] if staff["role"] in ("admin", "receptionist") else None,
        "confirmation_sent": bool(r.get("confirmation_sent_at")), "reminder_sent": bool(r.get("reminder_sent_at")),
    } for r in rows]


@app.delete("/staff/appointments/{appointment_id}", status_code=204)
def staff_cancel(appointment_id: uuid.UUID, request: Request, staff=Depends(require("admin", "receptionist"))):
    if not store.delete(str(appointment_id)):
        raise HTTPException(status_code=404, detail="not found")
    store.audit(staff["id"], "cancel_appointment", {}, request.state.request_id)


@app.get("/staff/outbox")
def staff_outbox(status: str = Query("dead", pattern="^(pending|sent|dead)$"),
                 staff=Depends(require("admin", "receptionist"))):
    """Emails by status. Dead ones failed every retry and need a person to look at them."""
    return [{**o, "created_at": o["created_at"].isoformat()} for o in store.outbox_list(status, 100)]


@app.post("/staff/outbox/{outbox_id}/retry", status_code=204)
def staff_outbox_retry(outbox_id: int, request: Request, staff=Depends(require("admin", "receptionist"))):
    if not store.outbox_retry(outbox_id):
        raise HTTPException(status_code=404, detail="no failed email with that id")
    store.audit(staff["id"], "retry_email", {"outbox_id": outbox_id}, request.state.request_id)
    queue.wake("retry")


@app.get("/staff/audit")
def staff_audit(staff=Depends(require("admin"))):
    return [{**e, "at": e["at"].isoformat()} for e in store.audit_entries(100)]
