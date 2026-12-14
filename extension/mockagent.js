// Local stand-in for the third-party agent. Binary documents are passed through unchanged.
(() => {
  const MOCK_DELAY_MS = 1200;

  const isTextFile = (file) =>
    file.mime.startsWith("text/") || /\.(txt|csv|md|json)$/i.test(file.name);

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

  function cleanFile(file) {
    let data = file.data_b64;
    if (isTextFile(file)) {
      const text = new TextDecoder().decode(b64ToBytes(data));
      data = bytesToB64(new TextEncoder().encode(text.replace(/\d/g, "X")));
    }
    return {
      name: file.name.startsWith("clean_") ? file.name : `clean_${file.name}`,
      mime: file.mime,
      size: b64ToBytes(data).length,
      data_b64: data,
    };
  }

  async function scan(request) {
    await new Promise((resolve) => setTimeout(resolve, MOCK_DELAY_MS));
    return {
      v: AG_AGENT_CONTRACT.version,
      type: "scan_response",
      req_id: request.req_id,
      decision: "release",
      text: request.text.replace(/\d/g, "X"),
      files: request.files.map(cleanFile),
      job_id: crypto.randomUUID(),
    };
  }

  globalThis.AG_MOCK_AGENT = Object.freeze({ scan });
})();
