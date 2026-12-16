// Relay between the content scripts and the local agent (Native Messaging).
// Owns the single native port. It forwards messages by req_id and keeps no scan logic:
// the protocol state (chunking, assembling, timeouts) lives in agentclient.js.
importScripts("agentcontract.js");

const HOST_NAME = "com.agentguard.agent";
const C = AG_AGENT_CONTRACT;

let nativePort = null;
let agentInfo = null;            // last hello_ack
const routes = new Map();        // req_id -> content-script port waiting for it

console.log("[AgentGuard] background started");

// ---------------------------------------------------------------- native port
function ensureNative() {
  if (nativePort) return nativePort;
  const port = chrome.runtime.connectNative(HOST_NAME);
  nativePort = port;
  port.onMessage.addListener(onAgentMessage);
  port.onDisconnect.addListener(() => {
    const why = chrome.runtime.lastError?.message || "the agent closed the connection";
    console.warn("[AgentGuard] agent disconnected:", why);
    if (nativePort === port) nativePort = null;
    agentInfo = null;
    for (const [reqId, contentPort] of routes) {
      safePost(contentPort, C.makeError(reqId, "agent_unavailable", why, true));
    }
    routes.clear();
  });
  port.postMessage(C.hello(
    crypto.randomUUID(),
    chrome.runtime.getManifest().version,
    navigator.userAgent.includes("Edg/") ? "edge" : "chrome",
  ));
  return port;
}

function onAgentMessage(msg) {
  if (!C.isFromAgent(msg)) {
    console.warn("[AgentGuard] dropped an invalid message from the agent:", msg?.type);
    const contentPort = routes.get(msg?.req_id);
    if (contentPort) {
      safePost(contentPort, C.makeError(msg.req_id, "internal", "The agent sent an invalid message."));
      routes.delete(msg.req_id);
    }
    return;
  }
  if (msg.type === "hello_ack") {
    agentInfo = msg;
    console.log("[AgentGuard] agent", msg.agent_version, "policy", msg.policy_version);
    return;
  }
  const contentPort = routes.get(msg.req_id);
  if (!contentPort) return;                       // the request was cancelled or its tab went away
  safePost(contentPort, msg);
  if (msg.type === "error" || msg.type === "restored" || msg.type === "verdict" && !(msg.files || []).length) {
    routes.delete(msg.req_id);
  }
}

function safePost(port, msg) {
  try { port.postMessage(msg); } catch { /* the tab is gone */ }
}

// ---------------------------------------------------------------- content-script side
chrome.runtime.onConnect.addListener((contentPort) => {
  if (contentPort.name !== "agentguard-scan") return;
  const mine = new Set();

  contentPort.onMessage.addListener((msg) => {
    if (!C.isToAgent(msg) || msg.type === "hello") {
      safePost(contentPort, C.makeError(msg?.req_id, "bad_request", "The request does not match AgentContract v1."));
      return;
    }
    let native;
    try {
      native = ensureNative();
    } catch (err) {
      safePost(contentPort, C.makeError(msg.req_id, "agent_unavailable", String(err.message || err), true));
      return;
    }
    if (msg.type === "cancel") {
      routes.delete(msg.req_id);
      mine.delete(msg.req_id);
    } else {
      routes.set(msg.req_id, contentPort);
      mine.add(msg.req_id);
    }
    try {
      native.postMessage(msg);
    } catch (err) {
      routes.delete(msg.req_id);
      safePost(contentPort, C.makeError(msg.req_id, "agent_unavailable", String(err.message || err), true));
    }
  });

  // The tab closed or navigated mid-request: tell the agent to drop it.
  contentPort.onDisconnect.addListener(() => {
    for (const reqId of mine) {
      if (routes.get(reqId) === contentPort) {
        routes.delete(reqId);
        try { nativePort?.postMessage(C.cancel(reqId)); } catch { /* agent already gone */ }
      }
    }
  });
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "adapter_status") {
    const line = `[AgentGuard] adapter ${msg.app} on ${msg.url}: ${msg.ok ? "OK" : "BROKEN " + msg.missing.join(",")}`;
    msg.ok ? console.log(line) : console.warn(line);
    sendResponse({ ok: true });
  }
});
