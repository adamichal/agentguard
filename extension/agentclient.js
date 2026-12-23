// The extension's side of one scan: sends text and files to the agent as contract
// messages, follows progress, and assembles the verdict and the clean files.
// Messages travel content script -> background (relay) -> native host.
(() => {
  const C = AG_AGENT_CONTRACT;
  const INACTIVITY_MS = 60000;   // no message from the agent for this long -> give up (and do NOT send)

  // The contract knows four file types. Anything else cannot be scanned.
  const TYPE_BY_EXT = { pdf: "pdf", docx: "docx", xlsx: "xlsx", txt: "text", csv: "text", md: "text", json: "text" };
  const TYPE_BY_MIME = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
  };

  function fileType(file) {
    const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
    return TYPE_BY_EXT[ext] || TYPE_BY_MIME[file.type] || (file.type.startsWith("text/") ? "text" : null);
  }

  function bytesToB64(bytes) {
    let bin = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  }

  function b64ToBytes(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  class AgentError extends Error {
    constructor(code, message) { super(message); this.code = code; }
  }

  // files: File[]. text: string or null. onProgress({stage, done, total}) is optional.
  // Resolves { decision, text, files: File[] }; rejects with AgentError.
  // conversation: { conversation_id, previous_conversation_id } or null.
  function scan({ app, text, files, conversation = null, onProgress }) {
    return new Promise((resolve, reject) => {
      const reqId = crypto.randomUUID();
      const port = chrome.runtime.connect({ name: "agentguard-scan" });
      let timer = null;
      let settled = false;
      let verdict = null;
      const incoming = new Map();   // file_id -> { meta, parts, next }

      const finish = (fn, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        port.disconnect();
        fn(value);
      };
      const fail = (code, message) => finish(reject, new AgentError(code, message));
      const arm = () => {
        clearTimeout(timer);
        timer = setTimeout(() => {
          try { port.postMessage(C.cancel(reqId)); } catch { /* port already closed */ }
          fail("timeout", "agent timeout");
        }, INACTIVITY_MS);
      };

      function assemble() {
        const out = verdict.files.map((meta) => {
          const f = incoming.get(meta.file_id);
          const bytes = new Uint8Array(meta.size);
          let at = 0;
          for (const part of f.parts) { bytes.set(part, at); at += part.length; }
          if (at !== meta.size) throw new AgentError("internal", `${meta.name}: size mismatch`);
          return new File([bytes], meta.name, { type: meta.mime });
        });
        finish(resolve, { decision: verdict.decision, text: verdict.text ?? null, files: out });
      }

      function onVerdict(msg) {
        verdict = { ...msg, files: msg.files || [] };
        if (verdict.decision === "cancel" || !verdict.files.length) {
          return finish(resolve, { decision: verdict.decision, text: verdict.text ?? null, files: [] });
        }
        for (const meta of verdict.files) {
          incoming.set(meta.file_id, { meta, parts: [], next: 0 });
        }
        flushEarlyChunks();
      }

      // The agent sends the verdict first, but never trust the order across a relay.
      const early = [];
      function flushEarlyChunks() {
        for (const msg of early.splice(0)) onChunk(msg);
      }

      function onChunk(msg) {
        if (!verdict) { early.push(msg); return; }
        const f = incoming.get(msg.file_id);
        if (!f) return fail("internal", "chunk for an unknown file");
        if (msg.seq !== f.next) return fail("internal", "chunks out of order");
        f.parts.push(b64ToBytes(msg.data_b64));
        f.next += 1;
        if ([...incoming.values()].every((x) => x.next === x.meta.chunks)) {
          try { assemble(); } catch (err) { fail(err.code || "internal", err.message); }
        }
      }

      port.onMessage.addListener((msg) => {
        if (msg.req_id !== reqId) return;
        arm();
        if (msg.type === "progress") onProgress?.(msg);
        else if (msg.type === "error") fail(msg.error.code, msg.error.message);
        else if (msg.type === "verdict") onVerdict(msg);
        else if (msg.type === "file_chunk") onChunk(msg);
      });
      port.onDisconnect.addListener(() => fail("agent_unavailable", "connection to the extension background was lost"));
      arm();

      (async () => {
        try {
          if (!files.length) {
            port.postMessage(C.scanText(reqId, app, text ?? "", conversation));
            return;
          }
          const metas = files.map((file) => ({
            file_id: crypto.randomUUID(),
            name: file.name,
            mime: file.type || "application/octet-stream",
            file_type: fileType(file),
            size: file.size,
            chunks: C.chunkCount(file.size),
          }));
          if (metas.some((m) => m.file_type === null)) {
            throw new AgentError("unsupported_type", "unsupported file type");
          }
          port.postMessage(C.scanFilesBegin(reqId, app, metas, text, conversation));
          for (let i = 0; i < files.length; i++) {
            const bytes = new Uint8Array(await files[i].arrayBuffer());
            for (let seq = 0; seq < metas[i].chunks; seq++) {
              const part = bytes.subarray(seq * C.CHUNK_BYTES, (seq + 1) * C.CHUNK_BYTES);
              port.postMessage(C.fileChunk(reqId, metas[i].file_id, seq, bytesToB64(part)));
              arm();
            }
          }
        } catch (err) {
          fail(err.code || "internal", err.message);
        }
      })();
    });
  }

  // Put the original values back into text that came from the AI (tokens -> values).
  // Resolves { text, replaced }; rejects with AgentError. Never needed for sending, so a failure only
  // means the answer stays as the AI wrote it.
  function restore({ app, text, conversation = null }) {
    return new Promise((resolve, reject) => {
      const reqId = crypto.randomUUID();
      const port = chrome.runtime.connect({ name: "agentguard-scan" });
      let settled = false;
      const finish = (fn, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        port.disconnect();
        fn(value);
      };
      const timer = setTimeout(() => finish(reject, new AgentError("timeout", "agent timeout")), 15000);
      port.onMessage.addListener((msg) => {
        if (msg.req_id !== reqId) return;
        if (msg.type === "restored") finish(resolve, { text: msg.text, replaced: msg.replaced });
        else if (msg.type === "error") finish(reject, new AgentError(msg.error.code, msg.error.message));
      });
      port.onDisconnect.addListener(() => finish(reject, new AgentError("agent_unavailable", "connection lost")));
      port.postMessage(C.restoreText(reqId, text, app, conversation));
    });
  }

  globalThis.AG_CLIENT = Object.freeze({ scan, restore, fileType, AgentError });
})();
