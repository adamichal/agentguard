import React, { useState } from "react";
import { api } from "../api.js";
import { fmt } from "../labels.js";
import { Badge, ErrorBox, Icon, Loading, useLoad } from "../ui.jsx";

function status(c) {
  if (c.revoked) return ["בוטל", ""];
  if (c.used_at) return ["נוצל", "ok"];
  if (new Date(c.expires_at) < new Date()) return ["פג תוקף", "warn"];
  return ["פעיל", "ok"];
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
    <>
      <section className="card">
        <h2>קוד חיבור חדש</h2>
        <p className="muted small">כל קוד משמש להתקנה אחת של הסוכן. העובדת מקלידה אותו במתקין, יחד עם מזהה העובדת שלה.</p>
        <div className="row">
          <label>תוקף בימים<input type="number" min="1" max="90" className="narrow" value={days} onChange={(e) => setDays(e.target.value)} /></label>
          <button className="primary" onClick={create}><Icon name="add_circle" />יצירת קוד חיבור</button>
        </div>
        {fresh && (
          <div className="banner info stack">
            <div>הקוד החדש (מוצג פעם אחת בלבד, אי אפשר לראות אותו שוב). תקף עד {fmt(fresh.expires_at)}:</div>
            <div className="code-box" style={{ alignSelf: "stretch" }}>
              <span className="code">{fresh.code}</span>
              <button className="secondary" onClick={() => navigator.clipboard?.writeText(fresh.code)}><Icon name="content_copy" />העתקה</button>
            </div>
          </div>
        )}
        <ErrorBox error={actionError} />
      </section>

      <section className="card flush">
        <div className="card-head"><h2>קודי חיבור</h2></div>
        <ErrorBox error={error} /><Loading loading={loading && !data} />
        {data && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>נוצר</th><th>תוקף עד</th><th>מצב</th><th>נוצל ע"י מכשיר</th><th /></tr></thead>
              <tbody>
                {data.map((c) => {
                  const [text, tone] = status(c);
                  return (
                    <tr key={c.code_id}>
                      <td>{fmt(c.created_at)}</td><td>{fmt(c.expires_at)}</td><td><Badge tone={tone}>{text}</Badge></td>
                      <td className="ltr">{c.used_by_device ?? "—"}</td>
                      <td>{text === "פעיל" && <button className="link danger" onClick={() => revoke(c.code_id)}>ביטול</button>}</td>
                    </tr>
                  );
                })}
                {data.length === 0 && <tr><td colSpan="5" className="empty-row">עדיין לא נוצרו קודים</td></tr>}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
