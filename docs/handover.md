# Carebook: developer handover

From the Carebook development team to the platform team. This is everything we know about how the app runs. Each service has a `Dockerfile` we wrote so it runs in Docker on our laptops; we're not container specialists, so please review them before anything goes to production. We've never run the whole system together or deployed it: that's your job. Ask us if something here is unclear.

## What it is

A clinic booking system. Patients book and manage appointments at two clinics in different time zones. Staff sign in to see the day's list. The system sends confirmation, reschedule and reminder emails. Development and tests use sample clinics and made-up patients, never real ones.

## How a request flows

```text
browser ──> gateway (Nginx) ──/api/*──> api (FastAPI) ──> PostgreSQL
                    └────────/*───────> web (Next.js)
                                   worker (Python) ──> PostgreSQL, SMTP
                                         ↑
                                       Redis (wake-up signal only)
```

The browser only ever talks to the gateway. The web app calls the API through the gateway at `/api/...`, so it needs no API address of its own.

## The four services

| | `services/api` | `services/worker` | `services/web` | `services/gateway` |
| --- | --- | --- | --- | --- |
| **Does** | Clinics, slots, bookings, staff sessions, audit log | Sends emails from the outbox, with retries; schedules reminders; purges old records | Booking pages, manage page, staff page | Routing, rate limits, security headers, request IDs |
| **Language** | Python 3.13 | Python 3.13 | Node.js 24, Next.js 16 | Nginx 1.31 |
| **Install** | `pip install -r requirements.txt` | `pip install -r requirements.txt` | `npm ci` | (none) |
| **Build** | (none) | (none) | `npm run build` | (none) |
| **Start** | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | `python worker.py` | `node server.js`, from the build output (below) | Nginx with `nginx.conf` as its site config |
| **Listens on** | 8000 | 9100 (metrics only) | 3000 | 8080 |
| **Liveness** | `GET /healthz` | `GET /metrics` on 9100 | `GET /` | `GET /gateway-health` |
| **Readiness** | `GET /readyz`: 503 until the database answers | (none) | `GET /` | `GET /gateway-health` |
| **Metrics** | `GET /metrics` | `GET /metrics` on 9100 | (none) | (none) |
| **Files it needs at run time** | `app/`, `migrations/`, `alembic.ini` | `worker.py` | `.next/standalone/` and `.next/static/` (see below) | `nginx.conf` |
| **Tests** | `pytest` (in `services/api`) | `pytest tests` (in `services/worker`) | (none) | (none) |
| **Our Dockerfile** | `services/api/Dockerfile` | `services/worker/Dockerfile` | `services/web/Dockerfile` | `services/gateway/Dockerfile` |

### Notes per service

- **api.** Runs database migrations itself on first connection, under a lock, so several copies can start at once. Logs are JSON on stdout. It never writes to its own filesystem.
- **worker.** Finishes the email it's sending when it gets `SIGTERM`, then exits. Safe to run more than one copy. Logs are JSON on stdout.
- **web.** `next.config.mjs` sets `output: "standalone"`. After `npm run build`, everything the server needs is in `.next/standalone/` (including `server.js` and a trimmed `node_modules`), except the static assets in `.next/static/`, which must be copied to `.next/static/` next to `server.js`. Set `HOSTNAME=0.0.0.0` so it listens on every interface, and `NEXT_TELEMETRY_DISABLED=1`. Only the build needs npm and the full `node_modules`.
- **gateway.** `nginx.conf` is a complete site config, written by us with the security team. Don't change it without asking. It forwards to `http://api:8000` and `http://web:3000`, so those two names must resolve. It hides `/api/metrics` and `/api/docs` from the public.

## Dependencies

| Dependency | Version | Used by | Required? |
| --- | --- | --- | --- |
| PostgreSQL | 17 | api, worker | Yes. Database and user both called `carebook` |
| Redis | 8 | api, worker | No. Emails go out within about a second with it, and within `POLL_SECONDS` without it |
| An SMTP server | any | worker | Yes, to send email. In development, use Mailpit (SMTP on 1025, web inbox on 8025) |

## Settings (environment variables)

Everything is configured through environment variables. Nothing is read from files.

| Variable | Used by | Example | Secret? | Notes |
| --- | --- | --- | --- | --- |
| `DATABASE_URL` | api, worker | `postgresql://carebook:PASSWORD@db:5432/carebook` | **Yes** | With none set, the api keeps data in memory, with a local admin account: for development only |
| `REDIS_URL` | api, worker | `redis://redis:6379/0` | No | Optional |
| `APP_VERSION` | api | `dev` | No | Shown at `GET /` |
| `APP_ENV` | api | `development` | No | `production` refuses to start without `DATABASE_URL` and an `APP_SECRET` of 32 or more characters |
| `APP_SECRET` | api, worker | (random) | **Yes** | Signs manage links and staff sessions. Optional: if unset, one is generated and kept in the database |
| `FAIL_RATE` | api | `0` | No | Share of bookings that fail on purpose, 0 to 1, for resilience testing. Keep it `0` in production |
| `COOKIE_SECURE` | api | `auto` | No | `auto`, `true` or `false` |
| `LOGIN_MAX_FAILURES`, `LOGIN_LOCK_MINUTES` | api | `10`, `15` | No | Wrong passwords in a row before an account is locked, and for how long |
| `BOOKING_HORIZON_DAYS` | api | `365` | No | How far ahead patients can book |
| `SMTP_HOST`, `SMTP_PORT` | worker | `mailpit`, `1025` | No | |
| `SMTP_STARTTLS` | worker | `false` for Mailpit, `true` for real SMTP | No | Defaults to `true` |
| `SMTP_USER`, `SMTP_PASSWORD` | worker | (empty for Mailpit) | **Yes** | |
| `EMAIL_FROM`, `EMAIL_REPLY_TO` | worker | `Carebook <bookings@carebook.example>` | No | Reply-To defaults to the sender |
| `PUBLIC_BASE_URL` | worker | `http://localhost:8080` | No | Where links in emails point |
| `REMINDER_LEAD_MINUTES` | worker | `1440` | No | |
| `EMAIL_MAX_ATTEMPTS`, `EMAIL_RETRY_BASE_SECONDS` | worker | `6`, `30` | No | Retries before an email is marked dead |
| `POLL_SECONDS`, `RETENTION_DAYS` | worker | `5`, `30` | No | |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | api, worker | `http://jaeger:4318` | No | Optional tracing |

`.env.example` lists the values we use on our laptops.

## How we check it works

- Unit tests: `make setup && make test`.
- One service in Docker, from our Dockerfiles: for example `docker build -t carebook-api services/api`, then `docker run -p 8000:8000 carebook-api`.
- The api on its own, with no database: `make run`, then open http://localhost:8000/docs.
- The whole system: `scripts/smoke.sh [base-url]` books an appointment through the gateway, checks retries and double bookings are safe, waits for the confirmation email, checks the manage token, and erases the booking. It ends with `PASS`. It expects the gateway at http://localhost:8080 by default, and checks the Mailpit inbox at http://localhost:8025 if it can reach it.

## Staff accounts

There are none until you create one, from wherever the api runs:

```bash
python -m app.cli create-staff admin@carebook.example admin "Clinic Admin"
```

It asks for a password of at least 12 characters. Roles are `admin`, `receptionist` and `clinician`.

Running it again for the same email sets a new password. That signs the person out everywhere, and clears the lock that ten wrong passwords in a row put on an account. To stop someone signing in, and end their sessions at once:

```bash
python -m app.cli disable-staff someone@carebook.example
python -m app.cli enable-staff someone@carebook.example
```
