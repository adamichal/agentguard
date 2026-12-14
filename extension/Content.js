// Site-independent logic. Site details come from sites.js (AG_SITES, AG_GENERIC_BOX).

const AGENT_TIMEOUT_MS = 15000;   // no answer from the agent -> do NOT send
const HEALTH_TIMEOUT_MS = 15000;  // text box not found by then -> site adapter is broken

const log = (...a) => console.log("[AgentGuard]", ...a);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => (s || "").replace(/\s+/g, " ").trim();

const SITE = AG_SITES.find((s) =>
  s.hosts.some((h) => location.hostname === h || location.hostname.endsWith("." + h))
);

let busy = false;    // a message is being scanned right now
let bypass = false;  // the next send is ours, let it through

// ---------------------------------------------------------------- status badge
function setBadge(text, color) {
  const show = () => {
    let b = document.getElementById("ag-badge");
    if (!b) {
      b = document.createElement("div");
      b.id = "ag-badge";
      b.style.cssText =
        "position:fixed;bottom:12px;left:12px;z-index:2147483647;padding:6px 10px;" +
        "border-radius:6px;font:13px sans-serif;color:#fff;direction:rtl;pointer-events:none";
      document.body.appendChild(b);
    }
    b.textContent = "AgentGuard: " + text;
    b.style.background = { green: "#1a7f37", amber: "#b26b00", red: "#c62828" }[color] || "#444";
  };
  document.body ? show() : document.addEventListener("DOMContentLoaded", show, { once: true });
}

// ---------------------------------------------------------------- page helpers
function getText(el) {
  if (!el) return "";
  return el.value ?? el.innerText ?? "";
}

function boxFrom(el) {
  if (!el?.closest) return null;
  return el.closest(SITE.box) || el.closest(AG_GENERIC_BOX);
}

function findBox() {
  return document.querySelector(SITE.box) || boxFrom(document.activeElement);
}

function replaceText(box, text) {
  box.focus();
  if (box.tagName === "TEXTAREA") {
    box.select();
  } else {
    document.execCommand("selectAll");
  }
  document.execCommand("insertText", false, text);
}

async function resend(box) {
  bypass = true;
  try {
    await sleep(100);
    const form = box.closest("form");
    if (SITE.resend === "form" && form) {
      form.requestSubmit();
      await sleep(500);
      if (!norm(getText(box))) return;          // box emptied -> the site sent it
      log("requestSubmit did not send, clicking the send button");
    }
    const btn = document.querySelector(SITE.send);
    if (!btn) throw new Error("send button not found");
    btn.click();
    await sleep(100);
  } finally {
    bypass = false;
  }
}

function askAgent(text) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("agent timeout")), AGENT_TIMEOUT_MS);
    chrome.runtime
      .sendMessage({ type: "scan_text", app: SITE.app, text })
      .then(
        (reply) => { clearTimeout(timer); resolve(reply); },
        (err) => { clearTimeout(timer); reject(err); }
      );
  });
}

// ---------------------------------------------------------------- hold -> scan -> replace -> send
async function intercept(e, box) {
  if (bypass || !box) return;
  const text = getText(box);
  if (!norm(text)) return;

  e.preventDefault();
  e.stopImmediatePropagation();
  if (busy) return;                              // already scanning; swallow the repeat
  busy = true;
  log("held:", text);
  setBadge("בודק את ההודעה...", "amber");

  try {
    let reply;
    try {
      reply = await askAgent(text);
    } catch (err) {
      log("agent error:", err.message);
      setBadge("הסוכן לא זמין, ההודעה לא נשלחה", "red");
      return;
    }
    log("agent replied:", reply);

    if (reply?.decision !== "release") {
      setBadge("ההודעה בוטלה", "red");
      return;
    }

    replaceText(box, reply.text);
    if (norm(getText(box)) !== norm(reply.text)) {
      log("replace failed. box has:", getText(box));
      setBadge("החלפת הטקסט נכשלה, ההודעה לא נשלחה", "red");
      return;
    }

    await resend(box);
    log("sent:", reply.text);
    setBadge("פעיל", "green");
  } catch (err) {
    log("send error:", err.message);
    setBadge("השליחה נכשלה: " + err.message, "red");
  } finally {
    busy = false;
  }
}

// ---------------------------------------------------------------- files: hold -> scan -> swap -> re-dispatch
const FILE_TIMEOUT_MS = 30000;
const BLOCK_IMAGES = true;          // images are out of scope (no OCR) -> blocked
const ours = new WeakSet();         // events we dispatched ourselves; let them through

const names = (files) => files.map((f) => f.name);

async function fileToB64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

function b64ToFile(b64, name, mime) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new File([bytes], name, { type: mime });
}

function toDataTransfer(files) {
  const dt = new DataTransfer();
  files.forEach((f) => dt.items.add(f));
  return dt;
}

function askAgentFiles(files) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("agent timeout")), FILE_TIMEOUT_MS);
    chrome.runtime
      .sendMessage({ type: "scan_files", app: SITE.app, files })
      .then(
        (reply) => { clearTimeout(timer); resolve(reply); },
        (err) => { clearTimeout(timer); reject(err); }
      );
  });
}

// Returns the clean File[] to attach, or null = attach nothing.
async function scanFiles(files) {
  if (BLOCK_IMAGES && files.some((f) => f.type.startsWith("image/"))) {
    setBadge("תמונות לא נתמכות, הקובץ לא צורף", "red");
    return null;
  }
  setBadge(`בודק ${files.length} קבצים...`, "amber");
  try {
    const payload = await Promise.all(files.map(async (f) => ({
      name: f.name, mime: f.type, size: f.size, data_b64: await fileToB64(f),
    })));
    const reply = await askAgentFiles(payload);
    log("agent replied (files):", reply?.files?.map((f) => f.name));
    if (reply?.decision !== "release") {
      setBadge("הצירוף בוטל", "red");
      return null;
    }
    setBadge("פעיל", "green");
    return reply.files.map((f) => b64ToFile(f.data_b64, f.name, f.mime));
  } catch (err) {
    log("file scan error:", err.message);
    setBadge("הסוכן לא זמין, הקובץ לא צורף", "red");
    return null;
  }
}

function liveTarget(target) {
  return target?.isConnected ? target : (findBox() || document.body);
}

function clearDragHover(target, coords) {
  const ev = new DragEvent("dragleave", {
    bubbles: true, composed: true, ...coords,
  });
  liveTarget(target).dispatchEvent(ev);
}

// Try the configured ways in order. Canceled drop/paste events are treated as accepted.
function injectFiles(clean, firstWay, target, coords = {}) {
  const order = (SITE.inject || [firstWay, "drop", "paste", "input"])
    .filter((way, index, ways) => ways.indexOf(way) === index);

  for (const way of order) {
    if (way === "drop") {
      const ev = new DragEvent("drop", {
        bubbles: true, cancelable: true, composed: true, ...coords,
        dataTransfer: toDataTransfer(clean),
      });
      ours.add(ev);
      if (!liveTarget(target).dispatchEvent(ev)) return "drop";
    } else if (way === "paste") {
      const box = findBox();
      if (!box) continue;
      box.focus();
      const ev = new ClipboardEvent("paste", {
        bubbles: true, cancelable: true, composed: true,
        clipboardData: toDataTransfer(clean),
      });
      ours.add(ev);
      if (!box.dispatchEvent(ev)) return "paste";
    } else if (way === "input") {
      const input = (SITE.fileInput && document.querySelector(SITE.fileInput))
        || document.querySelector("input[type='file']:not([accept^='image'])")
        || document.querySelector("input[type='file']");
      if (!input) continue;
      input.files = toDataTransfer(clean).files;
      const ev = new Event("change", { bubbles: true });
      ours.add(ev);
      input.dispatchEvent(ev);
      return "input";
    }
  }
  return null;
}

// 1) file picker (<input type=file>)
function onFilePicked(e) {
  const input = e.target;
  if (input.type !== "file" || ours.has(e)) return;
  const files = [...input.files];
  if (!files.length) return;

  e.stopImmediatePropagation();               // the site never sees the original
  log("file picked (held):", names(files));

  scanFiles(files).then((clean) => {
    if (!clean) { input.value = ""; return; }
    input.files = toDataTransfer(clean).files;
    const ev = new Event("change", { bubbles: true });
    ours.add(ev);
    input.dispatchEvent(ev);
    log("file picked (released):", names(clean));
  });
}

// 2) drag and drop
function onDrop(e) {
  if (ours.has(e)) return;
  const files = [...(e.dataTransfer?.files || [])];   // must be copied now, not after await
  if (!files.length) return;

  e.preventDefault();
  e.stopImmediatePropagation();
  const { target, clientX, clientY } = e;
  clearDragHover(target, { clientX, clientY });
  log("file dropped (held):", names(files));

  scanFiles(files).then((clean) => {
    if (!clean) return;
    const way = injectFiles(clean, "drop", target, { clientX, clientY });
    if (way) {
      log(`file dropped (released via ${way}):`, names(clean));
    } else {
      log("file dropped: the site accepted none of the ways");
      setBadge("לא הצלחנו לצרף את הקובץ הנקי", "red");
    }
  });
}

// 3) paste (Ctrl+V of a copied file or screenshot)
function onPaste(e) {
  if (ours.has(e)) return;
  const files = [...(e.clipboardData?.files || [])];
  if (!files.length) return;                  // plain text paste: not handled here

  e.preventDefault();
  e.stopImmediatePropagation();
  const { target } = e;
  log("file pasted (held):", names(files));

  scanFiles(files).then((clean) => {
    if (!clean) return;
    const way = injectFiles(clean, "paste", target);
    if (way) {
      log(`file pasted (released via ${way}):`, names(clean));
    } else {
      log("file pasted: the site accepted none of the ways");
      setBadge("לא הצלחנו לצרף את הקובץ הנקי", "red");
    }
  });
}

// ---------------------------------------------------------------- early detection (self-check)
function reportStatus(ok, missing) {
  chrome.runtime
    .sendMessage({ type: "adapter_status", app: SITE.app, ok, missing, url: location.origin })
    .catch(() => {});
}

function healthCheck() {
  const start = Date.now();
  const tick = () => {
    if (document.querySelector(SITE.box)) {
      log("health: ok", SITE.checked ? "" : "(selectors not checked on this site yet)");
      setBadge(SITE.checked ? "פעיל" : "פעיל (סלקטורים לא נבדקו)", SITE.checked ? "green" : "amber");
      reportStatus(true, []);
      return;
    }
    if (Date.now() - start > HEALTH_TIMEOUT_MS) {
      log("health: BROKEN - text box not found with", SITE.box);
      setBadge("לא מוגן באתר הזה - תיבת הטקסט לא זוהתה", "red");
      reportStatus(false, ["box"]);
      return;
    }
    setTimeout(tick, 500);
  };
  tick();
}

// ---------------------------------------------------------------- listeners
function main() {
  if (!SITE) {
    log("no adapter for", location.hostname);
    return;
  }
  log("loaded for", SITE.app);
  healthCheck();

  // Enter (not Shift+Enter, not in the middle of typing with an IME)
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
    const box = boxFrom(e.target);
    if (box) intercept(e, box);
  }, true);

  // click on the send button
  document.addEventListener("click", (e) => {
    if (!e.target.closest?.(SITE.send)) return;
    intercept(e, findBox());
  }, true);

  // safety net: any form submit that carries a text box
  document.addEventListener("submit", (e) => {
    const box = e.target.querySelector?.(SITE.box) || e.target.querySelector?.(AG_GENERIC_BOX);
    if (box) intercept(e, box);
  }, true);

  // files: held, scanned and swapped before the site sees them
  document.addEventListener("change", onFilePicked, true);
  document.addEventListener("drop", onDrop, true);
  document.addEventListener("paste", onPaste, true);
}

main();