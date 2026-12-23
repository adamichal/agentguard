// The message contract between the extension and the local agent (Native Messaging).
// Mirror of contracts/agentguard_contracts/nm.py, which is the source of truth.
// Schemas: contracts/schemas/nm_*.json. Every message is { v: 1, type, req_id, ... }.
//
// extension -> agent: hello, scan_text, scan_files_begin, file_chunk, cancel, restore_text
// agent -> extension: hello_ack, progress, verdict, file_chunk, restored, error
(() => {
  const VERSION = 1;
  const CHUNK_BYTES = 512 * 1024;   // raw bytes per chunk, before base64

  const APPS = ["chatgpt", "claude", "gemini", "chatgpt_desktop", "claude_desktop"];
  const FILE_TYPES = ["text", "pdf", "docx", "xlsx"];
  const STAGES = ["receiving", "scanning", "waiting_for_employee", "preparing"];
  const ERROR_CODES = [
    "unsupported_type", "corrupt_file", "encrypted_file", "too_large",
    "timeout", "internal", "agent_unavailable", "bad_request",
  ];

  const isRecord = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
  const isStr = (v) => typeof v === "string";
  const isNat = (v) => Number.isSafeInteger(v) && v >= 0;
  const isOptStr = (v) => v === undefined || v === null || isStr(v);

  const isFileMeta = (v) => isRecord(v)
    && isStr(v.file_id) && isStr(v.name) && isStr(v.mime)
    && FILE_TYPES.includes(v.file_type) && isNat(v.size) && isNat(v.chunks);

  // conversation_id (contract 1.1) and previous_conversation_id are both optional.
  const isConversation = (m) => isOptStr(m.conversation_id) && isOptStr(m.previous_conversation_id);

  // { conversation_id, previous_conversation_id } -> only the fields that have a value,
  // so an agent that does not know previous_conversation_id never sees it unless it is needed.
  const conversationFields = (c) => {
    const out = {};
    if (c?.conversation_id) out.conversation_id = c.conversation_id;
    if (c?.previous_conversation_id) out.previous_conversation_id = c.previous_conversation_id;
    return out;
  };

  // One checker per message type, for the fields beyond the envelope.
  const BODY = {
    // ---- extension -> agent
    hello: (m) => isStr(m.ext_version) && ["chrome", "edge"].includes(m.browser),
    scan_text: (m) => APPS.includes(m.app) && isStr(m.text) && isConversation(m),
    scan_files_begin: (m) => APPS.includes(m.app) && Array.isArray(m.files)
      && m.files.every(isFileMeta) && isOptStr(m.text) && isConversation(m),
    file_chunk: (m) => isStr(m.file_id) && isNat(m.seq) && isStr(m.data_b64),
    cancel: () => true,
    restore_text: (m) => isStr(m.text) && (m.app === undefined || m.app === null || APPS.includes(m.app)) && isConversation(m),
    // ---- agent -> extension
    hello_ack: (m) => isStr(m.agent_version) && isNat(m.policy_version)
      && isRecord(m.sites) && Object.values(m.sites).every((h) => Array.isArray(h) && h.every(isStr)),
    progress: (m) => STAGES.includes(m.stage) && isNat(m.done) && isNat(m.total),
    verdict: (m) => ["release", "cancel"].includes(m.decision) && isOptStr(m.text)
      && (m.files === undefined || (Array.isArray(m.files) && m.files.every(isFileMeta)))
      && isStr(m.job_id),
    restored: (m) => isStr(m.text) && isNat(m.replaced),
    error: (m) => isRecord(m.error) && ERROR_CODES.includes(m.error.code) && isStr(m.error.message),
  };

  const TO_AGENT = new Set(["hello", "scan_text", "scan_files_begin", "file_chunk", "cancel", "restore_text"]);
  const FROM_AGENT = new Set(["hello_ack", "progress", "verdict", "file_chunk", "restored", "error"]);

  function isValid(m, direction) {
    return isRecord(m) && m.v === VERSION && isStr(m.req_id) && isStr(m.type)
      && direction.has(m.type) && BODY[m.type](m);
  }
  const isToAgent = (m) => isValid(m, TO_AGENT);
  const isFromAgent = (m) => isValid(m, FROM_AGENT);

  // ---------------------------------------------------------------- builders
  const envelope = (type, req_id) => ({ v: VERSION, type, req_id });

  const chunkCount = (size) => Math.max(1, Math.ceil(size / CHUNK_BYTES));

  // The extension never invents a result: when the agent cannot be reached it
  // produces an error message locally, in the same shape the agent would send.
  function makeError(reqId, code, message, retriable = false) {
    return { ...envelope("error", reqId || ""), error: { code, message, retriable } };
  }

  globalThis.AG_AGENT_CONTRACT = Object.freeze({
    version: VERSION,
    CHUNK_BYTES,
    chunkCount,
    isToAgent,
    isFromAgent,
    makeError,
    hello: (reqId, extVersion, browser) =>
      ({ ...envelope("hello", reqId), ext_version: extVersion, browser }),
    scanText: (reqId, app, text, conversation = null) =>
      ({ ...envelope("scan_text", reqId), app, text, ...conversationFields(conversation) }),
    scanFilesBegin: (reqId, app, files, text = null, conversation = null) =>
      ({ ...envelope("scan_files_begin", reqId), app, files, text, ...conversationFields(conversation) }),
    fileChunk: (reqId, fileId, seq, dataB64) =>
      ({ ...envelope("file_chunk", reqId), file_id: fileId, seq, data_b64: dataB64 }),
    cancel: (reqId) => envelope("cancel", reqId),
    // app and conversation_id are optional; with neither, the agent picks the scope from the tokens in text.
    restoreText: (reqId, text, app = null, conversation = null) =>
      ({ ...envelope("restore_text", reqId), text, ...(app ? { app } : {}), ...conversationFields(conversation) }),
  });
})();
