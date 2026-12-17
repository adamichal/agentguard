# Known gaps of the desktop capture (and the agent)

Kept honest on purpose: these are cases the agent does NOT protect. Each one is detected where possible, logged, and must
be said out loud in the demo / to C². Updated 17.12.2026 by May.

| # | Gap | Why | What happens today | Possible later fix |
|---|---|---|---|---|
| 1 | **Sending with the mouse** (send button) | a keyboard hook never sees a click | not held; the capture notices a click on the send button area only as a warning, event `unresolved` | mouse hook on the bottom of the chat window; UIA does not work (empty tree) |
| 2 | **Drag-and-drop of files** into the app | the drop never goes through a key or a dialog | detected (tray warning, event `unresolved`), not held | none cheap; document "attach with the button or paste" |
| 3 | **Text typed by software, not a physical keyboard** | the hook deliberately ignores injected keys (otherwise its own re-sent Enter loops). Affected: AutoHotkey, remote-desktop typing, on-screen keyboard, speech typing, password-manager auto-type, other automation | message is sent unscanned | accept injected keys but mark our own re-sent keys with a tag in `dwExtraInfo` (the test mode already does this: `AGENTGUARD_TEST_INPUT=1`), then drop the blanket rule |
| 4 | **Apps other than Claude / ChatGPT** | out of scope | untouched | add to `TARGETS` in `capture.py` |
| 5 | **Clean copies stay 7 days** in `%LOCALAPPDATA%\AgentGuard\clean` | apps attach by path and reuse the file | they hold pseudonyms only | needs May's / CISO approval, see CONTRACT_CHANGE.md |
| 6 | **Agent stopped or crashed** | nothing can scan | capture exits with it; the employee is NOT protected until the agent restarts (tray shows red while the agent is up but capture is down) | autostart + a watchdog task |
| 7 | Browser channel never tested with the real extension | waiting for the pinned extension id | - | - |
| 8 | Detection quality | the agent uses the mock detector until Agam's code is merged | IDs only | integration day 22.12 |

Test-only switch (never set in production): `AGENTGUARD_TEST_INPUT=1` makes the capture accept injected keys that carry the
tag `0xA6E57E57`. Used by the automated live tests.
