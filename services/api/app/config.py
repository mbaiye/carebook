"""Settings, read once from the environment. The same image runs everywhere; only these change.

A setting that can't be read stops the API at start-up, with the setting's name in the error, rather
than letting it run with a value nobody chose.
"""
import os


def _float(name, default):
    return float(os.getenv(name, default))


def _int(name, default):
    return int(os.getenv(name, default))


def _choice(name, default, choices):
    value = os.getenv(name, default).strip().lower()
    if value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}, not {value!r}")
    return value


VERSION = os.getenv("APP_VERSION", "dev")
# development or production. Production refuses to start without a database and an APP_SECRET.
APP_ENV = _choice("APP_ENV", "development", ("development", "production"))
DATABASE_URL = os.getenv("DATABASE_URL", "")
REDIS_URL = os.getenv("REDIS_URL", "")
# Signs manage links and staff sessions. If unset, a random secret is generated once and kept
# in the database, so every replica and the worker agree. Teams with a secrets manager set it.
APP_SECRET = os.getenv("APP_SECRET", "")
# Fault injection for resilience testing: the share of bookings that fail on purpose, from 0 to 1.
FAIL_RATE = _float("FAIL_RATE", "0")
if not 0 <= FAIL_RATE <= 1:
    raise ValueError(f"FAIL_RATE must be between 0 and 1, not {FAIL_RATE}")
STAFF_SESSION_HOURS = _float("STAFF_SESSION_HOURS", "8")
# After this many wrong passwords in a row, the account is locked for LOGIN_LOCK_MINUTES.
LOGIN_MAX_FAILURES = _int("LOGIN_MAX_FAILURES", "10")
LOGIN_LOCK_MINUTES = _int("LOGIN_LOCK_MINUTES", "15")
# How far ahead patients can book.
BOOKING_HORIZON_DAYS = _int("BOOKING_HORIZON_DAYS", "365")
# Behind HTTPS, staff cookies are only sent over HTTPS.
COOKIE_SECURE = _choice("COOKIE_SECURE", "auto", ("auto", "true", "false"))
OTEL_ENDPOINT = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

if APP_ENV == "production":
    missing = [name for name, value in (("DATABASE_URL", DATABASE_URL), ("APP_SECRET", APP_SECRET)) if not value]
    if missing:
        raise RuntimeError(f"APP_ENV=production needs {' and '.join(missing)} set. Without a database, data is "
                           "lost on restart; without APP_SECRET, a secret is kept in the database it protects")
    if len(APP_SECRET) < 32:
        raise RuntimeError("APP_SECRET must be at least 32 characters in production")
