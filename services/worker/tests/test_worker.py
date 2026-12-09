"""Worker unit tests: the parts that must be exactly right without a database."""
import base64
import hashlib
import hmac
from datetime import datetime, timezone

import worker


def job(kind="confirmation"):
    return {"kind": kind, "appointment_id": "0b9a2f9e-0000-4000-8000-000000000001", "name": "Test Patient",
            "email": "patient@example.com", "slot": datetime(2031, 3, 3, 9, 30, tzinfo=timezone.utc),
            "clinician": "Dr. Ada Okafor", "clinic": "Carebook Lagos", "timezone": "Africa/Lagos",
            "address": "12 Marina Road, Lagos Island, Lagos"}


def test_manage_token_matches_the_api():
    # The same algorithm as services/api/app/security.py. If one changes, links in emails break.
    key = hmac.new(b"s3cret", b"manage-link", hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(hmac.new(key, b"abc", hashlib.sha256).digest()).rstrip(b"=").decode()
    assert worker.manage_token("s3cret", "abc") == f"abc.{sig}"


def test_email_shows_the_local_time_and_a_private_link():
    body = worker.compose(job(), "s3cret").get_content()
    assert "Monday 03 March 2031 at 10:30 (Africa/Lagos)" in body
    assert f"/manage#token={worker.manage_token('s3cret', job()['appointment_id'])}" in body


def test_each_kind_has_its_own_subject():
    subjects = {worker.compose(job(k), "s")["Subject"] for k in ("confirmation", "reminder", "rescheduled")}
    assert len(subjects) == 3


def test_backoff_grows_and_is_capped():
    assert worker.backoff_seconds(1) < worker.backoff_seconds(2) < worker.backoff_seconds(3)
    assert worker.backoff_seconds(50) == 3600


def test_email_has_a_date_and_a_stable_message_id():
    first = worker.compose({**job(), "outbox_id": 42}, "s")
    again = worker.compose({**job(), "outbox_id": 42}, "s")
    assert first["Date"] and first["Message-ID"] == again["Message-ID"] == "<carebook-outbox-42@carebook.example>"


def test_a_job_that_cannot_be_written_goes_straight_to_dead_letter():
    class Conn:
        def __init__(self):
            self.statements = []

        def execute(self, sql, params=()):
            self.statements.append((sql, params))

    conn = Conn()
    broken = {**job(), "timezone": "Not/AZone", "outbox_id": 7, "attempts": 1, "traceparent": None, "request_id": "r"}
    worker.send(conn, broken, "s")
    sql, params = conn.statements[-1]
    assert "status = 'dead'" in sql and params[1] == 7
