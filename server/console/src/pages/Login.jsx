import React, { useState } from "react";
import { api, setToken } from "../api.js";
import { ErrorBox } from "../ui.jsx";

export default function Login({ onDone }) {
  const [f, setF] = useState({ username: "", password: "", totp: "" });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  async function submit(e) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api.login(f.username, f.password, f.totp);
      setToken(r.token);
      onDone();
    } catch (err) { setError(err); } finally { setBusy(false); }
  }
  return (
    <div className="login">
      <form className="card" onSubmit={submit}>
        <h1>AgentGuard</h1>
        <p className="muted">כניסה לקונסולת הניהול</p>
        <label>שם משתמש<input autoFocus autoComplete="username" value={f.username} onChange={set("username")} /></label>
        <label>סיסמה<input type="password" autoComplete="current-password" value={f.password} onChange={set("password")} /></label>
        <label>קוד מהאפליקציה (6 ספרות)
          <input inputMode="numeric" autoComplete="one-time-code" maxLength={6} dir="ltr" value={f.totp} onChange={set("totp")} />
        </label>
        <ErrorBox error={error} />
        <button className="primary" disabled={busy || !f.username || !f.password || f.totp.length < 6}>כניסה</button>
      </form>
    </div>
  );
}
