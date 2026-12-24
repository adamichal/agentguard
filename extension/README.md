# AgentGuard browser extension

## Extension-agent boundary

The extension and the local agent talk Chrome Native Messaging (4-byte length + JSON, host name `com.agentguard.agent`).
The messages are defined in `contracts/agentguard_contracts/nm.py`; `agentcontract.js` mirrors them.

- `agentclient.js` runs one scan: text or files in 512 KB chunks, progress, verdict, clean files back.
- `background.js` only relays between the page and the native host.
- `content.js` holds text and files until Send, then replaces them with the agent's clean versions. `sites.js` keeps the per-site selectors.
- Files the agent cannot scan (outside `text/pdf/docx/xlsx`, or images) are not blocked: the user is warned and must approve sending them as they are.
- If the agent is unreachable nothing is sent.

## Running with the mock agent

`mock_agent/` (repo root) is a stand-in for the real agent: digits become `X`, binary files pass through as `clean_<name>`.
The real agent replaces `MockScanner` (see `mock_agent/nm_host/scanner.py`) or speaks the same protocol itself.

```
pip install pydantic
powershell -ExecutionPolicy Bypass -File mock_agent\register_host.ps1     # once; -Uninstall removes it
```

Then load this folder unpacked in `chrome://extensions` (Developer mode). The `key` in `manifest.json` pins the
extension id, so the registration works on every machine. Tests, from the repo root:
`python -m pytest mock_agent tests/e2e` (the e2e test needs node).
