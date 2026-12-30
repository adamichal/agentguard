# Known gaps of the desktop capture (and the agent)

Kept honest on purpose: these are cases the agent does NOT protect. Each one is detected where possible, logged, and must
be said out loud in the demo / to C². Updated 17.12.2026 by May.

| # | Gap | Why | What happens today | Possible later fix |
|---|---|---|---|---|
| 1 | **Sending with the mouse** (send button), desktop apps only (the browser extension already intercepts the send click) | a keyboard hook never sees a click, and the apps expose no accessibility tree, so the send button cannot be located | not held; protected: send with Enter, attach with the button / paste / dialog | see "Why mouse-send is a documented limit" below |
| 2 | **Drag-and-drop of files** into the app | the drop never goes through a key or a dialog | detected (tray warning, event `unresolved`), not held | none cheap; document "attach with the button or paste" |
| 3 | **Text typed by software, not a physical keyboard** | the hook deliberately ignores injected keys (otherwise its own re-sent Enter loops). Affected: AutoHotkey, remote-desktop typing, on-screen keyboard, speech typing, password-manager auto-type, other automation | message is sent unscanned | accept injected keys but mark our own re-sent keys with a tag in `dwExtraInfo` (the test mode already does this: `AGENTGUARD_TEST_INPUT=1`), then drop the blanket rule |
| 4 | **Apps other than Claude / ChatGPT** | out of scope | untouched | add to `TARGETS` in `capture.py` |
| 5 | **Clean copies stay 24 hours** in `%LOCALAPPDATA%\AgentGuard\clean` | apps attach by path | pseudonyms only for what the detector caught; a file re-attached after 24 h must be scanned again | 24 h chosen 20.12 (Michal's advice), Yair can still change it: one constant |
| 6 | **Agent stopped or crashed** | nothing can scan | capture exits with it; the employee is NOT protected until the agent restarts (tray shows red while the agent is up but capture is down) | autostart + a watchdog task |
| 7 | Browser channel never tested with the real extension | waiting for the pinned extension id | - | - |
| 8 | Detection quality | Agam's HybridDetector runs (PR #9 is merged; the agent falls back to the mock only if the import fails). Rules only: the DictaBERT name model is off by default (AGENTGUARD_NER=1) and runs only on items up to 8,000 characters | the rules find IDs, emails, phones, amounts, companies and person names (in a quick check); names without the model are less complete | integration day 22.12 |
| 9 | **Desktop channel has no conversation id** (contracts 1.1) | the desktop capture cannot see which chat is open, so every chat of one desktop app runs under the constant id `desktop:<app>` (decided 23.12, as in Contracts 1.2 / PR #14) | all chats in one desktop app share one mapping set: the same person gets the same token everywhere in that app, but chats are not separated from each other (a token seen in one chat can appear in another) | per-chat ids need a way to read the open chat from the app; not planned for the MVP |
| 10 | Installer is unsigned, built by us, uses a dummy extension id | no code-signing certificate; the pinned id (`ddkadcfaffefijndpiicnpejjahjnkik`, from the `key` in Shai's manifest) is not built in yet | SmartScreen warning; Defender scan clean | sign; rebuild with `/DExtensionId=<id>` |
| 11 | The status badge (including the "AgentGuard is checking the content" spinner) is hidden when the app is not in focus | the badge is a small topmost window that follows the Claude or ChatGPT window and is shown only while that app, its file dialog or an AgentGuard window is in front; if the employee switches to another program during a scan, or the approval is made by a program instead of a real click (focus is then empty), nothing is shown | the scan still runs and still holds the send; the employee just sees no "checking" sign until the app is in front again | none planned; showing it over other programs would cover their windows |

Test-only switch (never set in production): `AGENTGUARD_TEST_INPUT=1` makes the capture accept injected keys that carry the
tag `0xA6E57E57`. Used by the automated live tests.

## Why mouse-send is a documented limit (decided 17.12.2026)

Options looked at and rejected for now:
- Hold every left click near the bottom of the chat window: it also catches clicks that place the cursor, the "+" button, the
  microphone and the model picker, so employees would get scan prompts on ordinary clicks (worse than the gap).
- Guess the send button by position or colour: breaks with every app update, window size and zoom.
- Scan after the click: the message is already sent.
- Turn on the apps' accessibility tree (a Chromium launch flag we do not control) so the button can be recognised: the only
  option worth trying first if C2 asks to close this gap; test it on one app.

What to say in the demo and to C2: "text sent with Enter, and files attached with the button, paste or the open dialog, are
protected; sending with the mouse is not."
