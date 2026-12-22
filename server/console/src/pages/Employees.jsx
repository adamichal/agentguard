import React, { useState } from "react";
import { api } from "../api.js";
import { ErrorBox, Loading, Notice, PageHeader, useLoad } from "../ui.jsx";

export default function Employees() {
  const { data, error, loading, reload } = useLoad(api.listEmployees);
  const [text, setText] = useState("");
  const [msg, setMsg] = useState(null);
  const [actionError, setActionError] = useState(null);

  async function add() {
    const ids = text.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
    if (!ids.length) return;
    setMsg(null); setActionError(null);
    try {
      const r = await api.addEmployees(ids);
      setMsg(`נוספו ${r.added} עובדים` + (r.added < ids.length ? ` (${ids.length - r.added} כבר היו ברשימה)` : ""));
      setText(""); reload();
    } catch (e) { setActionError(e); }
  }
  return (
    <main className="page">
      <PageHeader title="עובדים">
        מזהי העובדים שמותר להם להירשם. בהרשמה השרת בודק רק שהמזהה ברשימה, ולא שמי שהקליד אותו הוא באמת אותו עובד.
      </PageHeader>
      <section className="card">
        <label>הוספת מזהים (מופרדים ברווח, בפסיק או בשורה חדשה)
          <textarea rows="3" dir="ltr" value={text} onChange={(e) => setText(e.target.value)} placeholder="E-17, E-18" />
        </label>
        <div><button className="primary" onClick={add} disabled={!text.trim()}>הוספה</button></div>
        <Notice>{msg}</Notice><ErrorBox error={actionError} />
      </section>
      <ErrorBox error={error} /><Loading loading={loading && !data} />
      {data && (
        <div className="chips">
          {data.map((e) => <span className="chip" key={e}>{e}</span>)}
          {data.length === 0 && <span className="muted">הרשימה ריקה</span>}
        </div>
      )}
    </main>
  );
}
