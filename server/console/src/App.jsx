import React, { useEffect, useState } from "react";
import { api, getToken, setToken, setUnauthorizedHandler } from "./api.js";
import logo from "./assets/logo.png";
import { Icon } from "./ui.jsx";
import Login from "./pages/Login.jsx";
import Policy from "./pages/Policy.jsx";
import Computers from "./pages/Computers.jsx";
import Employees from "./pages/Employees.jsx";
import Events from "./pages/Events.jsx";

// id, name, icon, page. The dictionary is part of the policy: same data and same save, its own screen.
const NAV = [
  ["events", "אירועים", "fact_check", () => <Events />],
  ["policy", "מדיניות", "tune", () => <Policy view="policy" />],
  ["dictionary", "מילון ארגוני", "menu_book", () => <Policy view="dictionary" />],
  ["computers", "חיבור מחשבים", "laptop_windows", () => <Computers />],
  ["employees", "עובדים", "badge", () => <Employees />],
];

export default function App() {
  const [signedIn, setSignedIn] = useState(!!getToken());
  const [tab, setTab] = useState("events");

  useEffect(() => {
    setUnauthorizedHandler(() => { setToken(null); setSignedIn(false); });   // session ended: back to the login
  }, []);

  if (!signedIn) return <Login onDone={() => setSignedIn(true)} />;

  async function logout() {
    try { await api.logout(); } catch { /* the session may already be gone */ }
    setToken(null);
    setSignedIn(false);
  }
  const render = NAV.find(([id]) => id === tab)[3];
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="top-part">
          <div className="brand">
            <img src={logo} alt="AgentGuard" />
            <div><div className="name">AgentGuard</div><div className="sub">קונסולת ניהול</div></div>
          </div>
          <nav className="nav" aria-label="ניווט ראשי">
            {NAV.map(([id, name, icon]) => (
              <button key={id} className={id === tab ? "active" : ""} aria-current={id === tab ? "page" : undefined} onClick={() => setTab(id)}>
                <Icon name={icon} />{name}
              </button>
            ))}
          </nav>
        </div>
        <div className="bottom-part">
          <div className="privacy"><Icon name="lock" /><span>לשרת מגיעים רק נתוני אירועים. תוכן ההודעות והקבצים לא יוצא ממחשב העובד.</span></div>
          <div className="me">
            <div className="who"><div className="avatar"><Icon name="person" /></div>מנהל המערכת</div>
            <button className="icon-btn" aria-label="יציאה מהמערכת" onClick={logout}><Icon name="logout" flip /></button>
          </div>
        </div>
      </aside>
      {render()}
    </div>
  );
}
