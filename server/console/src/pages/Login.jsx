import React, { useState } from "react";
import { api, setToken } from "../api.js";
import logo from "../assets/logo.png";
import { ErrorBox, Icon } from "../ui.jsx";

export default function Login({ onDone }) {
  const [f, setF] = useState({ username: "", password: "", totp: "" });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [show, setShow] = useState(false);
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
      <section className="card">
        <header>
          <img src={logo} alt="AgentGuard" />
          <div><h1>AgentGuard</h1><p className="muted small">כניסה לקונסולת הניהול</p></div>
        </header>
        <form onSubmit={submit}>
          <label>שם משתמש<input autoFocus autoComplete="username" dir="ltr" value={f.username} onChange={set("username")} /></label>
          <label>סיסמה
            <input type={show ? "text" : "password"} autoComplete="current-password" dir="ltr" value={f.password} onChange={set("password")} />
          </label>
          <label className="check"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} />הצגת סיסמה</label>
          <label>קוד אימות (6 ספרות מאפליקציית האימות בטלפון)
            <input className="totp" inputMode="numeric" autoComplete="one-time-code" maxLength={6} dir="ltr" placeholder="000000" value={f.totp} onChange={set("totp")} />
          </label>
          <ErrorBox error={error} />
          <button className="primary" disabled={busy || !f.username || !f.password || f.totp.length < 6}>כניסה לקונסולה</button>
        </form>
        <footer><Icon name="lock" /><span>לשרת מגיעים רק נתוני אירועים. תוכן ההודעות והקבצים לא יוצא ממחשב העובד.</span></footer>
      </section>
    </div>
  );
}
