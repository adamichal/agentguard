import React, { useState } from "react";
import { api } from "../api.js";
import { APPS, COVERAGE, EVENT_TYPES, CATEGORIES, RESPONSES, SEVERITY, fmt, label } from "../labels.js";
import { Badge, ErrorBox, Icon, Loading, PageHeader, useLoad } from "../ui.jsx";

const PAGE = 50;
const yn = (b) => (b ? "כן" : "לא");
const TYPE_TONE = { risk_remediated: "ok", warning_ignored: "warn", risk_sent: "bad", unresolved: "" };
const LEVEL_TONE = { low: "ok", medium: "warn", high: "bad" };

export default function Events() {
  const [f, setF] = useState({ event_type: "", app: "", employee_id: "" });
  const [applied, setApplied] = useState(f);
  const [page, setPage] = useState(0);
  const { data, error, loading, reload } = useLoad(
    () => api.listEvents({ ...applied, limit: PAGE, offset: page * PAGE }), [applied, page]);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE)) : 1;

  return (
    <main className="page">
      <PageHeader title="אירועים"
        actions={<button className="secondary" onClick={reload}><Icon name="refresh" />רענון</button>}>
        מטא-דאטה בלבד: אין תוכן, אין ערכים שנמצאו ואין שמות קבצים. מזהה העובד והמכשיר אינם הוכחת זהות.
      </PageHeader>

      <section className="card flush">
        <div className="toolbar">
          <label>סוג אירוע
            <select value={f.event_type} onChange={set("event_type")}>
              <option value="">הכול</option>
              {Object.entries(EVENT_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>כלי AI
            <select value={f.app} onChange={set("app")}>
              <option value="">הכול</option>
              {Object.entries(APPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>מזהה עובד<input dir="ltr" value={f.employee_id} onChange={set("employee_id")} /></label>
          <button className="primary" onClick={() => { setPage(0); setApplied(f); }}>סינון</button>
        </div>
        <ErrorBox error={error} /><Loading loading={loading && !data} />
        {data && (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>זמן</th><th>סוג</th><th>עובד</th><th>כלי</th><th>סוג פריט</th><th>קטגוריות</th><th>רמה</th>
                    <th>תגובת העובד</th><th>האם נשלח</th><th>הסיכון נשאר</th><th>כיסוי</th></tr>
                </thead>
                <tbody>
                  {data.items.map((e) => (
                    <tr key={e.event_id}>
                      <td>{fmt(e.event_time)}</td>
                      <td><Badge tone={TYPE_TONE[e.event_type]}>{label(EVENT_TYPES, e.event_type)}</Badge></td>
                      <td className="ltr">{e.employee_id}</td>
                      <td>{label(APPS, e.app)}</td>
                      <td>{e.item_kind === "file" ? `קובץ${e.file_type ? ` (${e.file_type})` : ""}` : "טקסט"}</td>
                      <td>{e.risk_categories.map((c) => label(CATEGORIES, c)).join(", ") || "—"}</td>
                      <td>{e.risk_level ? <Badge tone={LEVEL_TONE[e.risk_level]}>{label(SEVERITY, e.risk_level)}</Badge> : "—"}</td>
                      <td>{label(RESPONSES, e.employee_response)}</td>
                      <td>{yn(e.message_sent)}</td>
                      <td>{yn(e.risk_still_present)}</td>
                      <td>{label(COVERAGE, e.coverage_status)}</td>
                    </tr>
                  ))}
                  {data.items.length === 0 && <tr><td colSpan="11" className="empty-row">אין אירועים התואמים לסינון</td></tr>}
                </tbody>
              </table>
            </div>
            <div className="card-head" style={{ borderTop: "1px solid var(--line)", borderBottom: 0 }}>
              <span className="muted small">{data.total} אירועים</span>
              <div className="row center">
                <button className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>הקודם</button>
                <span className="small">עמוד {page + 1} מתוך {pages}</span>
                <button className="secondary" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>הבא</button>
              </div>
            </div>
          </>
        )}
      </section>
    </main>
  );
}
