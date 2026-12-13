// Mock agent. Later this file opens Native Messaging to the real agent (nm.py messages).

const MOCK_DELAY_MS = 2000;

console.log("[AgentGuard] background started");

const isTextFile = (f) => f.mime.startsWith("text/") || /\.(txt|csv|md|json)$/i.test(f.name);

function b64ToBytes(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

function bytesToB64(bytes) {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(bin);
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "scan_text") {
    console.log("[AgentGuard] scan_text from", msg.app, ":", msg.text);

    setTimeout(() => {
      sendResponse({
        type: "verdict",
        decision: "release",
        text: msg.text.replace(/\d/g, "X"),   // mock "cleaning": every digit -> X
        files: [],
        job_id: crypto.randomUUID(),
      });
    }, MOCK_DELAY_MS);

    return true; // the answer comes later
  }

  if (msg.type === "scan_files") {
    console.log("[AgentGuard] scan_files from", msg.app, ":", msg.files.map((f) => `${f.name} (${f.size} B)`));

    setTimeout(() => {
      const files = msg.files.map((f) => {
        let data = f.data_b64;
        if (isTextFile(f)) {
          const text = new TextDecoder().decode(b64ToBytes(data));
          data = bytesToB64(new TextEncoder().encode(text.replace(/\d/g, "X")));
        }
        // Mock: other types keep their bytes; the "clean_" prefix proves the swap happened.
        return { name: "clean_" + f.name, mime: f.mime, data_b64: data };
      });
      sendResponse({ type: "verdict", decision: "release", files, job_id: crypto.randomUUID() });
    }, MOCK_DELAY_MS);

    return true;
  }

  if (msg.type === "adapter_status") {
    // Later: becomes a MetadataEvent sent through the reporting library.
    const line = `[AgentGuard] adapter ${msg.app} on ${msg.url}: ${msg.ok ? "OK" : "BROKEN " + msg.missing.join(",")}`;
    msg.ok ? console.log(line) : console.warn(line);
    sendResponse({ ok: true });
  }
});