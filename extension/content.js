// Site-independent logic. Site details come from sites.js (AG_SITES, AG_GENERIC_BOX).

const AGENT_TIMEOUT_MS = 60000;   // no answer from the agent -> do NOT send
const HEALTH_TIMEOUT_MS = 15000;  // text box not found by then -> site adapter is broken

const log = (...a) => console.log("[AgentGuard]", ...a);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => (s || "").replace(/\s+/g, " ").trim();

const SITE = AG_SITES.find((s) =>
  s.hosts.some((h) => location.hostname === h || location.hostname.endsWith("." + h))
);

// ---------------------------------------------------------------- conversation id
// The id comes from the page URL (rule per site in sites.js). A new chat has none yet, so it
// gets a temporary "new:<uuid>" (one per new chat in this tab). Once the site gives the chat a
// real id, the first message after that also carries previous_conversation_id (the temporary
// id), exactly once, so the agent's vault can move the tokens over (contract 1.1).
const REBIND_WINDOW_MS = 180000;   // a real id that appears this long after our last message is a chat we opened, not the new one

let tempId = null;       // "new:<uuid>" of the chat we are in (null until the first message)
let lastSentId = null;   // conversation_id of the last message we sent
let lastSentAt = 0;
let rebindFrom = null;   // temporary id waiting to be reported with the real one
let urlId = null;        // the id currently in the URL (null on a new chat)
let firstLook = true;    // watchUrl() has not run yet in this page load

// The temporary id also survives a page reload (this tab only, ids only): without it the first answer could not be restored
// after a reload, and the second message would start the tokens again.
const REBIND_KEY = "ag-rebind";

function savedRebind(id) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(REBIND_KEY));
    return saved?.id === id && saved.from?.startsWith("new:") ? saved.from : null;
  } catch { return null; }
}

function saveRebind(value) {
  try {
    if (value) sessionStorage.setItem(REBIND_KEY, JSON.stringify(value));
    else sessionStorage.removeItem(REBIND_KEY);
  } catch { /* storage blocked: only the reload case is lost */ }
}

function idFromUrl() {
  const m = SITE.conversation && location.pathname.match(SITE.conversation);
  return m ? m[1] : null;
}

function watchUrl() {
  const id = idFromUrl();
  if (id === urlId) return;
  const wasNew = urlId === null;
  urlId = id;
  const justSent = bypass || Date.now() - lastSentAt < REBIND_WINDOW_MS;   // bypass: the URL can change while resend() still runs
  if (id && wasNew && lastSentId?.startsWith("new:") && justSent) {
    rebindFrom = lastSentId;          // our new chat just got its real id
    saveRebind({ id, from: lastSentId });
  } else {
    rebindFrom = id ? savedRebind(id) : null;   // some other chat, or our new chat after a reload
  }
  log("chat id:", wasNew ? "(new chat)" : "(other chat)", "->", id || "(new chat)", "| last sent:", lastSentId,
      "| sent", Math.round((Date.now() - lastSentAt) / 1000), "s ago | carry over from:", rebindFrom);
  if (!id) tempId = null;             // back to a new chat: next message gets a fresh temporary id
  if (!wasNew || !rebindFrom) {                   // another chat (not our new chat that just got its id)
    if (!firstLook) { sentLines.clear(); saveSent(); }   // the first look after a (re)load is the same chat: keep them
  }
  firstLook = false;
}

function nextConversation() {
  watchUrl();
  if (urlId) {
    return { conversation_id: urlId, previous_conversation_id: rebindFrom };
  }
  tempId ??= "new:" + crypto.randomUUID();
  return { conversation_id: tempId, previous_conversation_id: null };
}

// Until the second message moves the tokens to the real id, the agent still keeps them under the temporary one.
function restoreConversation() {
  watchUrl();
  if (urlId) return { conversation_id: rebindFrom ?? urlId };
  // ChatGPT shows the first answer before the URL gets the chat's id: the answer belongs to the new chat we just sent in
  // (its temporary id). Asking without an id let the agent guess by the tokens, and ID_001 is in many chats (29.12).
  if (tempId && lastSentId === tempId) return { conversation_id: tempId };
  return null;                       // no id: the agent restores nothing (it does not guess the chat)
}

if (SITE) setInterval(watchUrl, 1000);   // notice the moment the site gives a new chat its id

function markSent(conv) {
  lastSentId = conv.conversation_id;
  if (rebindFrom) saveRebind(null);
  rebindFrom = null;                  // reported once
}

// Called only after resend() succeeded. The site gives a new chat its real id after the message is
// really sent, so the rebind window must start here, not when the scan starts (a long scan plus
// employee approval could otherwise use up the window). A failed send never gets here.
function markDelivered() {
  lastSentAt = Date.now();
}

let busy = false;    // a message is being scanned right now
let bypass = false;  // the next send is ours, let it through

// ---------------------------------------------------------------- look: colours and icons (same tokens as the management console)
const AG_FONT = "Heebo,'Segoe UI',Arial,sans-serif";
// Material Symbols (outlined), path data only: nothing is loaded from the network.
const AG_ICONS = {"check_circle": "m421-298 283-283-46-45-237 237-120-120-45 45 165 166Zm59 218q-82 0-155-31.5t-127.5-86Q143-252 111.5-325T80-480q0-83 31.5-156t86-127Q252-817 325-848.5T480-880q83 0 156 31.5T763-763q54 54 85.5 127T880-480q0 82-31.5 155T763-197.5q-54 54.5-127 86T480-80Zm0-60q142 0 241-99.5T820-480q0-142-99-241t-241-99q-141 0-240.5 99T140-480q0 141 99.5 240.5T480-140Zm0-340Z", "warning": "m40-120 440-760 440 760H40Zm104-60h672L480-760 144-180Zm361.5-65.68q8.5-8.67 8.5-21.5 0-12.82-8.68-21.32-8.67-8.5-21.5-8.5-12.82 0-21.32 8.68-8.5 8.67-8.5 21.5 0 12.82 8.68 21.32 8.67 8.5 21.5 8.5 12.82 0 21.32-8.68ZM454-348h60v-224h-60v224Zm26-122Z", "error": "M503.5-289.48q9.5-9.48 9.5-23.5t-9.48-23.52q-9.48-9.5-23.5-9.5t-23.52 9.48q-9.5 9.48-9.5 23.5t9.48 23.52q9.48 9.5 23.5 9.5t23.52-9.48ZM453-433h60v-253h-60v253Zm27.27 353q-82.74 0-155.5-31.5Q252-143 197.5-197.5t-86-127.34Q80-397.68 80-480.5t31.5-155.66Q143-709 197.5-763t127.34-85.5Q397.68-880 480.5-880t155.66 31.5Q709-817 763-763t85.5 127Q880-563 880-480.27q0 82.74-31.5 155.5Q817-252 763-197.68q-54 54.31-127 86Q563-80 480.27-80Zm.23-60Q622-140 721-239.5t99-241Q820-622 721.19-721T480-820q-141 0-240.5 98.81T140-480q0 141 99.5 240.5t241 99.5Zm-.5-340Z", "attach_file": "M728-326q0 103-72.18 174.5-72.17 71.5-175 71.5Q378-80 305.5-151.5T233-326v-380q0-72.5 51.5-123.25T408-880q72 0 123.5 50.75T583-706v360q0 42-30 72t-72.5 30q-42.5 0-72.5-29.67-30-29.68-30-72.33v-370h60v370q0 17 12.5 29.5t30.64 12.5q18.14 0 30-12.5T523-346v-360q0-48-33.5-81t-81.71-33q-48.21 0-81.5 33.06T293-706v380q0 78 54.97 132T481-140q77.92 0 132.46-54Q668-248 668-326v-390h60v390Z", "close": "m249-207-42-42 231-231-231-231 42-42 231 231 231-231 42 42-231 231 231 231-42 42-231-231-231 231Z"};
function agIcon(name, size = 16) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 -960 960 960");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("fill", "currentColor");
  svg.setAttribute("aria-hidden", "true");
  svg.style.cssText = "flex-shrink:0";
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", AG_ICONS[name]);
  svg.appendChild(path);
  return svg;
}
const AG_BADGE = {
  green: { bg: "#E6F4EF", fg: "#084C37", border: "#B7DFD1", icon: "check_circle" },
  amber: { bg: "#FEF3C7", fg: "#6E3900", border: "#F3D99B", icon: "warning" },
  red:   { bg: "#FEE2E2", fg: "#93000E", border: "#F5B7B8", icon: "error" },
};

// ---------------------------------------------------------------- status badge
// The user can drag the badge. The place is kept per site as a fraction of the free space (0,0 = top left, 1,1 = bottom
// right), so it stays on the screen whatever the window size and the text length are. null: never moved, the default corner.
const BADGE_POS_KEY = "ag-badge-pos";
const BADGE_GAP = 6;               // px between the badge and the held files

let badgePos = null;
try {
  const p = JSON.parse(localStorage.getItem(BADGE_POS_KEY));
  if ([p?.x, p?.y].every((n) => n >= 0 && n <= 1)) badgePos = { x: p.x, y: p.y };
} catch { /* storage blocked or bad value: the default corner */ }

// Puts the badge, and the list of held files next to it, where the user left the badge.
function placeBadge() {
  if (!badgePos) return;
  const { x, y } = badgePos;
  const across = { left: `${x * 100}%`, right: "auto", width: "max-content" };
  const badge = document.getElementById("ag-badge");
  if (!badge) return;
  Object.assign(badge.style, across, {
    top: `${y * 100}%`, bottom: "auto", transform: `translate(${-x * 100}%, ${-y * 100}%)`,
  });
  const files = document.getElementById("ag-files");
  if (!files) return;
  const h = badge.offsetHeight;
  const badgeTop = `${y} * (100% - ${h}px)`;
  const above = y >= 0.5;          // the files open towards the middle of the page
  Object.assign(files.style, across, {
    top: above ? "auto" : `calc(${badgeTop} + ${h + BADGE_GAP}px)`,
    bottom: above ? `calc(100% - ${badgeTop} + ${BADGE_GAP}px)` : "auto",
    transform: `translateX(${-x * 100}%)`,
  });
}

function makeDraggable(badge) {
  Object.assign(badge.style, { pointerEvents: "auto", cursor: "grab", touchAction: "none", userSelect: "none" });
  badge.title = "אפשר לגרור למקום אחר";
  let grab = null;                 // where inside the badge the pointer holds it
  badge.addEventListener("mousedown", (e) => e.preventDefault());   // the message box keeps the focus
  badge.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    const r = badge.getBoundingClientRect();
    grab = { dx: e.clientX - r.left, dy: e.clientY - r.top };
    badge.setPointerCapture(e.pointerId);
    badge.style.cursor = "grabbing";
  });
  badge.addEventListener("pointermove", (e) => {
    if (!grab) return;
    const part = (at, free) => (free > 0 ? Math.min(1, Math.max(0, at / free)) : 0);
    badgePos = {
      x: part(e.clientX - grab.dx, document.documentElement.clientWidth - badge.offsetWidth),
      y: part(e.clientY - grab.dy, document.documentElement.clientHeight - badge.offsetHeight),
    };
    placeBadge();
  });
  const drop = () => {
    if (!grab) return;
    grab = null;
    badge.style.cursor = "grab";
    try {
      if (badgePos) localStorage.setItem(BADGE_POS_KEY, JSON.stringify(badgePos));
    } catch { /* storage blocked: the place is kept until the page is closed */ }
  };
  badge.addEventListener("pointerup", drop);
  badge.addEventListener("pointercancel", drop);
  placeBadge();
}

function setBadge(text, color) {
  const show = () => {
    let b = document.getElementById("ag-badge");
    if (!b) {
      b = document.createElement("div");
      b.id = "ag-badge";
      b.style.cssText =
        "position:fixed;bottom:12px;left:12px;z-index:2147483647;display:inline-flex;align-items:center;gap:8px;" +
        "padding:6px 12px;border-radius:9999px;border:1px solid transparent;font:500 13px/20px " + AG_FONT + ";" +
        "box-shadow:0 1px 3px rgba(11,28,22,.12);direction:rtl;pointer-events:none";
      document.body.appendChild(b);
      makeDraggable(b);
    }
    const look = AG_BADGE[color] || { bg: "#E4EAE7", fg: "#131E19", border: "#D4DDD9", icon: "check_circle" };
    b.replaceChildren(agIcon(look.icon, 16), document.createTextNode("AgentGuard: " + text));
    b.style.background = look.bg;
    b.style.color = look.fg;
    b.style.borderColor = look.border;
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

const visible = (el) => !!el && el.getClientRects().length > 0;

// The site's own selector may be stale. A click on our own button also takes the focus away from the box, so the focused
// element is not enough: look for a visible text box inside a form (the message box), the last one on the page.
function findBox() {
  return document.querySelector(SITE.box)
    || [...document.querySelectorAll("form")].flatMap((f) => [...f.querySelectorAll(AG_GENERIC_BOX)]).filter(visible).pop()
    || boxFrom(document.activeElement);
}

// The site's send button, or (stale selector) the one that looks like it in the form of a text box.
function sendButtonFrom(el) {
  const known = el?.closest?.(SITE.send);
  if (known) return known;
  const btn = el?.closest?.(AG_GENERIC_SEND);
  return btn?.closest("form")?.querySelector(AG_GENERIC_BOX) ? btn : null;
}

function findSendButton(box) {
  return document.querySelector(SITE.send)
    || [...(box?.closest("form")?.querySelectorAll(AG_GENERIC_SEND) || [])].filter(visible).pop() || null;
}

// The box that belongs to a send button: the one in the same form (an "edit message" box is not the
// main one), else the site's box, else the focused one.
function boxForButton(btn) {
  const form = btn.closest("form");
  return form?.querySelector(SITE.box) || form?.querySelector(AG_GENERIC_BOX) || findBox();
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
async function waitForSendButton(box) {
  for (let i = 0; i < 40; i++) {
    const btn = findSendButton(box);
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
    const btn = await waitForSendButton(box);
    if (!btn) throw new Error("send button not found or still disabled");
    btn.click();
    await sleep(100);
  } finally {
    bypass = false;
  }
}

const APP_LABEL = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini" };

// Files the agent cannot scan (type outside the contract, or an image) are not blocked.
// The user is told, and must approve explicitly before they go to the AI as they are.
function confirmUnscanned(unscanned) {
  return new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.id = "ag-confirm";
    overlay.setAttribute("role", "alertdialog");
    overlay.style.cssText =
      "position:fixed;inset:0;z-index:2147483647;background:rgba(11,28,22,.45);display:flex;" +
      "align-items:center;justify-content:center;direction:rtl;font:15px/24px " + AG_FONT;

    const card = document.createElement("div");
    card.style.cssText =
      "background:#fff;color:#131E19;border:1px solid #D4DDD9;border-radius:16px;overflow:hidden;max-width:460px;" +
      "width:calc(100vw - 48px);box-shadow:0 8px 30px rgba(11,28,22,.25)";

    const title = document.createElement("div");
    title.textContent = unscanned.length === 1
      ? "קובץ אחד לא נבדק על ידי AgentGuard"
      : `${unscanned.length} קבצים לא נבדקו על ידי AgentGuard`;
    title.style.cssText =
      "display:flex;align-items:center;gap:10px;padding:16px 20px;border-bottom:1px solid #D4DDD9;" +
      "font-weight:600;font-size:17px;line-height:24px;color:#904D00";
    title.prepend(agIcon("warning", 22));

    const body = document.createElement("div");
    body.textContent =
      "סוג הקובץ אינו נתמך בבדיקה, ולכן לא זוהה בו מידע רגיש. " +
      `אם תאשרו, הוא יישלח ל-${APP_LABEL[SITE.app] || "כלי ה-AI"} כמו שהוא, בלי שינוי.`;
    body.style.cssText = "padding:16px 20px 12px;line-height:1.5;color:#4B5953;font-size:14px";

    const list = document.createElement("ul");
    list.style.cssText =
      "margin:0 20px 16px;padding:8px 12px;list-style:none;max-height:124px;overflow:auto;border:1px solid #D4DDD9;" +
      "border-radius:8px;background:#EDF1EF;font:12px/18px 'JetBrains Mono',Consolas,monospace";
    for (const f of unscanned) {
      const li = document.createElement("li");
      li.textContent = f.name;
      li.style.cssText = "direction:ltr;text-align:right;word-break:break-all";
      list.appendChild(li);
    }

    const buttons = document.createElement("div");
    buttons.style.cssText =
      "display:flex;gap:10px;justify-content:flex-start;padding:14px 20px;border-top:1px solid #D4DDD9;background:#EDF1EF";
    const mk = (label, css) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.style.cssText =
        "min-height:38px;border-radius:8px;padding:8px 18px;cursor:pointer;font:500 14px/20px " + AG_FONT + ";" + css;
      return b;
    };
    const cancel = mk("בטל שליחה", "background:#0F7B5A;color:#fff;border:1px solid #0F7B5A");     // the safe choice is the default
    const send = mk("שלח בכל זאת", "background:#fff;color:#131E19;border:1px solid #D4DDD9");

    const done = (answer) => {
      document.removeEventListener("keydown", onKey, true);
      overlay.remove();
      resolve(answer);
    };
    const onKey = (ev) => {
      if (ev.key === "Escape") { ev.preventDefault(); ev.stopImmediatePropagation(); done(false); }
    };
    document.addEventListener("keydown", onKey, true);
    cancel.addEventListener("click", () => done(false));
    send.addEventListener("click", () => done(true));
    overlay.addEventListener("click", (ev) => { if (ev.target === overlay) done(false); });

    buttons.append(cancel, send);
    card.append(title, body, list, buttons);
    overlay.appendChild(card);
    document.body.appendChild(overlay);
    cancel.focus();
  });
}

const STAGE_LABEL = {
  receiving: "מעביר לבדיקה...",
  scanning: "בודק את הטקסט והקבצים...",
  waiting_for_employee: "ממתין לאישור שלך...",
  preparing: "מכין את הקבצים הנקיים...",
};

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
  log("held: text chars", norm(text).length, "files", files.length);
  try {
    const scannable = files.filter(isScannable);
    const unscanned = files.filter((f) => !isScannable(f));

    if (unscanned.length && !(await confirmUnscanned(unscanned))) {
      log("user cancelled: unscanned files", unscanned.length);
      setBadge("השליחה בוטלה; הקבצים נשארו ברשימה", "amber");
      return;                                    // nothing was sent; the held files stay so the user can remove them
    }

    let reply = { decision: "release", text: null, files: [] };
    if (norm(text) || scannable.length) {        // unscanned files alone never need the agent
      setBadge("בודק את הטקסט והקבצים...", "amber");
      try {
        const conversation = nextConversation();
        log("scan in chat:", conversation.conversation_id, "| previous:", conversation.previous_conversation_id);
        markSent(conversation);
        reply = await AG_CLIENT.scan({
          app: SITE.app,
          conversation,
          text: norm(text) ? text : null,         // null: files only, no message typed
          files: scannable,
          onProgress: (p) => setBadge(STAGE_LABEL[p.stage] || "בודק...", "amber"),
        });
      } catch (err) {
        log("agent error:", err.code, err.message);
        setBadge("הסוכן לא זמין, ההודעה לא נשלחה", "red");
        return;
      }
    }
    log("agent replied:", reply.decision, "files", reply.files.length);

    if (reply.decision !== "release") {
      dropPending(files.length);
      setBadge("ההודעה בוטלה", "red");
      return;
    }

    const cleanFiles = [...reply.files, ...unscanned];   // approved-as-is files travel unchanged
    const replyText = reply.text ?? text;        // null: the agent changed no text, keep what the user typed
    if (norm(text) || norm(replyText)) replaceText(box, replyText);   // file-only: nothing to replace
    if (norm(getText(box)) !== norm(replyText)) {
      log("replace failed");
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
      log(`clean files attached via ${way}:`, cleanFiles.length);
      await sleep(500);
    }

    rememberSent(replyText);
    await resend(box, !!norm(replyText));
    markDelivered();                             // the site got the message: start the rebind window now, not before the scan
    log("sent: text chars", norm(replyText).length);
    setBadge("פעיל", "green");
  } catch (err) {
    log("send error:", err.message);
    setBadge("השליחה נכשלה: " + err.message, "red");
  } finally {
    busy = false;
  }
}

// ---------------------------------------------------------------- files: hold locally until text and files can be sent together
const BLOCK_IMAGES = false;         // true: refuse images outright. false: treat them like any unscanned file (warn + approve)
const ours = new WeakSet();         // events we dispatched ourselves; let them through
const pendingFiles = [];

const names = (files) => files.map((f) => f.name);

// Can the agent read this file? Images never can: there is no OCR.
const isScannable = (file) => !file.type.startsWith("image/") && !!AG_CLIENT.fileType(file);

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
      "align-items:flex-start;gap:6px;max-width:calc(100vw - 24px);direction:rtl;font:13px " + AG_FONT;
    document.body.appendChild(bar);
    placeBadge();
  }
  const sendBtn = document.createElement("button");   // the site's own button stays disabled while the box is empty
  sendBtn.type = "button";
  sendBtn.id = "ag-send-only";
  sendBtn.textContent = "שלח בלי להוסיף פרומפט";
  sendBtn.style.cssText =
    "border:0;border-radius:9999px;padding:5px 12px;background:#0F7B5A;color:#fff;cursor:pointer;font:500 12px/18px " + AG_FONT;
  sendBtn.addEventListener("click", (ev) => {
    const box = findBox();
    if (box) intercept(ev, box);
    else setBadge("תיבת הטקסט לא זוהתה, ההודעה לא נשלחה", "red");
  });
  bar.replaceChildren(sendBtn, ...pendingFiles.map((file) => {
    const chip = document.createElement("span");
    const ok = isScannable(file);
    chip.style.cssText = "display:inline-flex;align-items:center;gap:6px;border-radius:6px;padding:4px 10px;" +
      "font:500 12px/18px " + AG_FONT + ";" + (ok
        ? "background:#EDF1EF;color:#131E19;border:1px solid #D4DDD9"
        : "background:#FEF3C7;color:#6E3900;border:1px solid #E5B95C");
    chip.title = ok ? "" : "סוג קובץ שאינו נתמך: לא ייבדק, ושליחתו תדרוש אישור";
    chip.replaceChildren(agIcon(ok ? "attach_file" : "warning", 14), document.createTextNode(file.name));
    chip.firstChild.style.color = ok ? "#0F7B5A" : "#904D00";
    const x = document.createElement("button");
    x.type = "button";
    x.appendChild(agIcon("close", 14));
    x.title = "הסר";
    x.setAttribute("aria-label", "הסר");
    x.style.cssText = "display:inline-flex;border:0;background:none;cursor:pointer;padding:0;color:#B91D20";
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
  syncSendOnly();
}

// "Send without adding a prompt" only makes sense while the box is empty. Once there is text, the normal send (Enter or the
// site's own button) is intercepted and scans the text together with the held files, so the extra button is hidden.
function syncSendOnly() {
  const btn = document.getElementById("ag-send-only");
  if (!btn) return;
  const box = findBox();
  btn.style.display = box && norm(getText(box)) ? "none" : "";
}

function holdFiles(files) {
  if (busy) {
    setBadge("לא ניתן להוסיף קבצים בזמן בדיקה; יש לנסות שוב לאחר מכן", "amber");
    return false;
  }
  if (BLOCK_IMAGES && files.some((f) => f.type.startsWith("image/"))) {
    setBadge("תמונות לא נתמכות, הקובץ לא צורף", "red");
    return false;
  }
  pendingFiles.push(...files);
  renderChips();
  const unscanned = pendingFiles.filter((f) => !isScannable(f)).length;
  setBadge(
    `${pendingFiles.length} קבצים ממתינים לשליחה עם הטקסט` +
      (unscanned ? ` (${unscanned} לא ייבדקו)` : ""),
    unscanned ? "red" : "amber",
  );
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
  if (holdFiles(files)) log("file picked (held locally):", files.length);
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
  if (holdFiles(files)) log("file dropped (held locally):", files.length);
}

// 3) paste (Ctrl+V of a copied file or screenshot)
function onPaste(e) {
  if (ours.has(e)) return;
  const files = [...(e.clipboardData?.files || [])];
  if (!files.length) return;                  // plain text paste: not handled here

  e.preventDefault();
  e.stopImmediatePropagation();
  if (holdFiles(files)) log("file pasted (held locally):", files.length);
}

// ---------------------------------------------------------------- restore the AI's answer
// The AI answers with tokens (PERSON_001 ...). Once the answer stops changing, the text nodes that
// hold a token go to the agent (restore_text) and are replaced with the original values, in the page
// only. Nothing is logged and nothing leaves the machine except to the local agent.
// = TOKEN_REGEX in the contracts, plus the spellings the vault also restores: any letter case, PERSON\_001 (Markdown),
// PERSON 001 / PERSON-001, and a Hebrew prefix right before it (לPERSON_001).
const TOKEN_RE = /(?<![A-Za-z0-9])(?:PERSON|ORG|LOC|PROJECT|ID|CARD|IBAN|ACCOUNT|PHONE|EMAIL|TERM)(?:\\?_|[ \u00a0-])[0-9]{3,}(?![0-9])/i;
const RESTORE_QUIET_MS = 1200;      // the answer is still streaming until the page is quiet this long
let restoreTimer = null;
let restoring = false;
const tried = new WeakMap();      // text node -> the text we last sent for it
const triedSplit = new WeakMap(); // first text node of a split token -> what we last asked for it

// Editable text is never touched (the message box, an editable draft inside an answer): the site saves what changes there,
// so the original values would leave the machine. There the employee uses the restore window.
const EDITABLE = "[contenteditable]:not([contenteditable='false']), textarea, input";
const USER_MESSAGE = "[data-message-author-role='user'], [data-message-role='user'], [data-testid='user-message'], user-query, " +
  "[data-turn='user'], .user-message-bubble-color";
const SPEAKER = "[data-message-author-role], [data-message-role], [data-turn]";

// The nearest element that names who wrote the text decides: only the AI's own text is restored (issue #51: after a reload
// the user's bubble was restored and showed the real name).
function isUserText(el) {
  if (!el) return false;
  if (el.closest(USER_MESSAGE)) return true;
  const who = el.closest(SPEAKER);
  if (!who) return false;
  const role = who.getAttribute("data-message-author-role") ?? who.getAttribute("data-message-role") ?? who.getAttribute("data-turn");
  return role != null && role !== "assistant";
}

// Lines of the messages we sent: they stay as they were sent, also when only the fallback works. Kept for this tab
// (sessionStorage) so a reload does not forget them (issue #51). They hold tokens only, never an original value.
const SENT_KEY = "ag-sent-lines";
const sentLines = new Set(loadSent());

function loadSent() {
  try { return JSON.parse(sessionStorage.getItem(SENT_KEY)) || []; } catch { return []; }
}

function saveSent() {
  try { sessionStorage.setItem(SENT_KEY, JSON.stringify([...sentLines].slice(-200))); } catch { /* storage blocked */ }
}

function rememberSent(text) {
  for (const line of (text || "").split("\n")) if (TOKEN_RE.test(line)) sentLines.add(norm(line));
  saveSent();
}

function tokenNodes(roots) {
  const out = new Set();
  for (const root of roots) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (!TOKEN_RE.test(n.nodeValue) || sentLines.has(norm(n.nodeValue))) continue;
      if (n.parentElement?.closest(`${EDITABLE}, script, style`) || isUserText(n.parentElement)) continue;
      out.add(n);
    }
  }
  return [...out];
}

// A token the page split over several text nodes (ChatGPT renders **PERSON_001** as <strong>PERSON</strong>_001, issue
// #51): no single node matches. The text of each block (paragraph, list item, cell...) is joined, and every token that
// crosses a node boundary is returned with the nodes and offsets it covers.
const BLOCK = "p, li, td, th, h1, h2, h3, h4, h5, h6, pre, blockquote, dd, dt, div";
const TOKEN_RE_ALL = new RegExp(TOKEN_RE.source, "gi");

function splitTokens(roots) {
  const groups = new Map();       // block element -> its text nodes, in order
  for (const root of roots) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const el = n.parentElement;
      if (!el || el.closest(`${EDITABLE}, script, style`) || isUserText(el)) continue;
      const block = el.closest(BLOCK) || root;
      if (!groups.has(block)) groups.set(block, []);
      groups.get(block).push(n);
    }
  }
  const out = [];
  for (const nodes of groups.values()) {
    if (nodes.length < 2) continue;
    const starts = [];
    let joined = "";
    for (const n of nodes) { starts.push(joined.length); joined += n.nodeValue; }
    if (sentLines.has(norm(joined))) continue;
    for (const m of joined.matchAll(TOKEN_RE_ALL)) {
      const from = m.index, to = m.index + m[0].length;
      const covered = [];
      nodes.forEach((n, i) => {
        const a = starts[i], b = a + n.nodeValue.length;
        if (b > from && a < to) covered.push({ node: n, from: Math.max(from - a, 0), to: Math.min(to - a, n.nodeValue.length) });
      });
      if (covered.length > 1) out.push({ token: m[0], parts: covered, texts: covered.map((c) => c.node.nodeValue) });
    }
  }
  return out;
}

// Puts the value where the token was: the first node gets it, the rest of the token is removed from the other nodes.
// Only when none of the nodes changed since they were read.
function replaceSplit(split, value) {
  if (split.parts.some((c, i) => !c.node.isConnected || c.node.nodeValue !== split.texts[i])) return false;
  split.parts.forEach((c, i) => {
    const t = c.node.nodeValue;
    c.node.nodeValue = t.slice(0, c.from) + (i === 0 ? value : "") + t.slice(c.to);
  });
  return true;
}

function answerRoots() {
  if (!SITE.answer) return [];
  const answers = document.querySelectorAll(SITE.answer);
  // The site changed its page and the answers are not recognised any more: look in the whole conversation area.
  return answers.length ? answers : document.querySelectorAll(AG_GENERIC_ANSWERS);
}

function answerTextNodes() {
  return tokenNodes(answerRoots());
}

async function restoreAnswers() {
  if (restoring) return;
  restoring = true;
  try {
    const conversation = restoreConversation();
    let asked = 0, replaced = 0;
    for (const node of answerTextNodes()) {
      const before = node.nodeValue;
      const key = (conversation?.conversation_id ?? "") + "\u0000" + before;
      if (tried.get(node) === key) continue;         // already asked about exactly this text in this chat
      tried.set(node, key);                          // the chat's id can still change (new chat): then ask again
      try {
        const res = await AG_CLIENT.restore({ app: SITE.app, text: before, conversation });
        asked++;
        replaced += res.replaced;
        if (res.replaced > 0 && node.isConnected && node.nodeValue === before) node.nodeValue = res.text;
      } catch (err) {
        log("restore failed:", err.code);     // the answer stays as the AI wrote it
        return;
      }
    }
    // Tokens split over several text nodes: ask for the token alone, then put the value back across the nodes.
    // Last first, so an earlier token's offsets in the same node stay right.
    for (const split of splitTokens(answerRoots()).reverse()) {
      const key = (conversation?.conversation_id ?? "") + "\u0000" + split.token + "\u0000" + split.texts.join("\u0001");
      if (triedSplit.get(split.parts[0].node) === key) continue;      // asked already, nothing changed since
      triedSplit.set(split.parts[0].node, key);
      try {
        const res = await AG_CLIENT.restore({ app: SITE.app, text: split.token, conversation });
        asked++;
        if (res.replaced > 0 && replaceSplit(split, res.text)) replaced += res.replaced;
      } catch (err) {
        log("restore failed:", err.code);
        return;
      }
    }
    if (asked) log("restore: texts", asked, "values", replaced);     // counts only
  } finally {
    restoring = false;
  }
}

function watchAnswers() {
  if (!SITE.answer) return;
  new MutationObserver(() => {
    clearTimeout(restoreTimer);
    restoreTimer = setTimeout(restoreAnswers, RESTORE_QUIET_MS);
  }).observe(document.documentElement, { childList: true, subtree: true, characterData: true });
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
      reportStatus(false, ["box"]);            // sites.js needs an update either way
      if (findBox()) {
        log("health: text box found only by the generic selector, not with", SITE.box);
        setBadge("פעיל (זיהוי כללי)", "amber");
        return;
      }
      log("health: BROKEN - text box not found with", SITE.box);
      setBadge("לא מוגן באתר הזה - תיבת הטקסט לא זוהתה", "red");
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
  watchAnswers();

  // Enter (not Shift+Enter, not in the middle of typing with an IME)
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
    const box = boxFrom(e.target);
    if (box) intercept(e, box);
  }, true);

  // click on the send button
  // Never let a send click through when we cannot find the text box: block it and say so.
  document.addEventListener("click", (e) => {
    const btn = sendButtonFrom(e.target);
    if (!btn || bypass) return;
    const box = boxForButton(btn);
    if (!box) {
      e.preventDefault();
      e.stopImmediatePropagation();
      setBadge("תיבת הטקסט לא זוהתה, ההודעה לא נשלחה", "red");
      return;
    }
    intercept(e, box);
  }, true);

  // TODO: a form submit with no recognized text box (SITE.box / AG_GENERIC_BOX) still goes out unscanned.
  // Not blocked on purpose: blocking every such form would break unrelated forms (search, login).
  // Decide how to tell a chat form from other forms, then block and show the red badge like the send click.
  // safety net: any form submit that carries a text box
  document.addEventListener("submit", (e) => {
    const box = e.target.querySelector?.(SITE.box) || e.target.querySelector?.(AG_GENERIC_BOX);
    if (box) intercept(e, box);
  }, true);

  // files: held locally, sent with text to the agent, then clean copies are attached
  document.addEventListener("change", onFilePicked, true);
  document.addEventListener("drop", onDrop, true);
  document.addEventListener("paste", onPaste, true);

  // the "send without a prompt" button follows what is in the box (typing, clearing, the site emptying it after a send)
  document.addEventListener("input", syncSendOnly, true);
  document.addEventListener("keyup", syncSendOnly, true);
  setInterval(syncSendOnly, 500);
}

main();