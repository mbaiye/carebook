"use client";

import { useEffect, useState } from "react";
import { localTime, todayIn } from "../lib/time";

// The session is an HttpOnly cookie set by the API: this page never sees or stores the token.
export default function Staff() {
  const [me, setMe] = useState(undefined);
  const [clinics, setClinics] = useState([]);
  const [clinicId, setClinicId] = useState("1");
  const [day, setDay] = useState("");
  const [rows, setRows] = useState([]);
  const [dead, setDead] = useState([]);
  const [audit, setAudit] = useState([]);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  const clinic = clinics.find((c) => String(c.id) === clinicId);
  const frontDesk = me && (me.role === "admin" || me.role === "receptionist");

  useEffect(() => {
    fetch("/api/auth/me").then((r) => (r.ok ? r.json() : null)).then(setMe).catch(() => setMe(null));
    fetch("/api/clinics").then((r) => (r.ok ? r.json() : [])).then((list) => {
      setClinics(list);
      if (list.length) { setClinicId(String(list[0].id)); setDay(todayIn(list[0].timezone)); }
    }).catch(() => {});
  }, []);

  async function load() {
    if (!me || !day) return;
    const r = await fetch(`/api/staff/appointments?day=${day}&clinic_id=${clinicId}`);
    if (r.status === 401) { setMe(null); return; }
    setRows(r.ok ? await r.json() : []);
    if (frontDesk) setDead(await fetch("/api/staff/outbox?status=dead").then((x) => (x.ok ? x.json() : [])));
    if (me.role === "admin") setAudit(await fetch("/api/staff/audit").then((x) => (x.ok ? x.json() : [])));
  }

  useEffect(() => { load(); }, [me, day, clinicId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function login(event) {
    event.preventDefault();
    setError("");
    const r = await fetch("/api/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email, password }) });
    if (r.ok) { setPassword(""); setMe(await fetch("/api/auth/me").then((x) => x.json())); }
    else setError(r.status === 429 ? "Too many attempts. Please wait a minute." : "Wrong email or password.");
  }

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    setMe(null); setRows([]); setDead([]); setAudit([]);
  }

  async function cancel(id) {
    if (!window.confirm("Cancel this appointment and erase the patient's details?")) return;
    await fetch(`/api/staff/appointments/${id}`, { method: "DELETE" });
    load();
  }

  async function retry(id) {
    await fetch(`/api/staff/outbox/${id}/retry`, { method: "POST" });
    load();
  }

  if (me === undefined) return <main><p className="muted">Loading...</p></main>;

  if (!me) {
    return (
      <main>
        <nav className="top"><span /><a href="/">Booking page</a></nav>
        <h1>Staff sign-in</h1>
        <form className="card" onSubmit={login}>
          <label>Email<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" required /></label>
          <label>Password<input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required /></label>
          <button type="submit">Sign in</button>
        </form>
        {error && <p className="error" role="alert">{error}</p>}
      </main>
    );
  }

  return (
    <main className="wide">
      <nav className="top">
        <p className="muted">Signed in as {me.name}, {me.role}. Every view of patient details is recorded.</p>
        <button type="button" className="secondary small" onClick={logout}>Sign out</button>
      </nav>
      <h1>Appointments</h1>
      <div className="card grid2">
        <label>Clinic
          <select value={clinicId} onChange={(e) => setClinicId(e.target.value)}>
            {clinics.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </label>
        <label>Date<input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></label>
      </div>
      <section className="card tablewrap">
        {rows.length === 0 ? <p className="muted">No appointments on this day.</p> : (
          <table>
            <thead><tr><th>Time</th><th>Clinician</th><th>Patient</th><th>Emails</th>{frontDesk && <th />}</tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>{localTime(r.slot, clinic?.timezone)}</td>
                  <td>{r.clinician}</td>
                  <td>{r.patient_name}{r.patient_email && <div className="muted">{r.patient_email}</div>}</td>
                  <td>
                    <span className={r.confirmation_sent ? "pill ok" : "pill"}>confirmation</span>{" "}
                    <span className={r.reminder_sent ? "pill ok" : "pill"}>reminder</span>
                  </td>
                  {frontDesk && <td><button type="button" className="secondary small" onClick={() => cancel(r.id)}>Cancel</button></td>}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {frontDesk && (
        <section className="card tablewrap">
          <h2>Emails that need attention</h2>
          {dead.length === 0 ? <p className="muted">None. Every email was delivered or is still being retried.</p> : (
            <table>
              <thead><tr><th>Kind</th><th>Attempts</th><th>Last error</th><th /></tr></thead>
              <tbody>
                {dead.map((o) => (
                  <tr key={o.id}><td>{o.kind}</td><td>{o.attempts}</td><td><span className="pill bad">{o.last_error}</span></td>
                    <td><button type="button" className="small" onClick={() => retry(o.id)}>Retry</button></td></tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {me.role === "admin" && (
        <section className="card tablewrap">
          <h2>Audit log</h2>
          <table>
            <thead><tr><th>When</th><th>Staff ID</th><th>Action</th><th>Detail</th></tr></thead>
            <tbody>
              {audit.slice(0, 20).map((e) => (
                <tr key={e.id}><td>{new Date(e.at).toLocaleString()}</td><td>{e.staff_user_id}</td><td>{e.action}</td><td><code>{JSON.stringify(e.detail)}</code></td></tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </main>
  );
}
