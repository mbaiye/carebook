"""Manage-link tokens, staff passwords and staff sessions.

Patients never log in: their booking email carries a signed link. Staff log in with a password,
hashed with scrypt, and get a short-lived session token. Keys are derived from one app secret, so
each purpose has its own key and a token for one can't be used for another.
"""
import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt

ROLES = ("admin", "receptionist", "clinician")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def derive_key(app_secret: str, purpose: str) -> bytes:
    return hmac.new(app_secret.encode(), purpose.encode(), hashlib.sha256).digest()


# ---- Manage links (the worker computes the same token: keep worker.py in step) ----

def manage_token(app_secret: str, appointment_id: str) -> str:
    signature = hmac.new(derive_key(app_secret, "manage-link"), appointment_id.encode(), hashlib.sha256).digest()
    return f"{appointment_id}.{_b64(signature)}"


def verify_manage_token(app_secret: str, appointment_id: str, token: str) -> bool:
    if not token:
        return False
    return hmac.compare_digest(manage_token(app_secret, appointment_id), token)


# ---- Staff passwords ----

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
        candidate = hashlib.scrypt(password.encode(), salt=pad(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(candidate, pad(digest))
    except (ValueError, TypeError):
        return False


# A real hash to compare against when the email is unknown, so login takes the same time either way.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


# ---- Staff sessions ----

def issue_session(app_secret: str, staff: dict, hours: float) -> str:
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(staff["id"]), "role": staff["role"], "clinician_id": staff.get("clinician_id"),
        "name": staff["name"], "iat": now, "exp": now + timedelta(hours=hours), "iss": "carebook",
        # iat counts whole seconds; this is exact, so a sign-out ends sessions from the same second too.
        "iat_ms": int(now.timestamp() * 1000),
    }
    return jwt.encode(claims, derive_key(app_secret, "staff-session"), algorithm="HS256")


def read_session(app_secret: str, token: str):
    try:
        return jwt.decode(token, derive_key(app_secret, "staff-session"), algorithms=["HS256"], issuer="carebook")
    except jwt.PyJWTError:
        return None
