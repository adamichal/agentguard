# agentguard

Sensitive-data protection for employees who use AI chat sites (ChatGPT, Claude, Gemini). A browser extension holds each message and file, a local agent scans and cleans them, and only the clean version is sent.

## Repository layout

| Folder | What it is |
|---|---|
| `extension/` | The browser extension. See [extension/README.md](extension/README.md) for how it talks to the agent and how to run it. |
| `agent/` | The local agent: Native Messaging relay, scan pipeline, tray and approval windows. |
| `contracts/` | The shared data contracts, including the extension-agent messages (`nm.py`). |
| `engine/` | Detection, planning, document adapters and the encrypted vault. |
| `mock_agent/` | A stand-in agent for developing the extension without the real one. |
| `server/` | Reserved for the management server (empty for now). |
| `tests/`, `fixtures/`, `mocks/` | End-to-end tests and test data. |

Each part has its own notes next to its code. The extension is documented only in `extension/README.md`.
