import React, { useState } from "react";
import { api } from "../api.js";
import { APPS, COVERAGE, EVENT_TYPES, CATEGORIES, RESPONSES, SEVERITY, fmt, label } from "../labels.js";
import { ErrorBox, Loading, useLoad } from "../ui.jsx";

const PAGE = 50;
const yn = (b) => (b ? "כן" : "לא");

export default function Events() {
  const [f, setF] = useState({ event_type: "", app: "", employee_id: "" });
  const [applied, setApplied] = useState(f);
  const [page, setPage] = useState(0);
  const { data, error, loading, reload } = useLoad(
    () => api.listEvents({ ...applied, limit: PAGE, offset: page * PAGE }), [applied, page]);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;

  return (
    <div>
      <h2>אירועים</h2>
      <p className="muted">מטא-דאטה בלבד: אין תוכן, אין ערכים שנמצאו ואין שמות קבצים. מזהה העובד והמכשיר אינם הוכחת זהות.</p>
      <section className="card">
        <div className="row">
          <label>סוג אירוע
            <select value={f.event_type} onChange={set("event_type")}>
              <option value="">הכול</option>
              {Object.entries(EVENT_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>אפליקציה
            <select value={f.app} onChange={set("app")}>
              <option value="">הכול</option>
              {Object.entries(APPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>מזהה עובד<input dir="ltr" value={f.employee_id} onChange={set("employee_id")} /></label>
          <button className="primary" onClick={() => { setPage(0); setApplied(f); }}>סינון</button>
          <button onClick={reload}>רענון</button>
        </div>
      </section>
      <ErrorBox error={error} /><Loading loading={loading && !data} />
      {data && (
        <>
          <p className="muted">{data.total} אירועים</p>
          <div className="scroll">
            <table>
              <thead>
                <tr><th>זמן</th><th>סוג</th><th>עובד</th><th>אפליקציה</th><th>פריט</th><th>קטגוריות</th><th>חומרה</th>
                  <th>תגובת העובד</th><th>נשלח</th><th>הסיכון נשאר</th><th>כיסוי</th></tr>
              </thead>
              <tbody>
                {data.items.map((e) => (
                  <tr key={e.event_id}>
                    <td>{fmt(e.event_time)}</td>
                    <td>{label(EVENT_TYPES, e.event_type)}</td>
                    <td dir="ltr">{e.employee_id}</td>
                    <td>{label(APPS, e.app)}</td>
                    <td>{e.item_kind === "file" ? `קובץ${e.file_type ? ` (${e.file_type})` : ""}` : "טקסט"}</td>
                    <td>{e.risk_categories.map((c) => label(CATEGORIES, c)).join(", ") || "—"}</td>
                    <td>{e.risk_level ? label(SEVERITY, e.risk_level) : "—"}</td>
                    <td>{label(RESPONSES, e.employee_response)}</td>
                    <td>{yn(e.message_sent)}</td>
                    <td>{yn(e.risk_still_present)}</td>
                    <td>{label(COVERAGE, e.coverage_status)}</td>
                  </tr>
                ))}
                {data.items.length === 0 && <tr><td colSpan="11" className="muted">אין אירועים</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="row">
            <button disabled={page === 0} onClick={() => setPage(page - 1)}>הקודם</button>
            <span>עמוד {page + 1} מתוך {pages}</span>
            <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>הבא</button>
          </div>
        </>
      )}
    </div>
  );
}
