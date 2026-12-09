"use client";

import { useEffect, useState } from "react";
import { localDateTime, localTime, todayIn } from "../lib/time";

// The link in the email looks like /manage#token=ID.SIGNATURE. The part after # never leaves the
// browser in a page request, so the token doesn't end up in any server's logs.
function readToken() {
  const token = new URLSearchParams(window.location.hash.slice(1)).get("token") || "";
  return { token, id: token.split(".")[0] };
}

export default function Manage() {
  const [auth, setAuth] = useState(null);
  const [booking, setBooking] = useState(null);
  const [state, setState] = useState("loading");
  const [day, setDay] = useState("");
  const [slots, setSlots] = useState([]);
  const [slot, setSlot] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    const found = readToken();
    setAuth(found);
    if (!found.token) { setState("missing"); return; }
    fetch(`/api/appointments/${found.id}`, { headers: { "x-manage-token": found.token } })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((b) => { setBooking(b); setDay(todayIn(b.timezone, 1)); setState("ready"); })
      .catch(() => setState("missing"));
  }, []);

  useEffect(() => {
    if (!booking || !day) return;
    fetch(`/api/slots?clinician_id=${booking.clinician_id}&day=${day}`)
      .then((r) => (r.ok ? r.json() : []))
      .then(setSlots)
      .catch(() => setSlots([]));
  }, [booking, day]);

  const headers = auth ? { "content-type": "application/json", "x-manage-token": auth.token } : {};

  // The API answers 409 both for a slot someone else took and for an appointment that has started.
  async function tooLate(response) {
    const body = await response.json().catch(() => ({}));
    return String(body.detail || "").includes("already started");
  }

  async function reschedule() {
    setMessage("");
    const r = await fetch(`/api/appointments/${auth.id}`, { method: "PATCH", headers, body: JSON.stringify({ slot }) }).catch(() => null);
    if (r?.ok) { setBooking(await r.json()); setSlot(""); setMessage("Moved. We've emailed you the new time."); }
    else if (r?.status === 409) setMessage(await tooLate(r) ? "This appointment has already started, so it can't be moved." : "Someone just booked that time. Please choose another.");
    else setMessage("We couldn't move your booking. Please try again.");
  }

  async function cancel() {
    if (!window.confirm("Cancel this appointment? Your details will be erased.")) return;
    const r = await fetch(`/api/appointments/${auth.id}`, { method: "DELETE", headers }).catch(() => null);
    if (r?.status === 204) setState("cancelled");
    else if (r?.status === 409) setMessage("This appointment has already started, so it can't be cancelled online. Please contact the clinic.");
    else setMessage("We couldn't cancel your booking. Please try again.");
  }

  return (
    <main>
      <h1>Your booking</h1>
      {state === "loading" && <p className="muted">Loading...</p>}
      {state === "missing" && (
        <section className="card"><p>We can't find that booking. The link may be incomplete, or the booking was cancelled.</p>
          <a href="/">Book an appointment</a></section>
      )}
      {state === "cancelled" && (
        <section className="card" aria-live="polite"><h2>Cancelled</h2><p>Your appointment is cancelled and your details are erased.</p>
          <a href="/">Book another appointment</a></section>
      )}
      {state === "ready" && booking && (
        <>
          <section className="card" aria-live="polite">
            <h2>{localDateTime(booking.slot, booking.timezone)}</h2>
            <p className="muted">{booking.timezone}. Confirmation email: {booking.confirmation_sent ? "sent" : "on its way"}.</p>
            <button type="button" className="secondary" onClick={cancel}>Cancel and erase my details</button>
          </section>
          <section className="card">
            <h2>Move to another time</h2>
            <label>Date<input type="date" value={day} min={todayIn(booking.timezone)} onChange={(e) => setDay(e.target.value)} /></label>
            <div className="slots">
              {slots.map((s) => (
                <button type="button" key={s} className={s === slot ? "slot chosen" : "slot"} aria-pressed={s === slot} onClick={() => setSlot(s)}>
                  {localTime(s, booking.timezone)}
                </button>
              ))}
            </div>
            {slots.length === 0 && <p className="muted">No times available on this date.</p>}
            <button type="button" disabled={!slot} onClick={reschedule}>Move my appointment</button>
          </section>
        </>
      )}
      {message && <p className="error" role="alert">{message}</p>}
    </main>
  );
}
