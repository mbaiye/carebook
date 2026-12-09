#!/usr/bin/env bash
# Usage: scripts/healthcheck.sh [base-url] [retries]
# Exits 0 when the app is ready, 1 if it never becomes ready.
set -euo pipefail

base_url="${1:-http://localhost:8000}"
retries="${2:-5}"

for attempt in $(seq 1 "$retries"); do
  status="$(curl --silent --output /dev/null --max-time 3 --write-out '%{http_code}' "$base_url/readyz" || true)"
  if [[ "$status" == "200" ]]; then
    echo "OK: $base_url is ready (attempt $attempt)"
    exit 0
  fi
  echo "Waiting: got HTTP $status (attempt $attempt of $retries)" >&2
  sleep 2
done

echo "FAILED: $base_url was not ready after $retries attempts" >&2
exit 1
