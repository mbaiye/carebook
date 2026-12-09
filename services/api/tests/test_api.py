"""API tests. They run against the in-memory store by default, and against PostgreSQL when
DATABASE_URL is set, as CI does: the same tests prove both stores behave the same way."""
import random
import uuid
from datetime import date, datetime, time, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app, store
from app.security import hash_password

client = TestClient(app)
# A random day within the booking horizon, so repeated runs against the same database rarely collide.
DAY = date.today() + timedelta(days=random.randint(30, 330))
LAGOS = timezone(timedelta(hours=1))  # Africa/Lagos has no daylight saving


def at(hour, minute=0, day=DAY):
    """A slot at a local Lagos time, as a UTC ISO string."""
    return datetime.combine(day, time(hour, minute), LAGOS).astimezone(timezone.utc).isoformat()


def booking(hour=10, clinician=1, minute=0, email="patient@example.com"):
    return {"clinician_id": clinician, "slot": at(hour, minute), "patient_name": "Test Patient", "patient_email": email}


def book(**kwargs):
    response = client.post("/appointments", json=booking(**kwargs))
    assert response.status_code == 201, response.text
    return response.json()


def manage(appointment):
    return {"X-Manage-Token": appointment["manage_token"]}


@pytest.fixture(scope="module")
def staff_tokens():
    password = "a-long-test-password"
    suffix = uuid.uuid4().hex[:8]
    accounts = {"admin": (None,), "receptionist": (None,), "clinician": (2,)}
    tokens = {}
    for role, (clinician_id,) in accounts.items():
        email = f"{role}-{suffix}@carebook.example"
        store.create_staff(email, f"Test {role}", role, clinician_id, hash_password(password))
        response = client.post("/auth/login", json={"email": email, "password": password})
        assert response.status_code == 200
        tokens[role] = {"Authorization": f"Bearer {response.json()['token']}"}
    client.cookies.clear()
    return tokens


# ---- health

def test_health_and_ready():
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200


def test_metrics_exposed():
    client.get("/healthz")
    text = client.get("/metrics").text
    assert "http_requests_total" in text and "bookings_total" in text


# ---- clinics and slots

def test_clinics_and_clinicians():
    assert {c["name"] for c in client.get("/clinics").json()} >= {"Carebook Lagos", "Carebook London"}
    london = client.get("/clinicians", params={"clinic_id": 2}).json()
    assert london and all(c["clinic_id"] == 2 for c in london)


def test_slots_follow_the_clinic_time_zone():
    slots = client.get("/slots", params={"clinician_id": 1, "day": DAY.isoformat()}).json()
    assert at(8) in slots and at(17, 30) in slots  # Lagos opens 08:00 to 18:00 local time
    assert at(7, 30) not in slots and at(18) not in slots


def test_london_is_closed_at_weekends():
    saturday = DAY + timedelta(days=(5 - DAY.weekday()) % 7)
    assert client.get("/slots", params={"clinician_id": 4, "day": saturday.isoformat()}).json() == []


def test_booked_slot_leaves_the_list():
    book(hour=13, clinician=2)
    slots = client.get("/slots", params={"clinician_id": 2, "day": DAY.isoformat()}).json()
    assert at(13) not in slots and at(14) in slots


# ---- booking rules

def test_book_then_read_then_cancel_with_the_manage_token():
    created = book(hour=11)
    assert client.get(f"/appointments/{created['id']}", headers=manage(created)).status_code == 200
    assert client.delete(f"/appointments/{created['id']}", headers=manage(created)).status_code == 204
    assert client.get(f"/appointments/{created['id']}", headers=manage(created)).status_code == 404


def test_the_id_alone_is_not_enough():
    created = book(hour=11, minute=30)
    assert client.get(f"/appointments/{created['id']}").status_code == 404
    assert client.delete(f"/appointments/{created['id']}", headers={"X-Manage-Token": "forged"}).status_code == 404
    other = book(hour=12, minute=30)
    assert client.get(f"/appointments/{created['id']}", headers=manage(other)).status_code == 404


def test_slot_cannot_be_double_booked():
    book(hour=12)
    assert client.post("/appointments", json=booking(hour=12)).status_code == 409


def test_past_out_of_hours_and_off_grid_slots_are_rejected():
    assert client.post("/appointments", json=booking(hour=5)).status_code == 422
    assert client.post("/appointments", json=booking(hour=10, minute=15)).status_code == 422
    past = booking()
    past["slot"] = "2020-01-01T10:00:00+00:00"
    assert client.post("/appointments", json=past).status_code == 422


def test_bad_email_is_rejected():
    assert client.post("/appointments", json=booking(hour=14, email="not-an-email")).status_code == 422


def test_email_is_never_returned_and_token_only_once():
    created = book(hour=15)
    assert "patient_email" not in created and created["manage_token"]
    read = client.get(f"/appointments/{created['id']}", headers=manage(created)).json()
    assert "patient_email" not in read and "manage_token" not in read


def test_new_booking_reports_email_status():
    created = book(hour=9, clinician=3)
    assert created["confirmation_sent"] is False and created["reminder_sent"] is False


# ---- reliability

def test_retried_booking_with_the_same_key_returns_the_same_booking():
    key = {"Idempotency-Key": uuid.uuid4().hex}
    first = client.post("/appointments", json=booking(hour=16), headers=key)
    again = client.post("/appointments", json=booking(hour=16), headers=key)
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"] and again.headers["Idempotent-Replayed"] == "true"


def test_reusing_a_key_for_a_different_booking_is_refused():
    key = {"Idempotency-Key": uuid.uuid4().hex}
    assert client.post("/appointments", json=booking(hour=16, minute=30), headers=key).status_code == 201
    assert client.post("/appointments", json=booking(hour=17), headers=key).status_code == 422


def test_booking_queues_its_confirmation_in_the_outbox(staff_tokens):
    created = book(hour=8, clinician=3)
    pending = client.get("/staff/outbox", params={"status": "pending"}, headers=staff_tokens["receptionist"]).json()
    assert any(o["appointment_id"] == created["id"] and o["kind"] == "confirmation" for o in pending)


def test_reschedule_moves_the_booking_and_frees_the_old_slot():
    created = book(hour=10, clinician=2)
    moved = client.patch(f"/appointments/{created['id']}", json={"slot": at(10, 30)}, headers=manage(created))
    assert moved.status_code == 200 and moved.json()["slot"] == at(10, 30)
    slots = client.get("/slots", params={"clinician_id": 2, "day": DAY.isoformat()}).json()
    assert at(10) in slots and at(10, 30) not in slots
    book(hour=11, clinician=2)
    taken = client.patch(f"/appointments/{created['id']}", json={"slot": at(11)}, headers=manage(created))
    assert taken.status_code == 409


# ---- staff

def test_staff_need_to_log_in():
    assert client.get("/staff/appointments", params={"day": DAY.isoformat()}).status_code == 401
    assert client.post("/auth/login", json={"email": "nobody@carebook.example", "password": "x"}).status_code == 401


def test_receptionist_sees_patients_and_every_view_is_audited(staff_tokens):
    book(hour=14, minute=30, clinician=1, email="front-desk@example.com")
    rows = client.get("/staff/appointments", params={"day": DAY.isoformat(), "clinic_id": 1},
                      headers=staff_tokens["receptionist"]).json()
    assert any(r["patient_email"] == "front-desk@example.com" for r in rows)
    audit = client.get("/staff/audit", headers=staff_tokens["admin"]).json()
    assert any(e["action"] == "view_appointments" for e in audit)


def test_clinician_sees_only_their_own_patients_without_contact_details(staff_tokens):
    book(hour=15, minute=30, clinician=2)
    book(hour=15, minute=30, clinician=1)
    rows = client.get("/staff/appointments", params={"day": DAY.isoformat(), "clinic_id": 1},
                      headers=staff_tokens["clinician"]).json()
    assert rows and all(r["clinician_id"] == 2 and r["patient_email"] is None for r in rows)


def test_roles_are_enforced(staff_tokens):
    assert client.get("/staff/audit", headers=staff_tokens["receptionist"]).status_code == 403
    assert client.get("/staff/outbox", headers=staff_tokens["clinician"]).status_code == 403


def test_staff_can_cancel(staff_tokens):
    created = book(hour=17, clinician=3)
    assert client.delete(f"/staff/appointments/{created['id']}", headers=staff_tokens["receptionist"]).status_code == 204
    assert client.get(f"/appointments/{created['id']}", headers=manage(created)).status_code == 404


# ---- data protection

def test_logs_never_contain_personal_data(caplog):
    with caplog.at_level("INFO"):
        created = book(hour=17, minute=30, clinician=1)
        client.get(f"/appointments/{created['id']}", headers=manage(created))
    app_logs = " ".join(r.getMessage() for r in caplog.records if r.name == "carebook.api")
    assert "/appointments" in app_logs
    for secret in ("Test Patient", "patient@example.com", created["id"], created["manage_token"]):
        assert secret not in app_logs


# ---- staff accounts

def new_staff(role="receptionist", clinician_id=None, password="a-long-test-password"):
    email = f"{role}-{uuid.uuid4().hex[:8]}@carebook.example"
    store.create_staff(email, f"Test {role}", role, clinician_id, hash_password(password))
    return email, password


def sign_in(email, password):
    response = client.post("/auth/login", json={"email": email, "password": password})
    client.cookies.clear()
    return response


def test_logout_ends_every_session():
    email, password = new_staff()
    first = {"Authorization": f"Bearer {sign_in(email, password).json()['token']}"}
    second = {"Authorization": f"Bearer {sign_in(email, password).json()['token']}"}
    assert client.get("/auth/me", headers=first).status_code == 200
    client.post("/auth/logout", headers=first)
    assert client.get("/auth/me", headers=first).status_code == 401
    assert client.get("/auth/me", headers=second).status_code == 401


def test_new_password_and_disabling_end_sessions():
    email, password = new_staff()
    token = {"Authorization": f"Bearer {sign_in(email, password).json()['token']}"}
    store.create_staff(email, "Test receptionist", "receptionist", None, hash_password("another-long-password"))
    assert client.get("/auth/me", headers=token).status_code == 401
    assert sign_in(email, password).status_code == 401
    token = {"Authorization": f"Bearer {sign_in(email, 'another-long-password').json()['token']}"}
    assert store.set_staff_active(email, False)
    assert client.get("/auth/me", headers=token).status_code == 401
    assert sign_in(email, "another-long-password").status_code == 401
    store.set_staff_active(email, True)
    assert sign_in(email, "another-long-password").status_code == 200


def test_a_role_change_applies_at_once():
    email, password = new_staff("admin")
    token = {"Authorization": f"Bearer {sign_in(email, password).json()['token']}"}
    assert client.get("/staff/audit", headers=token).status_code == 200
    staff = store.staff_by_email(email)
    if hasattr(store, "staff") and isinstance(store.staff, dict):
        store.staff[staff["id"]]["role"] = "receptionist"
    else:
        with store._conn() as conn:
            conn.execute("UPDATE staff_users SET role = 'receptionist' WHERE id = %s", (staff["id"],))
    assert client.get("/staff/audit", headers=token).status_code == 403


def test_repeated_wrong_passwords_lock_the_account(monkeypatch):
    monkeypatch.setattr(config, "LOGIN_MAX_FAILURES", 3)
    email, password = new_staff()
    for _ in range(3):
        assert sign_in(email, "wrong-password").status_code == 401
    # Locked: even the right password is refused, with the same answer as a wrong one.
    refused = sign_in(email, password)
    assert refused.status_code == 401 and refused.json()["detail"] == "wrong email or password"
    # A new password from an administrator clears the lock.
    store.create_staff(email, "Test receptionist", "receptionist", None, hash_password(password))
    assert sign_in(email, password).status_code == 200


def test_unknown_clinic_is_404(staff_tokens):
    response = client.get("/staff/appointments", params={"day": DAY.isoformat(), "clinic_id": 999},
                          headers=staff_tokens["receptionist"])
    assert response.status_code == 404


# ---- input rules

def test_names_are_plain_text():
    bad = booking(hour=13, minute=30, clinician=3)
    bad["patient_name"] = "Mallory\r\nBcc: everyone@example.com"
    assert client.post("/appointments", json=bad).status_code == 422
    spaced = booking(hour=13, minute=30, clinician=3)
    spaced["patient_name"] = "  Ada   Lovelace "
    assert client.post("/appointments", json=spaced).json()["patient_name"] == "Ada Lovelace"


def test_bookings_beyond_the_horizon_are_refused():
    far = date.today() + timedelta(days=config.BOOKING_HORIZON_DAYS + 7)
    assert client.get("/slots", params={"clinician_id": 1, "day": far.isoformat()}).json() == []
    late = booking()
    late["slot"] = at(10, day=far)
    assert client.post("/appointments", json=late).status_code == 422


def test_a_past_appointment_cannot_be_changed():
    created = book(hour=16, clinician=3)
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    if hasattr(store, "rows"):
        store.rows[created["id"]]["slot"] = past
    else:
        with store._conn() as conn:
            conn.execute("UPDATE appointments SET slot = %s WHERE id = %s", (past, created["id"]))
    assert client.delete(f"/appointments/{created['id']}", headers=manage(created)).status_code == 409
    assert client.get(f"/appointments/{created['id']}", headers=manage(created)).status_code == 200


def test_unexpected_errors_hide_their_details(monkeypatch, caplog):
    def broken(*_):
        raise RuntimeError("Key (patient_email)=(secret@example.com) already exists")
    monkeypatch.setattr(store, "booked", broken)
    quiet = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level("INFO"):
        response = quiet.get("/slots", params={"clinician_id": 1, "day": DAY.isoformat()})
    assert response.status_code == 500 and response.json() == {"detail": "internal error"}
    assert "secret@example.com" not in " ".join(r.getMessage() for r in caplog.records)
