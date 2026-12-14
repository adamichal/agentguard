// The only message contract between the extension and its agent.
// scan_request: { v, type, req_id, app, text, files: [{ name, mime, size, data_b64 }] }
// scan_response: { v, type, req_id, decision, text, files, job_id }
// agent_error: { v, type, req_id, code, message }
(() => {
  const VERSION = 1;
  const APP_NAMES = new Set(["chatgpt", "claude", "gemini"]);
  const isRecord = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

  function isFile(value) {
    return isRecord(value)
      && typeof value.name === "string"
      && typeof value.mime === "string"
      && Number.isSafeInteger(value.size)
      && value.size >= 0
      && typeof value.data_b64 === "string";
  }

  function isRequest(value) {
    return isRecord(value)
      && value.v === VERSION
      && value.type === "scan_request"
      && typeof value.req_id === "string"
      && value.req_id.length > 0
      && APP_NAMES.has(value.app)
      && typeof value.text === "string"
      && Array.isArray(value.files)
      && value.files.every(isFile);
  }

  function isResponse(value, request) {
    if (!isRecord(value)
      || value.v !== VERSION
      || value.type !== "scan_response"
      || value.req_id !== request.req_id
      || !["release", "cancel"].includes(value.decision)
      || typeof value.text !== "string"
      || !Array.isArray(value.files)
      || typeof value.job_id !== "string"
      || !value.files.every(isFile)) {
      return false;
    }
    return value.decision !== "release" || value.files.length === request.files.length;
  }

  function makeError(reqId, code, message) {
    return { v: VERSION, type: "agent_error", req_id: reqId || "", code, message };
  }

  function isError(value, reqId) {
    return isRecord(value)
      && value.v === VERSION
      && value.type === "agent_error"
      && value.req_id === reqId
      && typeof value.code === "string"
      && typeof value.message === "string";
  }

  globalThis.AG_AGENT_CONTRACT = Object.freeze({
    version: VERSION,
    isRequest,
    isResponse,
    makeError,
    isError,
  });
})();
