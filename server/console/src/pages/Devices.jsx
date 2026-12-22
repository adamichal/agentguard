import React, { useState } from "react";
import { api } from "../api.js";
import { fmt } from "../labels.js";
import { ErrorBox, Loading, useLoad } from "../ui.jsx";

export default function Devices() {
  const { data, error, loading, reload } = useLoad(api.listDevices);
  const [actionError, setActionError] = useState(null);

  async function revoke(d) {
    if (!window.confirm(`לבטל את המכשיר ${d.hostname}? הסוכן שלו יפסיק להיות מורשה.`)) return;
    setActionError(null);
    try { await api.revokeDevice(d.device_id); reload(); } catch (e) { setActionError(e); }
  }
  return (
    <div>
      <h2>מכשירים</h2>
      <p className="muted">מזהה העובד הוקלד בהתקנה ומזהה המכשיר הוקצה בהרשמה. שניהם אינם הוכחת זהות.</p>
      <ErrorBox error={error || actionError} /><Loading loading={loading && !data} />
      {data && (
        <table>
          <thead><tr><th>מחשב</th><th>מזהה עובד</th><th>נרשם</th><th>מצב</th><th /></tr></thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.device_id}>
                <td dir="ltr">{d.hostname}</td><td dir="ltr">{d.employee_id}</td><td>{fmt(d.created_at)}</td>
                <td>{d.revoked ? "בוטל" : "פעיל"}</td>
                <td>{!d.revoked && <button className="link danger" onClick={() => revoke(d)}>ביטול</button>}</td>
              </tr>
            ))}
            {data.length === 0 && <tr><td colSpan="5" className="muted">אין מכשירים רשומים</td></tr>}
          </tbody>
        </table>
      )}
    </div>
  );
}
