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

function openPage(pathname, sessionStorage = reloadable(), hostname = "claude.ai") {
  const asked = [];                       // restore requests, in order
  const texts = [];                       // the texts they asked about
  const dom = { answers: 1 };             // how many elements the site's own answer selector finds
  const answers = [];                     // text nodes of the AI's answers
  const location = { hostname, origin: `https://${hostname}`, pathname };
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
    AG_CLIENT: { restore: async (req) => { texts.push(req.text); asked.push(req.conversation?.conversation_id ?? null); return { text: req.text, replaced: 0 }; } },
  });
  const run = (code) => vm.runInContext(code, ctx);
  for (const n of ["sites.js", "content.js"]) run(fs.readFileSync(path.join(EXT, n), "utf8"));
  return {
    location, asked, texts, dom, run, sendOnly,
    startSend: () => run("{ const c = nextConversation(); markSent(c); c }"),
    // inside: a selector that the text's element is inside of, e.g. "[contenteditable]"
    restoreWith: async (nodes) => { answers.length = 0; answers.push(...nodes); await run("restoreAnswers()"); },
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

await test("ChatGPT: the first answer comes before the chat has its id - it is restored with the temporary id", async () => {
  const page = openPage("/");
  const first = page.startSend();
  page.run("markDelivered()");
  await page.answer("hello PERSON_001");         // the URL is still "/"
  assert.deepEqual(page.asked, [first.conversation_id]);
  page.location.pathname = "/chat/abc";           // the id arrives: same chat, same temporary scope, no new request
  page.run("watchUrl()");
  await page.run("restoreAnswers()");
  assert.deepEqual(page.asked, [first.conversation_id]);
  assert.equal(page.startSend().previous_conversation_id, first.conversation_id);
});

await test("a new chat opened after another one never asks with the old temporary id", async () => {
  const page = openPage("/");
  const first = page.startSend();
  page.run("markDelivered()");
  page.location.pathname = "/chat/abc";
  page.run("watchUrl()");
  page.location.pathname = "/";                   // a second new chat, nothing sent in it yet
  page.run("watchUrl()");
  await page.answer("hello PERSON_001");
  assert.deepEqual(page.asked, [null]);
  const second = page.startSend();
  assert.notEqual(second.conversation_id, first.conversation_id);
  page.run("markDelivered()");
  await page.answer("bye PERSON_001");
  assert.equal(page.asked.at(-1), second.conversation_id);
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

await test("ChatGPT: the /c/local-... placeholder of a new chat is not its id - the tokens follow the chat to its real id", async () => {
  const tab = reloadable();
  const page = openPage("/", tab, "chatgpt.com");
  const first = page.startSend();
  assert.match(first.conversation_id, /^new:/);
  page.run("markDelivered()");
  page.location.pathname = "/c/local-chatgpt";     // the placeholder ChatGPT shows first (live run 29.12)
  await page.answer("PERSON_001 - ID_001");
  assert.deepEqual(page.asked, [first.conversation_id]);
  page.location.pathname = "/c/6b33d3d7-5ccc-83eb-b938-184456dddc58";
  page.run("watchUrl()");
  await page.run("restoreAnswers()");
  assert.deepEqual(page.asked, [first.conversation_id]);            // same chat, same scope: nothing new to ask
  const again = openPage("/c/6b33d3d7-5ccc-83eb-b938-184456dddc58", tab, "chatgpt.com");   // reload before the 2nd message
  await again.answer("PERSON_001 - ID_001");
  assert.deepEqual(again.asked, [first.conversation_id]);
  assert.equal(again.startSend().previous_conversation_id, first.conversation_id);
});

// ---------------------------------------------------------------- issue #51
const element = (attrs = {}, closest = () => null) => ({ getAttribute: (k) => attrs[k] ?? null, closest });

await test("#51: a token split over two text nodes (bold PERSON + _001) is restored across them", async () => {
  const page = openPage("/chat/abc");
  page.run(`AG_CLIENT.restore = async (req) => (req.text === "PERSON_001" ? { text: "Dana Levi", replaced: 1 }
                                                                            : { text: req.text, replaced: 0 })`);
  const block = {};
  const inBlock = { closest: (sel) => (sel.startsWith("p,") ? block : null) };
  const a = { nodeValue: "hello ", isConnected: true, parentElement: inBlock };
  const b = { nodeValue: "PERSON", isConnected: true, parentElement: inBlock };
  const c = { nodeValue: "_001, bye", isConnected: true, parentElement: inBlock };
  page.run("watchUrl()");
  page.answers = [a, b, c];
  await page.restoreWith([a, b, c]);
  assert.equal(a.nodeValue + b.nodeValue + c.nodeValue, "hello Dana Levi, bye");
  assert.equal(b.nodeValue, "Dana Levi");
});

await test("#51: the user's own message is never restored, also when only its turn says who wrote it", async () => {
  for (const attrs of [{ "data-turn": "user" }, { "data-message-author-role": "user" }]) {
    const page = openPage("/chat/abc");
    const turn = element(attrs);
    const parent = { closest: (sel) => (sel.includes("[data-turn]") || sel.includes("[data-message-author-role]") ? turn : null) };
    page.run("watchUrl()");
    await page.restoreWith([{ nodeValue: "write to PERSON_001", isConnected: true, parentElement: parent }]);
    assert.deepEqual(page.texts, [], JSON.stringify(attrs));
  }
});

await test("#51: the lines we sent are remembered after a reload of the same chat", async () => {
  const tab = reloadable();
  const page = openPage("/chat/abc", tab);
  page.dom.answers = 0;
  page.run("watchUrl(); rememberSent('write to PERSON_001')");
  const again = openPage("/chat/abc", tab);     // the page is reloaded
  again.dom.answers = 0;
  await again.answer("write to PERSON_001");
  await again.answer("hello PERSON_001");
  assert.deepEqual(again.texts, ["hello PERSON_001"]);
});

process.exit(failures ? 1 : 0);
