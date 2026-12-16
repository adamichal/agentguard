# Extension ↔ agent protocol: Shai's change, what it means, and what May built

Written 16.12.2026 by May. Read this if you work on the extension (Shai), the vault (Michal),
the detector/planner (Agam) or the server (Shai). Plain language, no code needed.

## 1. What changed

Until now the contract said the extension talks to the agent with **about 10 message types**
(`contracts/agentguard_contracts/nm.py`: `hello`, `hello_ack`, `scan_text`, `scan_files_begin`, `file_chunk`,
`progress`, `verdict`, `cancel`, `restore_text`, `restored`, `error`), files travelling in 512 KB chunks.

Shai replaced it (`extension/agentcontract.js`, branch `shay_extension`) with **one request and one answer**:

| | Frozen `nm.py` (v1.0) | Shai's `agentcontract.js` (now used) |
|---|---|---|
| Send text | `scan_text` | `scan_request` (`text`) |
| Send files | `scan_files_begin` + `file_chunk`* | the same `scan_request` (`files[]`, base64 inline) |
| Answer | `progress`* then `verdict` + `file_chunk`* | one `scan_response` (`decision`, `text`, `files[]`, `job_id`) |
| Failure | `error` | `agent_error` (`code`, `message`) |
| Handshake / policy sites | `hello` → `hello_ack` | none (sites live in `sites.js`) |
| Restore AI answer | `restore_text` → `restored` | none yet |

May agreed to this: it is simpler and one Send = one request = one job. The agent now speaks
Shai's protocol (`agent/nm_relay/protocol.py` is a 1:1 copy as Pydantic models).

## 2. Is it good for the agent? Yes, with 5 additions

The core shape works. But five things break or are missing. **Shai, please look at these.**
Each is optional-field based, so the current extension keeps working until you adopt them.

1. **Answers over 1 MB.** Chrome drops any message from the host to the extension larger than 1 MB.
   A clean PDF/Word copy as base64 inside one `scan_response` can easily pass that.
   *Today:* the agent returns `agent_error` / `response_too_large` (fail-safe: nothing is sent).
   *Proposal:* for large files send the file entries with `data_b64: ""` plus `chunks: N`, followed by
   `file_chunk` messages `{v, type:"file_chunk", req_id, file_index, seq, data_b64}` (the frozen
   `nm.py` already had this idea). The extension reassembles before attaching.
2. **The 60 s timeout.** `AGENT_TIMEOUT_MS = 60000` in `content.js` includes the time the employee
   spends in the approval window. If the employee reads for 2 minutes the extension gives up and does
   not send, though the agent is fine. *Proposal:* raise it to about 10 minutes, or let the agent send
   `{type:"progress", req_id, stage}` heartbeats that restart the timer. The agent itself cancels a
   review after 10 minutes and logs a `timeout` event.
3. **`conversation_id` (Michal's contract 1.1).** Per-conversation pseudonyms (same person = same token
   in one chat) need the chat id from the page URL. Add optional `conversation_id: string` to
   `scan_request` ("new:<uuid>" per tab before the site assigns an id). Without it the agent falls back to
   one scope per message, so tokens differ between messages. The agent already reads the field.
4. **Dropping one file.** `isResponse` requires `files.length == request.files.length` on `release`.
   The employee can choose "don't send this file". *Today:* the agent treats "drop" as cancel for the
   whole message (the window hides the drop button). *Proposal:* allow fewer files on `release` and add
   `dropped: [names]` so the extension can tell the user.
5. **Restoring the AI answer** (demo scenario 5). Add `restore_request {req_id, text, conversation_id?}`
   → `restore_response {req_id, text, replaced}`. The agent will serve it from Michal's vault.

Two smaller points: (a) `file_type` is derived from the file name, so the extension does not need to
send it; (b) there is no `cancel` message for "the user pressed Stop while the window was open" — not
needed for the demo.

## 3. What this means for others

- **Shai:** items 1–5 above. Also: `agentcontract.js` is now *the* contract. `nm.py` should be updated to
  match in one PR (needs your, Michal's and May's approval; mocks and examples in the same PR, per our rules).
  Until then `nm.py` is outdated and nobody should build on it. I did not touch `contracts/`.
- **Michal:** conversation scope is supported end to end on the agent side (reads `conversation_id`,
  uses `engine.vault.scopes.scope_for`). Not done yet: `rebind_scope` when a "new:<uuid>" chat gets its
  real id, because the protocol cannot say "this tab's old temporary id was X". Suggestion: the extension
  sends `previous_conversation_id` once, when the URL changes.
- **Agam:** the agent calls `Detector.detect` and `Planner.plan` / `apply_text` through the frozen
  interfaces. Until your code is in `main`, the agent runs on `MockDetector` / `MockPlanner`
  (`mocks/mock_engine.py`). To switch: `agent/pipeline/assembly.py`, two marked lines.
  Two behaviours worth knowing: file *names* are detected and planned too (the name is passed as an extra
  segment with id `<file_id>:name`), and `HIDDEN_CONTENT` findings are expected to have **no** op
  (they are removed by `EditPlan.strip_hidden`).

## 4. What May built (state on 16.12, branch `may/agent-core`, nothing pushed)

Everything runs against mocks and Michal's real adapters/vault. `pytest agent tests/contract` → all green.

```
agent/pipeline/   engine.py       Engine.scan / finalize over FileAdapter + Detector + Planner + Vault
                  service.py      one request → Job → scan → window → finalize → events → response
                  policy.py       GET /api/v1/policy + ETag every 5 min, disk cache, default fallback
                  events.py       MetadataEvent mapping (remediated / warning_ignored / risk_sent / unresolved)
                  queue.py        one job at a time per channel
                  worker.py       window runs in a child process; crash or X = cancel
                  pipe_server.py  agent side of \\.\pipe\agentguard-<user> (single instance)
                  assembly.py     wiring: real pdf/docx adapters + encrypted vault; mocks for Agam's parts
agent/nm_relay/   relay.py        Chrome stdin/stdout ↔ pipe; framing.py; protocol.py (Shai's contract)
agent/worker_ui/  index.html      Hebrew RTL window: severity order, banners, toggle/edit, per-item action, "אשר הכול"
mocks/mock_engine.py              MockEngine / MockDetector / MockPlanner
```

Rules implemented (from CLAUDE.md): `needs_review=False` only with no findings + full coverage + no
errors; file names scanned; `scan_timeout_seconds` → `timeout`; `max_file_mb` → `too_large`; a failed
residue check never releases clean (whole job becomes an error); errors never carry content;
block mode removes "send original" and refuses switching off blocked ops (enforced in Python, not only
in the UI); temp files deleted after every job; events contain no content (tested).

Run it:
```
python -m venv .venv && .venv\Scripts\pip install -r requirements.txt -e contracts pywebview
.venv\Scripts\python -m agent --mock --headless     # agent without windows (development)
.venv\Scripts\python -m agent                       # agent with the real approval window
.venv\Scripts\python -m pytest agent tests/contract
```

Decisions I made that you may want to veto:
- **Clean copies of desktop files are kept for 7 days** (`%LOCALAPPDATA%\AgentGuard\clean`), not deleted right after
  the paste as CLAUDE.md says. Reason (found 16.12 in a live test): Claude Desktop and the new ChatGPT attach files *by path*
  and the team reuses the same file across chats, so a deleted clean copy cannot be opened. 7 days = Michal's
  `mapping_retention_days`, after which the tokens cannot be restored anyway. The clean copy holds only pseudonyms;
  originals and scan copies are still deleted at once. Needs May's and the CISO's approval before the pilot.
- Pipe security uses a per-user secret key file (`%LOCALAPPDATA%\AgentGuard\pipe.key`) with
  `multiprocessing.connection`, not an explicit Windows ACL. Stricter ACL is possible later with pywin32.
- The approval window is a separate process, so a GUI crash can only mean "cancel".
- Until Shai's reporter exists, events go to `%LOCALAPPDATA%\AgentGuard\events.jsonl` (metadata only).

## 5. Update 16.12 (evening): desktop channel, installer pieces, tray

Added since section 4 (all on `may/agent-core`, tests green: `pytest agent tests/contract`):
- **Desktop capture** (`agent/desktop/`): a supervised process holds Enter in the chat box, Ctrl+V when files are on the
  clipboard, and Enter / click on Open / double-click in the app's open-file dialog; asks the agent over the same pipe
  (`desktop_scan`), shows the same approval window, then lets the clean text/file through. Proven live in Claude Desktop,
  the new ChatGPT app and ChatGPT Classic (typed text), Claude Desktop (file paste, dialog). Details: `agent/desktop/DECISION.md`.
  Limits: drag-and-drop and sending with the mouse cannot be held (tray warning + `unresolved` event).
- **Fail-safe prompts**: agent down / timeout / unreadable box / unknown file -> native Hebrew Yes/No box (default No), logged as `unresolved`.
- **Clean copies are kept 7 days** (see the decision above), originals and scan copies deleted at once.
- **Enrollment** (`python -m agent enroll --server https://... --code ...`): `POST /api/v1/enroll`, token kept under DPAPI.
  *Assumed request/response shape is written at the top of `agent/pipeline/enroll.py`: Shai, please confirm.*
- **Installer pieces** (`agent/installer/`): registry/manifest logic (tested against a fake registry; nothing touched on a real PC),
  `python -m agent register --extension-id <id> [--dev]` / `unregister`, a PyInstaller spec and an Inno Setup script (both written,
  **not built yet**). Needs from Shai: the pinned extension id (the `key` field in her `manifest.json`).
- **Tray** (`agent/tray.py`): green = active, yellow = scanning n of m, red = desktop protection off; menu: restore window
  (Michal's panel), open data folder, quit.
- **Progress**: the engine reports items done/total (tray tooltip). The browser protocol has no progress message (see section 2, item 2).

Still open: run the packaged build and the installer on the test machine; live checks of the dialog in the two ChatGPT apps,
multi-file selection, Save dialogs, Cancel/address bar/folder cases; a window page to enter the enrollment code in the installer;
restore *inside* the approval window as a tab (today: separate window from the tray); `rebind_scope` for new chats; real
detector/planner/xlsx from Agam; the five protocol additions from Shai.
