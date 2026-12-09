"""Clinics, clinicians, working hours and slots.

Times are stored in UTC and shown in each clinic's own time zone. A slot is valid only if it
falls inside the clinician's working hours, on the clinic's local date.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

# Sample clinics for local development and tests. In Postgres, migration 0002 inserts the same rows;
# the database is then the source of truth, and the clinic's own details replace them before launch.
CLINICS = [
    {"id": 1, "name": "Carebook Lagos", "timezone": "Africa/Lagos", "slot_minutes": 30,
     "address": "12 Marina Road, Lagos Island, Lagos"},
    {"id": 2, "name": "Carebook London", "timezone": "Europe/London", "slot_minutes": 30,
     "address": "40 Bloomsbury Way, London"},
]
CLINICIANS = [
    {"id": 1, "clinic_id": 1, "name": "Dr. Ada Okafor", "specialty": "General practice"},
    {"id": 2, "clinic_id": 1, "name": "Dr. Tunde Bello", "specialty": "Paediatrics"},
    {"id": 3, "clinic_id": 1, "name": "Dr. Maria Santos", "specialty": "Dermatology"},
    {"id": 4, "clinic_id": 2, "name": "Dr. James Carter", "specialty": "General practice"},
    {"id": 5, "clinic_id": 2, "name": "Dr. Priya Shah", "specialty": "Cardiology"},
]
# (clinician_id, weekday, start, end). Weekday 0 is Monday. Lagos is an urgent-care clinic open every day.
WORKING_HOURS = [(c, d, time(8), time(18)) for c in (1, 2, 3) for d in range(7)] + [
    (c, d, time(9), time(17)) for c in (4, 5) for d in range(5)
]


@dataclass(frozen=True)
class Clinician:
    id: int
    clinic_id: int
    name: str
    specialty: str
    timezone: str
    slot_minutes: int
    hours: tuple  # ((weekday, start, end), ...)


def local_day_bounds(day: date, tz: str):
    """The UTC start and end of a clinic's local calendar day."""
    zone = ZoneInfo(tz)
    start = datetime.combine(day, time(0), zone)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def all_slots(clinician: Clinician, day: date):
    """Every slot on the clinic's local date, in UTC, whether booked or not."""
    zone = ZoneInfo(clinician.timezone)
    step = timedelta(minutes=clinician.slot_minutes)
    slots = []
    for weekday, start, end in clinician.hours:
        if weekday != day.weekday():
            continue
        current = datetime.combine(day, start, zone)
        finish = datetime.combine(day, end, zone)
        while current + step <= finish:
            slots.append(current.astimezone(timezone.utc))
            current += step
    return sorted(slots)


def is_valid_slot(clinician: Clinician, slot: datetime) -> bool:
    local_day = slot.astimezone(ZoneInfo(clinician.timezone)).date()
    return slot.astimezone(timezone.utc) in all_slots(clinician, local_day)
