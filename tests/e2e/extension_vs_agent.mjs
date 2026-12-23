// Runs the REAL extension scripts (background.js, agentclient.js, agentcontract.js) against
// the Python native host, with a fake `chrome` that wires the pieces together.
// Usage: node extension_vs_agent.mjs  (cwd = repo root)  - exits non-zero on failure.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const EXT = path.resolve("extension");
const PY = process.env.PYTHON || "python";

// ---------------------------------------------------------------- fake ports
function makePair(name) {
  const mk = () => {
    const l = { message: [], disconnect: [] };
    return { l, port: { name, onMessage: { addListener: (f) => l.message.push(f) },
                        onDisconnect: { addListener: (f) => l.disconnect.push(f) } } };
  };
  const a = mk(), b = mk();
  let open = true;
  const deliver = (to, msg) => setImmediate(() => open && to.l.message.forEach((f) => f(JSON.parse(msg))));
  const close = (to) => { if (!open) return; open = false; setImmediate(() => to.l.disconnect.forEach((f) => f())); };
  a.port.postMessage = (m) => deliver(b, JSON.stringify(m));
  b.port.postMessage = (m) => deliver(a, JSON.stringify(m));
  a.port.disconnect = () => close(b);
  b.port.disconnect = () => close(a);
  return [a.port, b.port];
}

// ---------------------------------------------------------------- native host over real pipes
function connectNative(cmd, args) {
  const [ext, host] = makePair("native");
  const child = spawn(cmd, args, { cwd: path.resolve("."), stdio: ["pipe", "pipe", "inherit"] });
  child.stdin.on("error", () => {});
  host.onMessage.addListener((m) => {
    const body = Buffer.from(JSON.stringify(m), "utf8");
    const head = Buffer.alloc(4);
    head.writeUInt32LE(body.length);
    child.stdin.write(Buffer.concat([head, body]));
  });
  let buf = Buffer.alloc(0);
  child.stdout.on("data", (d) => {
    buf = Buffer.concat([buf, d]);
    while (buf.length >= 4 && buf.length >= 4 + buf.readUInt32LE(0)) {
      const n = buf.readUInt32LE(0);
      host.postMessage(JSON.parse(buf.subarray(4, 4 + n).toString("utf8")));
      buf = buf.subarray(4 + n);
    }
  });
  child.on("exit", () => host.disconnect());
  child.on("error", () => host.disconnect());
  ext.kill = () => child.kill();
  return ext;
}

// ---------------------------------------------------------------- the extension, two contexts
function makeExtension(hostCmd, hostArgs) {
  const onConnect = [];
  const natives = [];
  const common = { console, setTimeout, clearTimeout, setImmediate, Uint8Array, File, atob, btoa, crypto,
                   JSON, Promise, Map, Set, String, Number, Array, Object, Error, Math };

  const bg = vm.createContext({
    ...common,
    navigator: { userAgent: "Chrome" },
    chrome: { runtime: {
      lastError: undefined,
      getManifest: () => ({ version: "test" }),
      connectNative: () => { const p = connectNative(hostCmd, hostArgs); natives.push(p); return p; },
      onConnect: { addListener: (f) => onConnect.push(f) },
      onMessage: { addListener: () => {} },
    } },
    importScripts: (...names) => names.forEach((n) =>
      vm.runInContext(fs.readFileSync(path.join(EXT, n), "utf8"), bg, { filename: n })),
  });
  vm.runInContext(fs.readFileSync(path.join(EXT, "background.js"), "utf8"), bg, { filename: "background.js" });

  const content = vm.createContext({
    ...common,
    chrome: { runtime: { connect: ({ name }) => {
      const [mine, theirs] = makePair(name);
      onConnect.forEach((f) => f(theirs));
      return mine;
    } } },
  });
  for (const n of ["agentcontract.js", "agentclient.js"]) {
    vm.runInContext(fs.readFileSync(path.join(EXT, n), "utf8"), content, { filename: n });
  }
  return { client: content.AG_CLIENT, contract: content.AG_AGENT_CONTRACT, kill: () => natives.forEach((p) => p.kill()) };
}

const bytesOf = async (file) => Buffer.from(await file.arrayBuffer());
let failures = 0;
async function test(name, fn) {
  try { await fn(); console.log("ok   -", name); }
  catch (err) { failures++; console.log("FAIL -", name, "\n", err); }
}

// ---------------------------------------------------------------- tests
{
  const ext = makeExtension(PY, ["-m", "mock_agent.nm_host"]);

  await test("text only: digits masked, progress reported", async () => {
    const stages = [];
    const r = await ext.client.scan({ app: "claude", text: "call 054-1234567 today", files: [],
                                      onProgress: (p) => stages.push(p.stage) });
    assert.equal(r.decision, "release");
    assert.equal(r.text, "call XXX-XXXXXXX today");
    assert.equal(r.files.length, 0);
    assert.ok(stages.includes("scanning"));
  });

  await test("hebrew text survives the round trip", async () => {
    const r = await ext.client.scan({ app: "gemini", text: "שלום 12 עולם", files: [] });
    assert.equal(r.text, "שלום XX עולם");
  });

  await test("text + text file + multi-chunk binary file", async () => {
    const big = Buffer.alloc(512 * 1024 * 2 + 777);
    for (let i = 0; i < big.length; i++) big[i] = i % 251;
    const stages = [];
    const r = await ext.client.scan({
      app: "chatgpt", text: "id 99",
      files: [new File([Buffer.from("n 1234")], "notes.txt", { type: "text/plain" }),
              new File([big], "plan.pdf", { type: "application/pdf" })],
      onProgress: (p) => stages.push(p.stage),
    });
    assert.equal(r.text, "id XX");
    assert.equal(r.files.length, 2);
    const byName = Object.fromEntries(r.files.map((f) => [f.name, f]));
    assert.equal((await bytesOf(byName["clean_notes.txt"])).toString(), "n XXXX");
    assert.ok((await bytesOf(byName["clean_plan.pdf"])).equals(big));
    assert.ok(stages.filter((s) => s === "receiving").length >= 4);
  });

  await test("files only: no text in, no text out", async () => {
    const r = await ext.client.scan({ app: "claude", text: null,
      files: [new File([Buffer.from("x1")], "a.txt", { type: "text/plain" })] });
    assert.equal(r.text, null);
    assert.equal(r.files[0].name, "clean_a.txt");
  });

  await test("empty file", async () => {
    const r = await ext.client.scan({ app: "claude", text: null,
      files: [new File([], "empty.txt", { type: "text/plain" })] });
    assert.equal(r.files[0].size, 0);
  });

  await test("unsupported file type is refused before anything is sent", async () => {
    await assert.rejects(
      ext.client.scan({ app: "claude", text: null, files: [new File([Buffer.from("x")], "a.exe")] }),
      (e) => e.code === "unsupported_type");
    assert.equal(ext.client.fileType(new File([], "a.exe")), null);
    assert.equal(ext.client.fileType(new File([], "report.docx")), "docx");
  });

  await test("restore_text goes out with app and conversation_id and the restored answer comes back", async () => {
    const r = await ext.client.restore({ app: "claude", text: "hello PERSON_001", conversation: { conversation_id: "c1" } });
    assert.equal(r.text, "hello PERSON_001");   // the mock keeps no vault
    assert.equal(r.replaced, 0);
    const C = ext.contract;
    const m = C.restoreText("r1", "x", "claude", { conversation_id: "c1" });
    assert.equal(m.app, "claude");
    assert.equal(m.conversation_id, "c1");
    assert.ok(C.isToAgent(m));
    assert.ok(C.isToAgent(C.restoreText("r2", "x")));   // no app, no conversation: allowed
  });

  await test("requests in parallel do not mix", async () => {
    const rs = await Promise.all(["1", "22", "333"].map((t) => ext.client.scan({ app: "claude", text: t, files: [] })));
    assert.equal(rs.map((r) => r.text).join(","), "X,XX,XXX");
  });
  ext.kill();
}

{
  const ext = makeExtension(process.execPath, ["-e", "process.exit(1)"]);
  await test("agent not running -> agent_unavailable, nothing is released", async () => {
    await assert.rejects(ext.client.scan({ app: "claude", text: "hello", files: [] }),
                         (e) => e.code === "agent_unavailable");
  });
}

process.exit(failures ? 1 : 0);
