// Runs the REAL content.js on a fake page: which conversation id a restore request carries in a new chat.
// Usage: node extension_new_chat.mjs  (cwd = repo root)  - exits non-zero on failure.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const EXT = path.resolve("extension");

const reloadable = () => {               // sessionStorage: shared by the page before and after a reload
  const m = new Map();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) };
};

function openPage(pathname, sessionStorage = reloadable()) {
  const asked = [];                       // restore requests, in order
  const texts = [];                       // the texts they asked about
  const dom = { answers: 1 };             // how many elements the site's own answer selector finds
  const answers = [];                     // text nodes of the AI's answers
  const location = { hostname: "claude.ai", origin: "https://claude.ai", pathname };
  const sendOnly = { style: { display: "" } };      // the "send without a prompt" button
  const ctx = vm.createContext({
    console: { log() {} }, crypto, location, sessionStorage, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
    NodeFilter: { SHOW_TEXT: 4 },
    MutationObserver: class { observe() {} },
    chrome: { runtime: { sendMessage: async () => {} } },
    document: {
      body: null, documentElement: {}, addEventListener() {}, querySelector: () => null,
      getElementById: (id) => (id === "ag-send-only" ? sendOnly : null),
      querySelectorAll: (sel) => (sel === "form" ? [] : sel.startsWith("main") || dom.answers ? [{}] : []),
      createTreeWalker: () => { let i = 0; return { nextNode: () => answers[i++] ?? null }; },
    },
    AG_CLIENT: { fileType: (f) => (f.name.endsWith(".pdf") ? "pdf" : null), restore: async (req) => { texts.push(req.text); asked.push(req.conversation?.conversation_id ?? null); return { text: req.text, replaced: 0 }; } },
  });
  const run = (code) => vm.runInContext(code, ctx);
  for (const n of ["sites.js", "content.js"]) run(fs.readFileSync(path.join(EXT, n), "utf8"));
  return {
    location, asked, texts, dom, run, sendOnly,
    startSend: () => run("{ const c = nextConversation(); markSent(c); c }"),
    // inside: a selector that the text's element is inside of, e.g. "[contenteditable]"
    answer: async (text, inside = null) => {
      answers.push({ nodeValue: text, isConnected: true, parentElement: { closest: (sel) => (inside && sel.includes(inside) ? {} : null) } }); run("watchUrl()"); await run("restoreAnswers()"); },
  };
}

let failures = 0;
async function test(name, fn) {
  try { await fn(); console.log("ok   -", name); }
  catch (err) { failures++; console.log("FAIL -", name, "\n", err); }
}

await test("first answer of a new chat is restored with the temporary id, the second with the real one", async () => {
  const page = openPage("/new");
  const first = page.startSend();
  assert.match(first.conversation_id, /^new:/);
  page.run("markDelivered()");
  page.location.pathname = "/chat/abc";
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.asked, [first.conversation_id]);

  const second = page.startSend();
  assert.equal(second.conversation_id, "abc");
  assert.equal(second.previous_conversation_id, first.conversation_id);
  await page.answer("hello PERSON_002");
  assert.equal(page.asked.at(-1), "abc");
});

await test("the site changes the URL while the message is still being sent", async () => {
  const page = openPage("/new");
  const first = page.startSend();
  page.run("bypass = true");              // resend() is running, markDelivered() was not reached yet
  page.location.pathname = "/chat/abc";
  page.run("watchUrl(); bypass = false; markDelivered()");
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.asked, [first.conversation_id]);
  assert.equal(page.startSend().previous_conversation_id, first.conversation_id);
});

await test("another chat never gets the temporary id of the new one", async () => {
  const page = openPage("/new");
  page.startSend();
  page.run("markDelivered()");
  page.location.pathname = "/chat/abc";
  page.run("watchUrl()");
  page.location.pathname = "/chat/other";
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.asked, ["other"]);
});

await test("a send that failed does not tie the next chat to it", async () => {
  const page = openPage("/new");
  page.startSend();                       // resend() threw: no markDelivered()
  page.location.pathname = "/chat/old";
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.asked, ["old"]);
});

await test("the page is reloaded before the second message: the temporary id is kept", async () => {
  const tab = reloadable();
  const page = openPage("/new", tab);
  const first = page.startSend();
  page.run("markDelivered()");
  page.location.pathname = "/chat/abc";
  page.run("watchUrl()");

  const again = openPage("/chat/abc", tab);
  await again.answer("hello PERSON_001");
  assert.deepEqual(again.asked, [first.conversation_id]);
  assert.equal(again.startSend().previous_conversation_id, first.conversation_id);

  const other = openPage("/chat/abc", tab);   // reported once: after that the real id is used
  await other.answer("hello PERSON_001");
  assert.deepEqual(other.asked, ["abc"]);
});

for (const [place, inside] of [["the message box or an editable draft", "[contenteditable]"], ["a textarea", "textarea"],
                               ["the user's own message", "[data-message-author-role='user']"]]) {
  await test(`a token inside ${place} is never restored`, async () => {
    for (const answers of [1, 0]) {         // with the site's selector, and with the fallback
      const page = openPage("/chat/abc");
      page.dom.answers = answers;
      await page.answer("hello PERSON_001", inside);
      assert.deepEqual(page.texts, []);
    }
  });
}

await test("answers not recognised by the site's selector: the conversation area is used, sent lines stay", async () => {
  const page = openPage("/chat/abc");
  page.dom.answers = 0;
  page.run("watchUrl(); rememberSent('write to PERSON_001\\nplease')");
  await page.answer("write to PERSON_001");
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.texts, ["hello PERSON_001"]);
  page.location.pathname = "/chat/other";
  page.run("watchUrl()");
  assert.equal(page.run("sentLines.size"), 0);
});

// "Cancel" in the unscanned-files dialog: the files the user refused are removed, nothing is sent, the text stays.
for (const [name, held, left] of [
  ["only an image", ["unnamed.jpg"], []],
  ["an image and a PDF: only the image is removed", ["unnamed.jpg", "a.pdf"], ["a.pdf"]],
]) {
  await test(`cancel on the unscanned-files dialog removes the refused files (${name})`, async () => {
    const page = openPage("/chat/abc");
    page.run("setBadge = () => {}; getText = () => 'hello'; confirmUnscanned = async () => false");
    page.run(`pendingFiles.push(...${JSON.stringify(held)}.map((n) => ({ name: n, type: n.endsWith(".jpg") ? "image/jpeg" : "application/pdf" })))`);
    await page.run("intercept({ preventDefault() {}, stopImmediatePropagation() {} }, {})");
    assert.deepEqual(JSON.parse(page.run("JSON.stringify(pendingFiles.map((f) => f.name))")), left);
    assert.equal(page.run("busy"), false);
  });
}

await test("the 'send without a prompt' button is hidden while the box has text and back when it is empty", async () => {
  const page = openPage("/chat/abc");
  page.run("findBox = () => ({}); getText = () => typed");   // a box whose text we control
  page.run("var typed = ''");
  assert.equal(page.sendOnly.style.display, "");
  for (const [text, hidden] of [["", false], ["  ", false], ["hello", true], ["", false]]) {
    page.run(`typed = ${JSON.stringify(text)}; syncSendOnly()`);
    assert.equal(page.sendOnly.style.display, hidden ? "none" : "", `text ${JSON.stringify(text)}`);
  }
  page.run("findBox = () => null; typed = 'hello'; syncSendOnly()");   // no box found: the button stays available
  assert.equal(page.sendOnly.style.display, "");
});

process.exit(failures ? 1 : 0);
