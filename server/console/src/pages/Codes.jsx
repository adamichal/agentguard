import React, { useState } from "react";
import { api } from "../api.js";
import { fmt } from "../labels.js";
import { ErrorBox, Loading, useLoad } from "../ui.jsx";

function status(c) {
  if (c.revoked) return "בוטל";
  if (c.used_at) return "נוצל";
  if (new Date(c.expires_at) < new Date()) return "פג תוקף";
  return "פעיל";
}

export default function Codes() {
  const { data, error, loading, reload } = useLoad(api.listCodes);
  const [days, setDays] = useState(7);
  const [fresh, setFresh] = useState(null);
  const [actionError, setActionError] = useState(null);

  async function create() {
    setActionError(null);
    try { setFresh(await api.createCode(Number(days))); reload(); } catch (e) { setActionError(e); }
  }
  async function revoke(id) {
    setActionError(null);
    try { await api.revokeCode(id); reload(); } catch (e) { setActionError(e); }
  }
  return (
    <div>
      <h2>קודי הרשמה</h2>
      <p className="muted">כל קוד משמש להתקנה אחת של הסוכן. העובדת מקלידה אותו במתקין, יחד עם מזהה העובדת שלה.</p>
      <section className="card">
        <div className="row">
          <label>תוקף בימים<input type="number" min="1" max="90" className="narrow" value={days} onChange={(e) => setDays(e.target.value)} /></label>
          <button className="primary" onClick={create}>יצירת קוד חדש</button>
        </div>
        {fresh && (
          <div className="notice big">
            <div>הקוד החדש (מוצג פעם אחת בלבד, אי אפשר לראות אותו שוב):</div>
            <div className="code" dir="ltr">{fresh.code}</div>
            <div className="muted">תקף עד {fmt(fresh.expires_at)}</div>
            <button onClick={() => navigator.clipboard?.writeText(fresh.code)}>העתקה</button>
          </div>
        )}
        <ErrorBox error={actionError} />
      </section>
      <ErrorBox error={error} /><Loading loading={loading && !data} />
      {data && (
        <table>
          <thead><tr><th>נוצר</th><th>תוקף עד</th><th>מצב</th><th>נוצל ע"י מכשיר</th><th /></tr></thead>
          <tbody>
            {data.map((c) => (
              <tr key={c.code_id}>
                <td>{fmt(c.created_at)}</td><td>{fmt(c.expires_at)}</td><td>{status(c)}</td>
                <td dir="ltr">{c.used_by_device ?? "—"}</td>
                <td>{status(c) === "פעיל" && <button className="link danger" onClick={() => revoke(c.code_id)}>ביטול</button>}</td>
              </tr>
            ))}
            {data.length === 0 && <tr><td colSpan="5" className="muted">עדיין לא נוצרו קודים</td></tr>}
          </tbody>
        </table>
      )}
    </div>
  );
}
