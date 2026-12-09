"""Operator commands, run inside the API container.

    python -m app.cli migrate                                   bring the database schema up to date
    python -m app.cli create-staff EMAIL ROLE "NAME" [CLINICIAN_ID]
    python -m app.cli disable-staff EMAIL                       sign them out everywhere and block sign-in
    python -m app.cli enable-staff EMAIL

create-staff reads the password from the STAFF_PASSWORD environment variable, or asks for it,
so it never appears in your shell history. Running it again for the same email sets a new
password, which signs that person out everywhere and clears any lock from wrong passwords.
"""
import getpass
import os
import sys

from . import config, security
from .store import make_store, migrate


def main(argv):
    if argv[:1] == ["migrate"]:
        if not config.DATABASE_URL:
            sys.exit("DATABASE_URL isn't set: the in-memory store has no schema to migrate")
        migrate(config.DATABASE_URL)
        print("Database schema is up to date")
        return
    if argv[:1] == ["create-staff"] and len(argv) in (4, 5):
        email, role, name = argv[1].strip().lower(), argv[2], argv[3]
        clinician_id = int(argv[4]) if len(argv) == 5 else None
        if role not in security.ROLES:
            sys.exit(f"Role must be one of: {', '.join(security.ROLES)}")
        if role == "clinician" and clinician_id is None:
            sys.exit("A clinician account needs the clinician's ID")
        password = os.getenv("STAFF_PASSWORD") or getpass.getpass("Password: ")
        if len(password) < 12:
            sys.exit("Use a password of at least 12 characters")
        staff_id = make_store().create_staff(email, name, role, clinician_id, security.hash_password(password))
        print(f"Staff account {staff_id} ready: {email} ({role})")
        return
    if argv[:1] in (["disable-staff"], ["enable-staff"]) and len(argv) == 2:
        email, active = argv[1].strip().lower(), argv[0] == "enable-staff"
        if not make_store().set_staff_active(email, active):
            sys.exit(f"No staff account for {email}")
        print(f"Staff account {email} {'enabled' if active else 'disabled, and signed out everywhere'}")
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
