import React, { useState } from "react";
import { api } from "../api.js";
import { fmt } from "../labels.js";
import { Badge, ErrorBox, Loading, useLoad } from "../ui.jsx";

export default function Devices() {
  const { data, error, loading, reload } = useLoad(api.listDevices);
  const [actionError, setActionError] = useState(null);

  async function revoke(d) {
    if (!window.confirm(`לבטל את המכשיר ${d.hostname}? הסוכן שלו יפסיק להיות מורשה.`)) return;
    setActionError(null);
    try { await api.revokeDevice(d.device_id); reload(); } catch (e) { setActionError(e); }
  }
  return (
    <section className="card flush">
      <div className="card-head">
        <h2>מחשבים מחוברים</h2>
        <span className="muted small">מזהה העובד הוקלד בהתקנה ומזהה המכשיר הוקצה בהרשמה. שניהם אינם הוכחת זהות.</span>
      </div>
      <ErrorBox error={error || actionError} /><Loading loading={loading && !data} />
      {data && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>מחשב</th><th>מזהה עובד</th><th>נרשם</th><th>מצב</th><th /></tr></thead>
            <tbody>
              {data.map((d) => (
                <tr key={d.device_id}>
                  <td className="ltr">{d.hostname}</td><td className="ltr">{d.employee_id}</td><td>{fmt(d.created_at)}</td>
                  <td><Badge tone={d.revoked ? "" : "ok"}>{d.revoked ? "בוטל" : "פעיל"}</Badge></td>
                  <td>{!d.revoked && <button className="link danger" onClick={() => revoke(d)}>ביטול</button>}</td>
                </tr>
              ))}
              {data.length === 0 && <tr><td colSpan="5" className="empty-row">אין מחשבים מחוברים</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
