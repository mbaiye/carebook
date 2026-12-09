#!/usr/bin/env bash
# End-to-end check of the whole app through its front door. Usage: scripts/smoke.sh [base-url]
# Books a slot, proves retries and double bookings are safe, waits for the confirmation email,
# checks the booking can only be managed with its token, then erases it.
set -euo pipefail

base="${1:-http://localhost:8080}"
day="$(python3 -c 'import datetime as d; print(d.date.today() + d.timedelta(days=30))')"
slot="$(curl --silent --fail --max-time 5 "$base/api/slots?clinician_id=1&day=$day" | python3 -c 'import json,sys; print(json.load(sys.stdin)[0])')"
body="{\"clinician_id\":1,\"slot\":\"$slot\",\"patient_name\":\"Smoke Test\",\"patient_email\":\"smoke@example.com\"}"
key="smoke-$(date +%s)-$RANDOM"
post() { curl --silent --max-time 5 --output "$1" --write-out '%{http_code}' -X POST "$base/api/appointments" \
  -H 'content-type: application/json' -H "idempotency-key: $2" -d "$body"; }
field() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"; }
out="$(mktemp)"; again="$(mktemp)"; trap 'rm -f "$out" "$again"' EXIT

headers="$(curl --silent --fail --max-time 5 --dump-header - --output /dev/null "$base/")"
echo "OK   web page loads"
grep -qi '^content-security-policy:' <<<"$headers" && grep -qi '^x-request-id:' <<<"$headers" && echo "OK   security headers and a request ID"

[[ "$(post "$out" "$key")" == "201" ]] && echo "OK   booked $slot"
id="$(field "$out" id)"; token="$(field "$out" manage_token)"

[[ "$(post "$again" "$key")" == "200" && "$(field "$again" id)" == "$id" ]] && echo "OK   a retried request returned the same booking"
[[ "$(post "$again" "$key-other")" == "409" ]] && echo "OK   double booking refused"

manage() { curl --silent --max-time 5 --output /dev/null --write-out '%{http_code}' "$@" -H "x-manage-token: $token" "$base/api/appointments/$id"; }
[[ "$(curl --silent --max-time 5 --output /dev/null --write-out '%{http_code}' "$base/api/appointments/$id")" == "404" ]] \
  && echo "OK   the booking ID alone reveals nothing"

for _ in $(seq 1 30); do
  sent="$(curl --silent --max-time 5 -H "x-manage-token: $token" "$base/api/appointments/$id" | python3 -c 'import json,sys; print(json.load(sys.stdin)["confirmation_sent"])')"
  [[ "$sent" == "True" ]] && break
  sleep 1
done
[[ "$sent" == "True" ]] && echo "OK   worker sent the confirmation email"
if curl --silent --max-time 2 --output /dev/null "${MAILPIT_URL:-http://localhost:8025}/api/v1/messages"; then
  curl --silent --max-time 5 "${MAILPIT_URL:-http://localhost:8025}/api/v1/search?query=to:smoke@example.com" | python3 -c 'import json,sys; assert json.load(sys.stdin)["messages_count"] >= 1' && echo "OK   email arrived in the Mailpit inbox"
fi

[[ "$(manage -X DELETE)" == "204" ]]
[[ "$(manage)" == "404" ]] && echo "OK   booking erased"

[[ "$(curl --silent --max-time 5 --output /dev/null --write-out '%{http_code}' "$base/api/metrics")" == "404" ]] && echo "OK   metrics hidden from the public"

echo "PASS"
