import React, { useEffect, useState } from "react";
import { api, getToken, setToken, setUnauthorizedHandler } from "./api.js";
import Login from "./pages/Login.jsx";
import Policy from "./pages/Policy.jsx";
import Codes from "./pages/Codes.jsx";
import Employees from "./pages/Employees.jsx";
import Devices from "./pages/Devices.jsx";
import Events from "./pages/Events.jsx";

const TABS = [
  ["policy", "מדיניות ומילון", Policy],
  ["codes", "קודי הרשמה", Codes],
  ["employees", "עובדים", Employees],
  ["devices", "מכשירים", Devices],
  ["events", "אירועים", Events],
];

export default function App() {
  const [signedIn, setSignedIn] = useState(!!getToken());
  const [tab, setTab] = useState("policy");

  useEffect(() => {
    setUnauthorizedHandler(() => { setToken(null); setSignedIn(false); });   // session ended: back to the login
  }, []);

  if (!signedIn) return <Login onDone={() => setSignedIn(true)} />;

  const Page = TABS.find(([id]) => id === tab)[2];
  async function logout() {
    try { await api.logout(); } catch { /* the session may already be gone */ }
    setToken(null);
    setSignedIn(false);
  }
  return (
    <div className="shell">
      <header className="top">
        <h1>AgentGuard</h1>
        <nav>
          {TABS.map(([id, name]) => (
            <button key={id} className={id === tab ? "tab active" : "tab"} onClick={() => setTab(id)}>{name}</button>
          ))}
        </nav>
        <button className="link" onClick={logout}>התנתקות</button>
      </header>
      <main><Page /></main>
    </div>
  );
}
