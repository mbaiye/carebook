"use client";

import { useEffect, useRef, useState } from "react";
import { localDateTime, localTime, todayIn } from "./lib/time";

export default function Home() {
  const [clinics, setClinics] = useState([]);
  const [clinicId, setClinicId] = useState("");
  const [clinicians, setClinicians] = useState([]);
  const [clinician, setClinician] = useState("");
  const [day, setDay] = useState("");
  const [slots, setSlots] = useState([]);
  const [slot, setSlot] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [booked, setBooked] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // One key per booking attempt: if the network drops and the request is retried, the API returns
  // the same booking instead of making a second one.
  const attemptKey = useRef(null);

  const clinic = clinics.find((c) => String(c.id) === clinicId);

  useEffect(() => {
    fetch("/api/clinics")
      .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
      .then((list) => {
        if (!list.length) { setError("Online booking isn't open yet. Please contact the clinic."); return; }
        setClinics(list); setClinicId(String(list[0].id)); setDay(todayIn(list[0].timezone, 1));
      })
      .catch(() => setError("We can't reach the booking service right now. Please try again shortly."));
  }, []);

  useEffect(() => {
    if (!clinicId) return;
    fetch(`/api/clinicians?clinic_id=${clinicId}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((list) => { setClinicians(list); setClinician(list[0] ? String(list[0].id) : ""); })
      .catch(() => setClinicians([]));
  }, [clinicId]);

  useEffect(() => {
    if (!clinician || !day) return;
    setSlot("");
    fetch(`/api/slots?clinician_id=${clinician}&day=${day}`)
      .then((r) => (r.ok ? r.json() : []))
      .then(setSlots)
      .catch(() => setSlots([]));
  }, [clinician, day, booked]);

  function chooseClinic(id) {
    setClinicId(id);
    const next = clinics.find((c) => String(c.id) === id);
    if (next) setDay(todayIn(next.timezone, 1));
  }

  async function book(event) {
    event.preventDefault();
    setError("");
    setBusy(true);
    attemptKey.current ??= crypto.randomUUID();
    const response = await fetch("/api/appointments", {
      method: "POST",
      headers: { "content-type": "application/json", "idempotency-key": attemptKey.current },
      body: JSON.stringify({ clinician_id: Number(clinician), slot, patient_name: name, patient_email: email }),
    }).catch(() => null);
    setBusy(false);
    if (response?.status === 201 || response?.status === 200) {
      setBooked(await response.json());
      attemptKey.current = null;
      setName("");
      setEmail("");
    } else if (response?.status === 409) {
      attemptKey.current = null;
      setError("Someone just booked that time. Please choose another.");
      setSlot("");
    } else if (response?.status === 422) {
      attemptKey.current = null;
      setError("Please check your name, email address and chosen time.");
    } else if (response?.status === 429) {
      setError("Too many attempts. Please wait a moment and try again.");
    } else {
      setError("We couldn't complete your booking. Please try again: you won't be booked twice.");
    }
  }

  const doctor = (id) => clinicians.find((c) => c.id === id)?.name;

  return (
    <main>
      <nav className="top"><span /><a href="/staff">Staff sign-in</a></nav>
      <h1>Carebook</h1>
      <p className="lead">Book a clinic appointment in under a minute. Reschedule or cancel any time from your confirmation email.</p>

      {booked ? (
        <section className="card" aria-live="polite">
          <h2>You're booked</h2>
          <p>{doctor(booked.clinician_id)}, {localDateTime(booked.slot, booked.timezone)} ({booked.timezone})</p>
          <p>We've emailed you a confirmation with a private link to reschedule or cancel.</p>
          <div className="row">
            <a href={`/manage#token=${booked.manage_token}`}><button type="button">Manage this booking</button></a>
            <button type="button" className="secondary" onClick={() => setBooked(null)}>Book another</button>
          </div>
        </section>
      ) : (
        <form className="card" onSubmit={book}>
          <div className="grid2">
            <label>Clinic
              <select value={clinicId} onChange={(e) => chooseClinic(e.target.value)}>
                {clinics.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            <label>Clinician
              <select value={clinician} onChange={(e) => setClinician(e.target.value)}>
                {clinicians.map((c) => <option key={c.id} value={c.id}>{c.name}, {c.specialty}</option>)}
              </select>
            </label>
          </div>
          {clinic && <p className="muted">{clinic.address}. Times are shown in the clinic's time zone, {clinic.timezone}.</p>}
          <label>Date
            <input type="date" value={day} min={clinic ? todayIn(clinic.timezone) : undefined} onChange={(e) => setDay(e.target.value)} required />
          </label>
          <fieldset>
            <legend>Time</legend>
            {slots.length === 0 && <p className="muted">No times available on this date.</p>}
            <div className="slots">
              {slots.map((s) => (
                <button type="button" key={s} className={s === slot ? "slot chosen" : "slot"} aria-pressed={s === slot} onClick={() => setSlot(s)}>
                  {localTime(s, clinic?.timezone)}
                </button>
              ))}
            </div>
          </fieldset>
          <label>Your name
            <input value={name} onChange={(e) => setName(e.target.value)} minLength={2} maxLength={100} autoComplete="off" required />
          </label>
          <label>Email address
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={200} autoComplete="off" required />
          </label>
          <button type="submit" disabled={!slot || busy}>{busy ? "Booking..." : "Book appointment"}</button>
        </form>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </main>
  );
}
