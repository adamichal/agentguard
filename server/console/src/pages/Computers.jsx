import React from "react";
import { PageHeader } from "../ui.jsx";
import Codes from "./Codes.jsx";
import Devices from "./Devices.jsx";

export default function Computers() {
  return (
    <main className="page">
      <PageHeader title="חיבור מחשבים">חיבור עמדות Windows של עובדי המשרד באמצעות קוד חד-פעמי.</PageHeader>
      <Codes />
      <Devices />
    </main>
  );
}
