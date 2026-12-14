// Site-independent logic. Site details come from sites.js (AG_SITES, AG_GENERIC_BOX).

const AGENT_TIMEOUT_MS = 60000;   // no answer from the agent -> do NOT send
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

// The site enables its send button only after it registered the attachment.
async function waitForSendButton() {
  for (let i = 0; i < 40; i++) {
    const btn = document.querySelector(SITE.send);
    if (btn && !btn.disabled && btn.getAttribute("aria-disabled") !== "true") return btn;
    await sleep(250);
  }
  return null;
}

async function resend(box, hasText) {
  bypass = true;
  try {
    await sleep(100);
    const form = box.closest("form");
    if (hasText && SITE.resend === "form" && form) {
      form.requestSubmit();
      await sleep(500);
      if (!norm(getText(box))) return;          // box emptied -> the site sent it
      log("requestSubmit did not send, clicking the send button");
    }
    const btn = await waitForSendButton();
    if (!btn) throw new Error("send button not found or still disabled");
    btn.click();
    await sleep(100);
  } finally {
    bypass = false;
  }
}

function askAgent(request) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("agent timeout")), AGENT_TIMEOUT_MS);
    chrome.runtime
      .sendMessage({ type: "agent_scan", request })
      .then(
        (reply) => {
          clearTimeout(timer);
          if (AG_AGENT_CONTRACT.isError(reply, request.req_id)) {
            reject(new Error(reply.message));
          } else if (!AG_AGENT_CONTRACT.isResponse(reply, request)) {
            reject(new Error("invalid agent response"));
          } else {
            resolve(reply);
          }
        },
        (err) => { clearTimeout(timer); reject(err); }
      );
  });
}

// ---------------------------------------------------------------- hold -> scan -> replace -> send
async function intercept(e, box) {
  if (bypass || !box) return;
  const text = getText(box);
  if (!norm(text) && pendingFiles.length === 0) return;

  e.preventDefault();
  e.stopImmediatePropagation();
  if (busy) return;                              // already scanning; swallow the repeat
  busy = true;
  const files = pendingFiles.slice();
  log("held:", text, "files:", names(files));
  setBadge("בודק את הטקסט והקבצים...", "amber");

  try {
    const request = {
      v: AG_AGENT_CONTRACT.version,
      type: "scan_request",
      req_id: crypto.randomUUID(),
      app: SITE.app,
      text,
      files: await Promise.all(files.map(async (file) => ({
        name: file.name,
        mime: file.type || "application/octet-stream",
        size: file.size,
        data_b64: await fileToB64(file),
      }))),
    };

    let reply;
    try {
      reply = await askAgent(request);
    } catch (err) {
      log("agent error:", err.message);
      setBadge("הסוכן לא זמין, ההודעה לא נשלחה", "red");
      return;
    }
    log("agent replied:", reply.decision, "files:", names(reply.files));

    if (reply.decision !== "release") {
      dropPending(files.length);
      setBadge("ההודעה בוטלה", "red");
      return;
    }

    const cleanFiles = reply.files.map((file) =>
      b64ToFile(file.data_b64, file.name, file.mime)
    );
    if (norm(text) || norm(reply.text)) replaceText(box, reply.text);   // file-only: nothing to replace
    if (norm(getText(box)) !== norm(reply.text)) {
      log("replace failed. box has:", getText(box));
      if (norm(text)) replaceText(box, text);    // roll back: the user's own text returns
      setBadge("החלפת הטקסט נכשלה, ההודעה לא נשלחה", "red");
      return;
    }

    if (cleanFiles.length) {
      const way = injectFiles(cleanFiles, "input", box);
      if (!way) {
        if (norm(getText(box)) !== norm(text)) replaceText(box, text);   // roll back: original text, original files still pending
        setBadge("הקובץ הנקי לא צורף, ההודעה לא נשלחה; אפשר לנסות שוב", "red");
        return;
      }
      dropPending(files.length);
      log(`clean files attached via ${way}:`, names(cleanFiles));
      await sleep(500);
    }

    await resend(box, !!norm(reply.text));
    log("sent:", reply.text);
    setBadge("פעיל", "green");
  } catch (err) {
    log("send error:", err.message);
    setBadge("השליחה נכשלה: " + err.message, "red");
  } finally {
    busy = false;
  }
}

// ---------------------------------------------------------------- files: hold locally until text and files can be sent together
const BLOCK_IMAGES = true;          // images are out of scope (no OCR) -> blocked
const ours = new WeakSet();         // events we dispatched ourselves; let them through
const pendingFiles = [];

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

function dropPending(count) {
  pendingFiles.splice(0, count);
  renderChips();
}

// Our own list of held files, so the user sees them and can remove one with the x.
function renderChips() {
  let bar = document.getElementById("ag-files");
  if (!pendingFiles.length) { bar?.remove(); return; }
  if (!bar) {
    bar = document.createElement("div");
    bar.id = "ag-files";
    bar.style.cssText =
      "position:fixed;bottom:48px;left:12px;z-index:2147483647;display:flex;flex-direction:column;" +
      "align-items:flex-start;gap:6px;max-width:calc(100vw - 24px);direction:rtl;font:13px sans-serif";
    document.body.appendChild(bar);
  }
  const sendBtn = document.createElement("button");   // the site's own button stays disabled while the box is empty
  sendBtn.type = "button";
  sendBtn.textContent = "שלח בלי להוסיף פרומפט";
  sendBtn.style.cssText = "border:0;border-radius:14px;padding:3px 12px;background:#1a7f37;color:#fff;cursor:pointer";
  sendBtn.addEventListener("click", (ev) => {
    const box = findBox();
    if (box) intercept(ev, box);
  });
  bar.replaceChildren(sendBtn, ...pendingFiles.map((file) => {
    const chip = document.createElement("span");
    chip.style.cssText = "background:#fff;color:#222;border:1px solid #999;border-radius:14px;padding:3px 10px";
    chip.textContent = "📎 " + file.name + " ";
    const x = document.createElement("button");
    x.type = "button";
    x.textContent = "×";
    x.title = "הסר";
    x.style.cssText = "border:0;background:none;cursor:pointer;font-size:15px;color:#c62828";
    x.addEventListener("click", (ev) => {
      ev.stopPropagation();
      if (busy) return;
      const i = pendingFiles.indexOf(file);
      if (i >= 0) pendingFiles.splice(i, 1);
      renderChips();
    });
    chip.appendChild(x);
    return chip;
  }));
}

function holdFiles(files) {
  if (busy) {
    setBadge("לא ניתן להוסיף קבצים בזמן בדיקה; נסי שוב לאחר מכן", "amber");
    return false;
  }
  if (BLOCK_IMAGES && files.some((f) => f.type.startsWith("image/"))) {
    setBadge("תמונות לא נתמכות, הקובץ לא צורף", "red");
    return false;
  }
  pendingFiles.push(...files);
  renderChips();
  setBadge(`${pendingFiles.length} קבצים ממתינים לשליחה עם הטקסט`, "amber");
  return true;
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

// Dispatch clean files through the site's configured upload path.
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

  e.stopImmediatePropagation();
  input.value = "";
  if (holdFiles(files)) log("file picked (held locally):", names(files));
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
  if (holdFiles(files)) log("file dropped (held locally):", names(files));
}

// 3) paste (Ctrl+V of a copied file or screenshot)
function onPaste(e) {
  if (ours.has(e)) return;
  const files = [...(e.clipboardData?.files || [])];
  if (!files.length) return;                  // plain text paste: not handled here

  e.preventDefault();
  e.stopImmediatePropagation();
  if (holdFiles(files)) log("file pasted (held locally):", names(files));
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

  // files: held locally, sent with text to the agent, then clean copies are attached
  document.addEventListener("change", onFilePicked, true);
  document.addEventListener("drop", onDrop, true);
  document.addEventListener("paste", onPaste, true);
}

main();