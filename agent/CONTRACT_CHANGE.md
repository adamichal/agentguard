# Extension <-> agent protocol: where we are, and what May built

Written 16.12.2026 by May, updated the same evening. Read this if you work on the extension (Shai), the vault
(Michal), the detector/planner (Agam) or the server (Shai). Plain language, no code needed.

## 1. The protocol is `nm.py` again (history, so nobody is confused)

- Morning of 16.12: Shai's branch had `extension/agentcontract.js` with ONE request/response pair (`scan_request` /
  `scan_response`, files inline as base64). May first built the agent on that, and wrote Shai five requests about it
  (answers over 1 MB, the 60 s timeout, `conversation_id`, dropping one file, a restore message).
- 12:06 the same day Shai pushed "match to nm.py": the extension now mirrors the frozen `contracts/.../nm.py`
  (hello, scan_text, scan_files_begin + file_chunk, progress, verdict + file_chunk, restore_text, error), and her branch
  has an example host (`mock_agent/nm_host/`) and an end-to-end test. Those five requests are therefore **withdrawn**: nm.py
  already covers them (chunked files, progress heartbeats, per-file verdicts, restore).
- **Now:** the agent implements `nm.py` (`agent/nm_relay/session.py`). The old `scan_request` path still exists in the
  service for old builds and tests but nothing should use it; it can be deleted after the integration day.

## 1b. Waiting for Shai: the pinned extension id

**Shai, please send May the pinned extension id** (32 letters a-p, derived from the `key` field in your `manifest.json`).
Until then May works without it: the agent, the relay and the tests do not need it. It is only needed in two places:
`allowed_origins` of the native-messaging manifest (`chrome-extension://<id>/`) and the registration step
`python -m agent register --extension-id <id>`. Without the id Chrome refuses to start the host, so the real extension
cannot talk to the agent until May puts the id there (the installer takes it as a parameter; no code change needed).

## 2. What the agent does for the extension (the checklist from Shai, all covered by tests)

| The extension depends on | Agent |
|---|---|
| Framing: 4-byte native-endian length + UTF-8 JSON, 1 MB per message to the extension | `agent/nm_relay/framing.py`; the relay refuses to forward a bigger message and answers an `error` instead |
| Binary stdin/stdout on Windows, nothing else on stdout | `relay.py` sets binary mode and points `sys.stdout` at stderr, so a stray `print` cannot corrupt the stream |
| `verdict` first, then `file_chunk`s with the same `req_id`, NEW `file_id`s for clean files | yes |
| `seq` from 0 in order, at most 512 KB raw per chunk, an empty file = one empty chunk | yes (`chunking.py`) |
| `hello` -> `hello_ack` with the same `req_id` | yes: policy version and the site list come from the policy |
| `cancel`: no reply, may arrive after the request finished | silently ignored; a cancel during a scan drops the answer |
| Requests may run in parallel | one session per connection, one thread per request; the approval windows queue (one per channel) |
| A request with text always gets `text` back (clean or original); `null` only for file-only requests | yes; on cancel the ORIGINAL text is returned so the box is not emptied |
| `progress` at least once a minute, else the extension gives up and sends nothing | sent immediately, at every stage change, and every 15 s while the employee reviews (`waiting_for_employee`) |
| Errors always as `error` with `ErrorInfo` and the request's `req_id` | yes; no content in any message; the relay answers `agent_unavailable` when the agent is not running |
| Only text, pdf, docx, xlsx arrive | other types are reported as `unsupported_type` to the employee, never released silently |

Also: a file the employee drops is simply missing from `verdict.files` (nm.py allows it), so the window offers "don't send this file"
in the browser too.

## 3. What this means for others

- **Shai:** nothing blocks you. To try the extension with the real agent you need (a) the agent running
  (`python -m agent --mock` for now), (b) the native host registered for Chrome with the pinned extension id:
  `python -m agent register --dev --extension-id <32 letters a-p>` (writes HKCU keys + a .bat that runs the relay from source;
  `python -m agent unregister` removes them). If you use your own `register_host.ps1`, point it at that .bat.
  Still missing in the extension (your list): showing what was detected (FR-13), error types, restore, confirmation to send the
  original when a scan fails (NFR-06): the agent already supports the employee choosing "original" in its own window.
  Enrollment follows contract 8 (`enroll_code, employee_id, hostname` -> `device_id, device_token`); the installer asks for server address, code and employee ID.
- **Michal:** `conversation_id` is read from the message when present (your contract 1.1 adds it to `scan_text`,
  `scan_files_begin` and `restore_text`), and `restore_text` uses it. Not done: `rebind_scope` for a new chat that gets its real id
  (the protocol cannot say which temporary id it replaces). Suggestion: the extension sends `previous_conversation_id` once.
- **Agam:** the agent calls `Detector.detect` and `Planner.plan` / `apply_text` through the frozen interfaces. Until your code is in
  `main` the agent runs on `MockDetector` / `MockPlanner` (`mocks/mock_engine.py`); to switch edit the two marked lines in
  `agent/pipeline/assembly.py`. File *names* are detected and planned too (an extra segment `<file_id>:name`), and `HIDDEN_CONTENT`
  findings are expected to have **no** op (removed by `EditPlan.strip_hidden`).

## 4. What May built (first state on 16.12, branch `may/agent-core`, nothing pushed)

Everything runs against mocks and Michal's real adapters/vault. `pytest agent tests/contract` → all green.

```
agent/pipeline/   engine.py       Engine.scan / finalize over FileAdapter + Detector + Planner + Vault
                  service.py      one request → Job → scan → window → finalize → events → response
                  policy.py       GET /api/v1/policy + ETag every 5 min, disk cache, default fallback
                  events.py       MetadataEvent mapping (remediated / warning_ignored / risk_sent / unresolved)
                                  an edit is warning_ignored only if it is a risky edit (a replacement switched off,
                                  or the original value typed back in); any other edit stays risk_remediated
                  queue.py        one job at a time per channel
                  worker.py       window runs in a child process; crash or X = cancel
                  pipe_server.py  agent side of \\.\pipe\agentguard-<user> (single instance)
                  assembly.py     wiring: real pdf/docx adapters + encrypted vault; mocks for Agam's parts
agent/nm_relay/   relay.py        Chrome stdin/stdout ↔ pipe; framing.py; session.py (the nm.py protocol), chunking.py; protocol.py = the old request/response pair, deprecated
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
- **Clean copies of desktop files are kept for 24 hours** (decided 20.12 with Michal's advice, pending Yair; was 7 days; constant `CLEAN_COPY_RETENTION_HOURS` in `agent/pipeline/service.py`) (`%LOCALAPPDATA%\AgentGuard\clean`), not deleted right after
  the paste as CLAUDE.md says. Reason (found 16.12 in a live test): Claude Desktop and the new ChatGPT attach files *by path*
  and the team reuses the same file across chats, so a deleted clean copy cannot be opened. Michal's reasoning for 24 h:
  the copy holds pseudonyms only for what the detector caught, anything it missed stays in the file, so it should live only long
  enough for the app to read it; later chats re-attach the original and get a fresh scan (tokens of the new conversation). The vault
  keeps mappings 7 days (`mapping_retention_days`). The clean copy holds only pseudonyms;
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
  Limits: see `agent/KNOWN_GAPS.md` (mouse send, drag-and-drop, software-injected typing, ...).
- **Fail-safe prompts**: agent down / timeout / unreadable box / unknown file -> native Hebrew Yes/No box (default No), logged as `unresolved`.
- **Clean copies are kept 24 hours** (see the decision above), originals and scan copies deleted at once.
- **Enrollment** (`python -m agent enroll --server https://... --code ...`): `POST /api/v1/enroll`, token kept under DPAPI.
  Request/response follow contract 8 of the team doc: `{enroll_code, employee_id, hostname}` -> `{device_id, device_token}`; the server's device_id replaces the local one.
- **Installer pieces** (`agent/installer/`): registry/manifest logic (tested against a fake registry; nothing touched on a real PC),
  `python -m agent register --extension-id <id> [--dev]` / `unregister`, a PyInstaller spec and an Inno Setup script (both written,
  **not built yet**). Needs from Shai: the pinned extension id (the `key` field in her `manifest.json`).
- **Tray** (`agent/tray.py`): green = active, yellow = scanning n of m, red = desktop protection off; menu: restore window
  (Michal's panel), open data folder, quit.
- **Progress**: the engine reports items done/total (tray tooltip); the browser gets nm.py `progress` messages (section 2).

Still open: run the packaged build and the installer on the test machine; live checks of the dialog in the two ChatGPT apps,
multi-file selection, Save dialogs, Cancel/address bar/folder cases; a window page to enter the enrollment code in the installer;
restore *inside* the approval window as a tab (today: separate window from the tray); `rebind_scope` for new chats; real
detector/planner/xlsx from Agam; the five protocol additions from Shai.

## 6. Contracts 1.2 in the agent (23.12): `previous_conversation_id`

- `NmSession` reads `previous_conversation_id` (optional, from `scan_text` and `scan_files_begin`) and passes it to `AgentService.scan_for_nm`.
- Before the scan, `_rebind_conversation` calls `vault.rebind_conversation(app, previous, current)` when: the policy scope is `conversation`, the previous id starts with `new:`, the current id is real (does not start with `new:`), and the ids differ. `ValueError` (the real chat already has mappings) is ignored; any other failure is logged by type only and never blocks the send (worst case the numbering restarts).
- Desktop: no conversation id exists, so `conversation_for()` uses the constant `desktop:<app>` (see KNOWN_GAPS row 9).
- Tests: `agent/tests/test_conversation_rebind.py` (spy vault, 11 cases) and `tests/e2e/test_new_chat_rebind.py` (real encrypted vault: tokens and restore carry over; old extension without the field starts again).
- Needs Shai's extension to send `conversation_id` (`new:<uuid>` per tab) and `previous_conversation_id` once.

## 7. Contract approvals by May (decision log)

| Date | Change | PR | Decision |
|---|---|---|---|
| 23.12 | Contracts 1.2: optional `previous_conversation_id` in `scan_text` / `scan_files_begin` | #14 (Michal) | Approved by May; merged. Agent side in section 6. |
| 23.12 | New `contracts/agentguard_contracts/server_api.py` (`EventBatch`, `EventBatchResponse`, enroll/policy description) | #16 (Shai) | Approved by May for the agent (only adds models, changes nothing that exists; it matches `agent/pipeline/enroll.py` and `policy.py`). Condition: also export `EnrollRequest`, `EnrollResponse`, `PolicyResponse` in `__init__.py` and `export_schemas.py`. |

The agent will switch from `JsonlReporter` to Shai's `QueuedReporter` (`server/reporter`, package `agentguard_reporter`) once #16 is merged: device token read on every call, `close(flush_timeout=3)` on exit, `on_auth_failed` shown in the tray, queue file kept on reinstall, package bundled in the installer.

