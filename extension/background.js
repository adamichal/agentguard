importScripts("agentcontract.js", "mockagent.js");

console.log("[AgentGuard] background started with mock agent");

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "agent_scan") {
    const request = msg.request;
    if (!AG_AGENT_CONTRACT.isRequest(request)) {
      sendResponse(AG_AGENT_CONTRACT.makeError(
        request?.req_id,
        "invalid_request",
        "The scan request does not match AgentContract v1.",
      ));
      return false;
    }

    AG_MOCK_AGENT.scan(request)
      .then((response) => {
        if (!AG_AGENT_CONTRACT.isResponse(response, request)) {
          throw new Error("The agent response does not match AgentContract v1.");
        }
        console.log("[AgentGuard] agent completed request", request.req_id);
        sendResponse(response);
      })
      .catch((err) => {
        console.error("[AgentGuard] mock agent error:", err);
        sendResponse(AG_AGENT_CONTRACT.makeError(
          request.req_id,
          "agent_failure",
          err.message || "The agent failed to process the request.",
        ));
      });

    return true;
  }

  if (msg.type === "adapter_status") {
    const line = `[AgentGuard] adapter ${msg.app} on ${msg.url}: ${msg.ok ? "OK" : "BROKEN " + msg.missing.join(",")}`;
    msg.ok ? console.log(line) : console.warn(line);
    sendResponse({ ok: true });
  }
});
