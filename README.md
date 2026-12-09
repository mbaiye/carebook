# Carebook

A clinic booking system: patients book and manage appointments at two clinics, staff see the day's list, and the system emails confirmations and reminders.

This is the code as the development team hands it over: the application, its tests, a Dockerfile per service that the developers wrote, and an end-to-end smoke test. **Nothing runs the whole system together yet, and the Dockerfiles haven't been reviewed for production.** Hardening them, and building everything after them, is the platform team's job.

Start with:

1. [`docs/handover.md`](docs/handover.md): how each service runs, what it needs, and its settings.
2. [`docs/conventions.md`](docs/conventions.md): the platform team's names and standards. Give it to your AI assistant with every prompt.

## Run the tests

```bash
make setup     # a virtualenv for the api and the worker
make test      # every unit test, with the api's in-memory store
make run       # the api on its own at http://localhost:8000/docs (Ctrl+C to stop)
```

With no database, the api keeps its data in memory and has a local admin account (`admin@carebook.example`, password `local-only-password`), for development only.

## Layout

| Path | What |
| --- | --- |
| `services/api` | The API (FastAPI), with its database migrations and tests |
| `services/worker` | The email worker (Python), with its tests |
| `services/web` | The website (Next.js) |
| `services/gateway/nginx.conf` | The front door's Nginx configuration |
| `scripts/smoke.sh` | The end-to-end check of the running system |
| `terraform/state` | The platform team's stack for a Terraform state bucket |
| `.github/workflows/ci.yml` | Runs the unit tests on every pull request |
