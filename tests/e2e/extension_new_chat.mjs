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
  const answers = [];                     // text nodes of the AI's answers
  const location = { hostname: "claude.ai", origin: "https://claude.ai", pathname };
  const ctx = vm.createContext({
    console: { log() {} }, crypto, location, sessionStorage, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
    NodeFilter: { SHOW_TEXT: 4 },
    MutationObserver: class { observe() {} },
    chrome: { runtime: { sendMessage: async () => {} } },
    document: {
      body: null, documentElement: {}, addEventListener() {}, querySelector: () => null,
      querySelectorAll: () => [{}],
      createTreeWalker: () => { let i = 0; return { nextNode: () => answers[i++] ?? null }; },
    },
    AG_CLIENT: { restore: async (req) => { asked.push(req.conversation?.conversation_id ?? null); return { text: req.text, replaced: 0 }; } },
  });
  const run = (code) => vm.runInContext(code, ctx);
  for (const n of ["sites.js", "content.js"]) run(fs.readFileSync(path.join(EXT, n), "utf8"));
  return {
    location, asked, run,
    startSend: () => run("{ const c = nextConversation(); markSent(c); c }"),
    answer: async (text) => { answers.push({ nodeValue: text, isConnected: true }); run("watchUrl()"); await run("restoreAnswers()"); },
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

process.exit(failures ? 1 : 0);
