import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { ACTIONS, CATEGORIES, SCOPES, fmt, label } from "../labels.js";
import { ErrorBox, Loading, Notice, useLoad } from "../ui.jsx";

// Edits a copy of the policy and sends the whole thing back; fields the screen does not show (sites, amount buckets)
// travel unchanged. The server sets the new policy_version, and agents pick it up on their next check.
export default function Policy() {
  const { data, error, loading, reload } = useLoad(api.getPolicy);
  const [p, setP] = useState(null);
  const [saveError, setSaveError] = useState(null);
  const [saved, setSaved] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (data) setP(structuredClone(data)); }, [data]);
  if (loading && !p) return <Loading loading />;
  if (error) return <ErrorBox error={error} />;
  if (!p) return null;

  const top = (k, v) => setP({ ...p, [k]: v });
  const cat = (name, k, v) => setP({ ...p, categories: { ...p.categories, [name]: { ...p.categories[name], [k]: v } } });
  const toggleBlock = (name) => top("block_categories",
    p.block_categories.includes(name) ? p.block_categories.filter((c) => c !== name) : [...p.block_categories, name]);
  const term = (i, k, v) => top("dictionary", p.dictionary.map((t, j) => (j === i ? { ...t, [k]: v } : t)));
  const num = (k, parse = Number) => (e) => top(k, e.target.value === "" ? "" : parse(e.target.value));

  async function save() {
    setBusy(true); setSaveError(null); setSaved(null);
    try {
      const next = await api.savePolicy({ ...p, dictionary: p.dictionary.filter((t) => t.term.trim()) });
      setP(structuredClone(next));
      setSaved(`נשמר. גרסה ${next.policy_version}. הסוכנים יקבלו אותה בבדיקה הבאה שלהם.`);
    } catch (err) { setSaveError(err); } finally { setBusy(false); }
  }

  return (
    <div>
      <div className="row between">
        <h2>מדיניות – {p.org_name}</h2>
        <span className="muted">גרסה {p.policy_version} · עודכן {fmt(p.updated_at)}</span>
      </div>

      <section className="card">
        <h3>כללי</h3>
        <div className="grid">
          <label>שם הארגון<input value={p.org_name} onChange={(e) => top("org_name", e.target.value)} /></label>
          <label>מצב אכיפה
            <select value={p.enforcement} onChange={(e) => top("enforcement", e.target.value)}>
              <option value="warn">התרעה – העובד יכול לשלוח את המקור</option>
              <option value="block">חסימה – קטגוריות חסומות לא נשלחות</option>
            </select>
          </label>
          <label>היקף זהות בדויה
            <select value={p.pseudonym_scope} onChange={(e) => top("pseudonym_scope", e.target.value)}>
              {Object.entries(SCOPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <label>ימי שמירת מיפוי<input type="number" min="1" value={p.mapping_retention_days} onChange={num("mapping_retention_days")} /></label>
          <label>סף זיהוי הוראה זדונית (0–1)<input type="number" step="0.05" min="0" max="1" value={p.injection_min_confidence} onChange={num("injection_min_confidence")} /></label>
          <label>תקרת זמן לסריקה (שניות)<input type="number" min="1" value={p.scan_timeout_seconds} onChange={num("scan_timeout_seconds")} /></label>
          <label>גודל קובץ מרבי (MB)<input type="number" min="1" value={p.max_file_mb} onChange={num("max_file_mb")} /></label>
          <label className="check"><input type="checkbox" checked={p.strip_hidden_content} onChange={(e) => top("strip_hidden_content", e.target.checked)} />להסיר תוכן מוסתר מהעותק הנקי</label>
        </div>
      </section>

      <section className="card">
        <h3>קטגוריות</h3>
        <table>
          <thead><tr><th>קטגוריה</th><th>פעילה</th><th>פעולה</th><th>ביטחון מינימלי</th><th>חסומה (במצב חסימה)</th></tr></thead>
          <tbody>
            {Object.keys(p.categories).map((name) => (
              <tr key={name}>
                <td>{label(CATEGORIES, name)}</td>
                <td><input type="checkbox" checked={p.categories[name].enabled} onChange={(e) => cat(name, "enabled", e.target.checked)} /></td>
                <td>
                  <select value={p.categories[name].action} onChange={(e) => cat(name, "action", e.target.value)}>
                    {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </td>
                <td><input type="number" step="0.05" min="0" max="1" className="narrow" value={p.categories[name].min_confidence} onChange={(e) => cat(name, "min_confidence", Number(e.target.value))} /></td>
                <td><input type="checkbox" checked={p.block_categories.includes(name)} onChange={() => toggleBlock(name)} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="card">
        <h3>מילון ארגוני</h3>
        <p className="muted">מונחים שהמערכת לא מזהה לבד: שמות פרויקטים, לקוחות, מוצרים. המונח מזוהה גם עם תחילית בעברית (ב, ל, ה…).</p>
        {p.dictionary.length > 0 && (
          <table>
            <thead><tr><th>מונח</th><th>קטגוריה</th><th>פעולה</th><th /></tr></thead>
            <tbody>
              {p.dictionary.map((t, i) => (
                <tr key={i}>
                  <td><input value={t.term} onChange={(e) => term(i, "term", e.target.value)} /></td>
                  <td>
                    <select value={t.category} onChange={(e) => term(i, "category", e.target.value)}>
                      {Object.entries(CATEGORIES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </td>
                  <td>
                    <select value={t.action} onChange={(e) => term(i, "action", e.target.value)}>
                      {Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                    </select>
                  </td>
                  <td><button className="link danger" onClick={() => top("dictionary", p.dictionary.filter((_, j) => j !== i))}>הסרה</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <button onClick={() => top("dictionary", [...p.dictionary, { term: "", category: "ORG_TERM", action: "pseudonymize" }])}>+ הוספת מונח</button>
      </section>

      <div className="savebar">
        <button className="primary" disabled={busy} onClick={save}>שמירה ופרסום לסוכנים</button>
        <button disabled={busy} onClick={() => { setSaved(null); setSaveError(null); reload(); }}>ביטול שינויים</button>
        <Notice>{saved}</Notice>
        <ErrorBox error={saveError} />
      </div>
    </div>
  );
}
