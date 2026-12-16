# Desktop capture: decision (16.12.2026) — FINAL for the method; implementation next

Scope: typed text and attached files in the **Claude** and **ChatGPT** Windows apps. No TLS
decryption, no certificates (hard constraint). Direct drag-and-drop is out of scope.

## What is known and what is not

| Claim | Status | Source |
|---|---|---|
| ChatGPT Windows app is an Electron (Chromium) wrapper | reported 2024, not re-checked for the current version | [Windows Latest](https://windowslatest.com/2024/10/18/i-tried-the-official-chatgpt-app-for-windows-11-its-just-an-electron-based-chrome-wrapper) |
| Claude Desktop is Electron; its UI Automation tree is incomplete (unlabeled buttons, input field problems with screen readers, input not focusable in Cowork) | user bug reports, unconfirmed by Anthropic | [claude-code #35257](https://claudeissues.com/issue/35257-accessibility-22-unlabeled-icon-only-buttons-missing-aria-labels-wcag-4-1-2) |
| Plugin `hooks.json` hooks are silently skipped in Claude Desktop/Cowork on Windows | user bug reports, some closed, status unclear | [claude-code #27398](https://claudeissues.com/issue/27398-bug-cowork-plugin-hooks-from-hooks-hooks-json-never-fire-setting-sources-user-ex) |
| Windows common file dialog is a standard native control | known Windows behaviour (not tested here) | — |
| **Nothing below was run against the real apps yet** | | |

## Pluto expert's four spikes (meeting 14.12) mapped to our options

1. *Plugins/hooks on a private account* (his spike 1) → **rejected for now**: the reports above say hooks
   do not fire in Desktop/Cowork on Windows, and they target the agent mode, not the plain chat box.
   Re-check only if a release note says otherwise.
2. *Low-level file monitoring* (spike 2, e.g. ETW file events) → can **detect** that the app opened a
   sensitive file, cannot cleanly replace it. Not needed if option (b) works.
3. *High-level: detect the file-selection window and intervene* (spike 3) → **our option (b)**.
4. *Windows events can block, not only detect / extension for the browser* (spike 4) → the browser part
   is already Shai's extension.

LLM-as-a-judge (his trick) is excluded by the team: content must not leave the PC.

## Decision

| Need | Method | Why |
|---|---|---|
| **Files** | **(b) file-dialog interception.** When the foreground app is Claude/ChatGPT and a common open-file dialog (`#32770`) appears, wait for the chosen path (the "File name" edit control is a standard Win32 control, so UIA/`WM_GETTEXT` is reliable there), scan the file, show the worker window, then write the **clean copy's path** into the same box before OK completes. | Does not depend on the Electron UI tree. |
| **Typed text** | **(a') keyboard hook + clipboard read/write**, not UIA tree reading. A low-level keyboard hook sees Enter while the AI app is in the foreground; the agent swallows that Enter, reads the box with Ctrl+A / Ctrl+C (clipboard saved and restored), scans, shows the window, replaces with Ctrl+A / Ctrl+V of the clean text, then sends Enter. | Works even if the UIA tree is incomplete. Needs a spike to confirm Enter timing in both apps. |
| **Pasted text / pasted files** | **(c) clipboard swap** when the foreground app is Claude/ChatGPT (`CF_UNICODETEXT`, `CF_HDROP`). | Cheap, reliable, catches paste before it lands. |
| **Send by mouse click** | **Known gap.** A click on the send button is not seen by a keyboard hook. Mitigation to test: UIA `Invoke` pattern on the send button if exposed, else a mouse hook on the bottom area of the window. If neither is reliable, document it: *"send with Enter is protected; click is not"*. | Honest fallback agreed in the plan. |

## Fallback if the probe fails in an app
Agreed fallback: for that app, protect **files (b) and paste (c) only**, and tell the employee in the
tray that typed text there is not intercepted; log nothing as "safe". State it in the demo.

## Probe to run before building (≈30 min, on the demo PC, with test text only)
1. Foreground window class / process name of each app (confirms Electron and the exe names).
2. With `uiautomation` (pip), dump only control types and names of the window (no chat content):
   is there an `Edit`/`Document` control for the input box, with a ValuePattern?
3. Press Enter with the hook installed: can it be swallowed and re-sent with a delay?
4. Open the attach dialog: class `#32770`? can the file-name edit be read and written?
5. Write results here and flip this file from PROVISIONAL to FINAL.

Restored answers in desktop: show them in a window opened from the tray (Michal's restore panel via
`engine.vault.panel` / `RestoreApi`), pasting the AI's answer there — no need to touch the app.

## Probe results, 16.12.2026, Claude Desktop (Windows 11, MSIX package), `python -m agent.desktop.probe`

| Check | Result |
|---|---|
| Framework | **Electron confirmed**: top window class `Chrome_WidgetWin_1`, exe `claude.exe`. |
| UI Automation tree of the chat | **Not usable.** Only the outer window is visible (24 controls: panes, 4 caption buttons, 4 empty `RootWebArea` documents). No input box, no send button. Setting the Windows screen-reader flag (SPI_SETSCREENREADER, restored to 0 afterwards) raised it to 43 controls, still nothing inside the page. → Reading/writing the box through UIA is ruled out; typed text must use the keyboard hook + clipboard method. |
| File dialog (attach button) | **Works for option (b).** Standard dialog: class `#32770`, owner `claude.exe`, title "Open". The `File name:` control is an `Edit` (AutomationId `1148`) with a **writable ValuePattern**. |
| Keyboard hook sees Enter | A global hook (`pynput`) fired on an Enter press while using the app; **the foreground exe was not recorded** (probe bug, fixed). Re-run once to confirm it is `claude.exe`. |
| Swallowing Enter and re-sending later | **Not tested yet.** This is the main open risk for typed text. |
| Send by mouse click | Not tested; still a known gap. |
| ChatGPT Desktop | **Not tested**: the app is not installed on this PC. |

Decision stays as in the table above; typed text is now explicitly *not* via UIA. Next: prototype the
Enter-swallow + Ctrl+A/C/V flow against Claude Desktop with test text, then repeat on ChatGPT Desktop.

## Attach-method test, 16.12.2026, Claude Desktop (`probe attach`, one test file per method)

| Method | Could we see it? | Could we stop or replace it before it reaches the app? |
|---|---|---|
| **1. Paperclip → open-file dialog** | **Yes.** Dialog of class `#32770` owned by the app appeared and closed; the `File name` box (Edit id 1148) was readable by plain Win32 `WM_GETTEXT`. | **Yes, in principle** (option b): write the clean copy's path into that box before OK. *Caveat:* in this run the box held a bare name, not a full path; for the real thing we must also read the dialog's current folder, or use the selected item's full path. Not yet tested: writing the box. |
| **2. Copy file in Explorer, Ctrl+V in the app** | **Yes.** Clipboard change with a file list (`CF_HDROP`: count, extensions, sizes) while Explorer was in front, then Ctrl+V seen with `claude.exe` in front. | **Yes, with the same hold mechanism as typed text:** swallow Ctrl+V, scan, swap the clipboard to the clean copy, re-send Ctrl+V. Not yet tested. |
| **3. Drag from Explorer into the window** | **Only heuristically.** Left button pressed in `explorer.exe`, released over `claude.exe` after 1.3 s. We cannot tell which file. | **No.** The drop goes straight to the app. Matches the plan: out of scope. Mitigation: warn in the tray ("a file was dragged into Claude and was not scanned") and log an `unresolved` event. |

Tool notes: the probe crashed twice (segfault) around the moment a file dialog opened or closed, then ran clean once the Win32 calls got
explicit argument/return types, the dialog watcher stopped using UI Automation from a thread, and open-handle polling (psutil) was made opt-in.
**Root cause is not proven** (several things changed at once; polling alone for 40 s without dialog activity did not crash). Rules for the real
capture code: typed ctypes signatures; no UIA/COM in ad-hoc threads (dedicated thread or Win32 only); run capture in its own supervised
process (restart on crash, tray shows "protection off" meanwhile, never a silent "safe"); no open-handle polling; add a soak test that
opens/closes dialogs repeatedly.

Conclusion: dialog + paste are interceptable, drag-and-drop is detect-only, typed text needs the hold mechanism (next prototype).

## Typed-text test, 16.12.2026, Claude Desktop (`typed_proto.py`, run by May)

**Works.** Enter in Claude Desktop was held by a global keyboard hook, the box was read with Ctrl+A / Ctrl+C, digits were replaced by `X`
(stand-in for `Engine.scan`), the text was pasted back with Ctrl+V and Enter was re-sent. Claude received `my id is XXXXXXXXX`; a two-line
message (Shift+Enter between the lines) also arrived correct. Overhead of the whole hold/read/replace/send cycle: about 0.3 s (without the
approval window).

| Detail | Result |
|---|---|
| Plain Enter | held and re-sent by the prototype |
| Shift+Enter (new line) | untouched |
| Unchanged text | sent as it was |
| Not yet verified | the employee's own clipboard text coming back; ChatGPT Classic and the new ChatGPT; behaviour while a window waits for the employee for many seconds; non-text clipboard content (lost today) |
| Known gap | sending with the mouse (send button) is not held |

Bug found on the way (keep in the real code): in `pynput`, `listener.suppress_event()` **raises**; any code after it never runs. Start the work first,
call `suppress_event()` last.

Design rule for the real agent: the hold is only "wait for the scan and the employee's decision". In `warn` mode (default) the employee can always
send the original; only `enforcement="block"` removes that option. If scanning fails, the employee sees what was not scanned and decides; the agent
never releases silently.

Status: typed text **works** in Claude Desktop, the new ChatGPT app and ChatGPT Classic.

## New ChatGPT app (package OpenAI.Codex, `chatgpt.exe`), 16.12.2026

| Check | Result |
|---|---|
| Framework | Electron (`Chrome_WidgetWin_1`), like Claude Desktop. |
| UI Automation | Same as Claude: only the outer window (16 controls, caption buttons, one empty `RootWebArea`); no input box. Typed text must use the keyboard-hook + clipboard method. |
| Attach: file dialog | **Seen.** `#32770` dialog owned by the app; "File name" box readable (it held a bare name again, not a full path). |
| Attach: Explorer copy + Ctrl+V | **Seen.** File list on the clipboard (extension, size) and Ctrl+V with `chatgpt.exe` in front. |
| Attach: drag from Explorer | **Seen only heuristically** (press in `explorer.exe`, release over `chatgpt.exe`); cannot be stopped. |
| Typed text (hold Enter, read, replace, send) | **Works** (May's run, 11:21): `my id is 123456782` → 18 chars read, 9 changed, pasted back, Enter re-sent in 0.32 s. Enter in other apps (terminal) was ignored. What the app displayed was not pasted back into the log, so receipt is confirmed by the full cycle log only. |
| ChatGPT Classic (`ChatGPT Classic.exe`, package OpenAI.ChatGPT-Desktop) | See the Classic section below. It is the plain chat app, so it may be the one C2's employees use. |

Both OpenAI apps come from the official Store listings (IDs 9PLM9XGG6VKS and 9NT1R1C2HH7J, per OpenAI's own docs); the first is the new
coding-oriented app, the second is the classic chat app.

## ChatGPT Classic (`chatgpt classic.exe`), 16.12.2026

| Check | Result |
|---|---|
| Framework / UI Automation | Electron (`Chrome_WidgetWin_1`); only the outer window and an empty `RootWebArea` (14 controls); no input box. Same as the other two apps. |
| Attach: file dialog | **Seen** (`#32770` owned by the app; File-name box readable, bare name again). |
| Attach: Explorer copy + Ctrl+V | **Seen** (file list on clipboard; Ctrl+V in `chatgpt classic.exe`). |
| Attach: drag from Explorer | **Seen only heuristically**; cannot be stopped. |
| Typed text | **Works** (May's run, 11:27): 21 chars read, 9 changed, pasted back, Enter re-sent in 0.31 s; Enter in the terminal was ignored. |

Pattern across all three apps: identical behaviour, so one capture implementation with a list of target executables
(`claude.exe`, `chatgpt.exe`, `chatgpt classic.exe`, all with window class `Chrome_WidgetWin_1`) should serve them.

## FINAL DECISION (16.12.2026)
One capture process, three target apps (`claude.exe`, `chatgpt.exe`, `chatgpt classic.exe`, window class `Chrome_WidgetWin_1`):
- **Typed text:** global keyboard hook holds Enter, reads the box with Ctrl+A/Ctrl+C, runs the agent's scan and approval window, pastes the result, re-sends Enter. Proven in all three apps (≈0.3 s without the window).
- **Files, paperclip:** file-dialog interception (`#32770`, File-name Edit id 1148). Seen in all three; writing the clean path is not yet tested.
- **Files, paste:** hold Ctrl+V, swap `CF_HDROP` to the clean copy, re-send Ctrl+V. Seen in all three; swap not yet tested.
- **Drag and drop, send by mouse click:** not interceptable. Tray warning + `unresolved` event. Stated as a limit in the demo.
- **Not used:** UI Automation tree (empty in all three), plugin hooks, open-handle polling.

## Open-file dialog interception, live test 16.12.2026, Claude Desktop (`dialog.py`)
Three attachments through the paperclip dialog, each held, scanned, shown in the approval window, then replaced by the clean copy:
click on **Open**, **Enter**, and a third attach (double-click or Open; the log did not say which). All three: `attached_clean`, a
`risk_remediated` event, the clean copy had the ID replaced, originals untouched. Real dialog facts used: folder from the control
`ToolbarWindow32` id 1001 ("Address: <path>"), name from `Edit` id 1148 (direction marks stripped, extension recovered from the folder
when Explorer hides it), `Button` id 1 = Open, `SHELLDLL_DefView` id 1121 = the list.
Not yet tried live: the two ChatGPT apps, multi-file selection, a Save dialog (must pass through), Cancel and the address bar
(must pass through), a folder double-click (must navigate), a file whose extension Explorer hides.
