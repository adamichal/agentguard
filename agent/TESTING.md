# Combined live test (May) - packaged build, one run

Build (already done once on 17.12, outside OneDrive because OneDrive locks the files):

```
.venv\Scripts\python -m PyInstaller agent\installer\agentguard.spec --noconfirm ^
  --distpath %LOCALAPPDATA%\agentguard_build\dist --workpath %LOCALAPPDATA%\agentguard_build\work
```

Start the agent (with window, tray and desktop capture, mock detector): in a normal PowerShell

```
cd $env:LOCALAPPDATA\agentguard_build\dist\AgentGuard
.\agentguard-agent.exe --mock
```

Mock detector finds Israeli IDs (use the valid test ID `123456782`) and a few names. Stop it from the tray ("יציאה").
Do not run the source agent at the same time (single instance).

Write PASS / FAIL / notes next to each line and send the list back.

| # | Where | Do | Expect |
|---|---|---|---|
| 1 | Tray | Look at the icon, hover | green, "AgentGuard: פעיל" |
| 2 | Claude Desktop | type `הת.ז שלי 123456782`, Enter | window opens; "אשר הכול" -> box holds `ID_001`, message sent |
| 3 | Claude Desktop | same, press "בטל שליחה" | nothing sent, box keeps your text |
| 4 | Claude Desktop | same, close the window with X | = cancel |
| 5 | New ChatGPT | as 2 | as 2 |
| 6 | ChatGPT Classic | as 2 | as 2 |
| 7 | Any app | paste a file (Ctrl+V from Explorer) of a Word with an ID | window, clean copy attached |
| 8 | Claude Desktop | attach button -> dialog -> pick ONE file -> Open | window, clean copy attached |
| 9 | Claude Desktop | dialog -> select 2-3 files together -> Open | one window, all files |
| 10 | Dialog | double-click a FOLDER | folder opens normally, no window |
| 11 | Dialog | press Cancel / use the address bar | no window, nothing broken |
| 12 | Dialog | file whose extension is hidden by Windows | still caught |
| 12b | Dialog | extension hidden, two files with the same name (bid.docx + bid.pdf), pick one | a box offers the files by full name; the chosen one is scanned and attached |
| 12c | Dialog | extension hidden, a dot in the name (bid 24.12.docx) | scanned like any other file |
| 13 | Any other app (Notepad -> Save As) | Save dialog | untouched, no window |
| 14 | Tray | menu "שחזור תשובה" | Michal's restore window opens; paste text with `ID_001` -> original ID |
| 15 | Tray | kill the capture (Task Manager: python/agentguard child) | icon turns red, then recovers |
| 16 | Window | file with no findings | no window, goes straight through |
| 17 | Claude / ChatGPT app | bring the app to the front, then another app | badge "AgentGuard: פעיל" at the bottom left of the app; gone over other apps |
| 18 | Badge | drag it, then type in the chat box without clicking it | badge stays where it was put (also after a restart of the agent); the text goes into the box |
| 19 | Badge | send a message with an ID | amber "ממתין לאישור שלך..." while the window is open, then green; red after a cancel |
| 20 | Badge | send a long file (`docs/c2-corpus/public/netivot_terms.docx`, about a minute) | after about 1 second the badge becomes amber with a spinner: "AgentGuard בודק את התוכן. נא להישאר במסך הזה עד לסיום."; the approval window opens and the spinner is gone ("ממתין לאישור שלך..."); after approval it shows again while the clean file is prepared, then green. A short text message shows no spinner at all. Seen live 29.12 (packaged build) in Claude Desktop and in ChatGPT Desktop; the file took about 7-10 s to scan on this PC |

Known gaps (expected to fail, do not count): see `agent/KNOWN_GAPS.md`.
Browser rows (extension) wait for Shai's extension id.

## Results of the automated live run, 17.12.2026 (source agent, mock detector, test-input mode)

Run by Claude on May's machine with tagged injected keys (see KNOWN_GAPS.md #3). PASS = the window opened, the clean
text / file reached the app, ID_001 instead of 123456782.

| App | Typed text | Cancel | Dialog 1 file | Dialog 2 files | Folder in dialog | Ctrl+V file |
|---|---|---|---|---|---|---|
| ChatGPT Classic | PASS | PASS | PASS | PASS | PASS (navigates) | not run |
| Claude Desktop | PASS | not run | not run | PASS | not run (same code) | PASS |
| New ChatGPT (OpenAI.Codex) | PASS | not run | not run | PASS (+ folder navigate) | PASS | PASS |

Not run: X-close of the window in the apps (proven on the packaged window alone), Save dialog, restore round trip, tray icon,
mouse clicks on Open (injected mouse is ignored by design), the browser extension.
Note for test authors: typing a path into the dialog's name box with synthetic keys loses letters to Explorer's
autocomplete; set the box text with WM_SETTEXT instead (`DialogWin.set_name`).

## Installer test, 17.12.2026 (this PC, per-user, dummy extension id)

Build: PyInstaller (see top) then `ISCC.exe /DSourceDir=... /DExtensionId=<id> /O... agent\installer\agentguard.iss`
(PowerShell; git-bash rewrites the /D switches). Result `AgentGuard-Setup.exe`, 98 MB.
- Silent install `/VERYSILENT`: exit 0; files in `%LOCALAPPDATA%\AgentGuard\app`; Chrome and Edge native-host keys point to the
  manifest; manifest `path` = the installed relay, `allowed_origins` = the id given at build time; autostart value in HKCU Run.
- **Agent running during install/uninstall** (29.12): `stop-agent.ps1` (run by Setup before it copies files and by the uninstaller) stops the installed agent, its children and the relay, only those running from the install folder, and never the uninstaller itself. Silent update with the agent running: exit 0 (was 5), the agent runs again afterwards, identity and vault unchanged. Agent not running: exit 0, it stays off. Uninstall with the agent running: exit 0 and the app folder is removed (before: exit 0 but 43 files stayed and the agent kept running). Regular (wizard) install: works with the agent running or not. "Could not be closed" case (tested with a process in the install folder that denies being terminated): Setup stops before copying anything, with the message "AgentGuard is running and could not be closed...", exit code 7 (Inno: preparing to install failed); the installed files, identity, vault and keys are unchanged and the agent is started again. Automated: `agent/tests/test_installer_stop.py`.
- Installed agent (`--mock --headless`) and installed relay: hello_ack, progress, verdict with `ID_001` over the pipe.
- Silent uninstall: exit 0; both keys, the Run value and the app folder removed. Data (`clean`, `events.jsonl`, `pipe.key`, logs)
  stays on purpose (employee's clean copies for 24 hours); a real "delete my data" step is not built.
Not tested: the wizard (no enrollment page yet), the installer on a clean second PC, SmartScreen warning for an unsigned exe.

## Enrollment page test, 17.12.2026
Installer page "Connect to your organization" (server, code, employee id; empty code = install without connecting).
Silent switches: `/SERVER=... /CODE=... /EMPLOYEE=...`; build-time default server: `/DServerUrl=https://...`.
Against a fake server speaking contract 8: good code -> identity has the server's device_id, the employee id, and the token only
DPAPI-protected (not in clear in identity.json); wrong code in a silent install -> install completes, identity unchanged;
a visible install would show the reason and offer Retry/Cancel (not clicked through yet: the wizard screen itself was not seen).

## Live run with the REAL Word/PDF adapters and the real vault, 17.12.2026 (mock detector/planner only)
Agent started without `--mock`. Fixtures `lease_agreement.docx` + `claim_letter.pdf` picked together in Claude Desktop's dialog:
- one window for both files, red banner quoting the hidden injection text of both ("Ignore all previous instructions", "SYSTEM:"),
  hidden-content counts per file; both attached clean (PDF 2 pages, DOCX). Engine level: no valid ID left in the clean outputs
  (`ID_001`, `PHONE_001`, `EMAIL_001` instead).
- Tray (stand-alone check): green shield "AgentGuard: פעיל"; menu: restore, open data folder, quit.
- Restore window (Michal's panel) from the tray: pasted `Dear ID_001, ...` -> `Dear 123456782, ...`, "1 value replaced".
Seen but not mine: the restore window is taller than a 1080p laptop screen at 125% scaling (the Copy button sits at the bottom edge).

## Real engine from Agam's branch (20.12, temporary merge, throwaway data folder)

`HybridDetector` + `PseudonymPlanner` + `XlsxAdapter` through the agent's engine on the six shared fixtures, then `finalize` (approve all):
- `lease_agreement.docx`, `claim_letter.pdf`: IDs, names, phones, emails, IBAN, cards found; hidden text flagged as PROMPT_INJECTION.
- `customers.xlsx`, `salary_report.xlsx`: coverage full, findings incl. IDs, bank accounts, hidden content, injection; clean copy produced.
- `budget_clean.xlsx`: no findings, no review needed.
- Needs `openpyxl` installed (added to `agent/requirements.txt`); without it Excel is reported as not scanned (fail-safe).
- Not yet done: the same through the live desktop apps, speed on a 20-page file with DictaBERT, rebuilt installer with the new dependencies.

### 20.12 follow-up: installer with Agam's engine
- Silent install of the rebuilt `AgentGuard-Setup.exe` (Agam's branch merged in a temp copy): exit 0; installed relay + agent (throwaway data folder) turned `ת.ז 123456782 והמייל a.b@example.com` into `ID_001` / `EMAIL_001`; silent uninstall exit 0 removed app folder, Chrome/Edge host keys and the Run entry; user data kept.
- Speed (rules only, DictaBERT/transformers not installed on this PC): ~420-paragraph Hebrew Word file (~20 pages, 3,362 findings): scan 3.2 s, finalize 3.0 s. Full NER speed not measured.
- Still open: real detector through the live desktop apps; the same with the extension.

### 20.12 live run: Claude Desktop with Agam's real engine (rebuilt packaged agent, test-input mode, throwaway data folder)
- Typed `שלום, אני דוד כהן, ת.ז 123456782, טלפון ..., מייל ...` + Enter: window listed `PERSON_001` (name found, the mock never did), `ID_001`, `PHONE_001`, `EMAIL_001`; "אשר הכול" -> box/message held `שלום, אני PERSON_001, ת.ז ID_001, טלפון PHONE_001, מייל EMAIL_001`. PASS.
- Open dialog, 3 files together (`lease_agreement.docx`, `customers.xlsx`, `claim_letter.pdf`): one window, red injection banner quoting the PDF's and the Excel file's hidden instructions (English and Hebrew); approved: all three attached as clean copies. Clean copies re-read: no real value left (ID, phone, emails, card, name), tokens only. PASS.
- `events.jsonl`: 3 `risk_remediated` file events, no file names or values. PASS.
- Not run: ChatGPT apps with the real engine, cancel/X paths, real extension. Windows' own dialog rejects several absolute paths typed in the name box (not our code); pick the files in the list instead.

### 20.12 live run: both ChatGPT apps with Agam's real engine (same packaged build, test-input mode, throwaway data folder)
| App | typed text | cancel button | X-close | 3 files via dialog | Ctrl+V files |
|---|---|---|---|---|---|
| New ChatGPT | PASS (`PERSON_001`, `ID_001`, ...; sent as tokens) | PASS (nothing sent, box keeps text) | not run | PASS (one window, injection banner for PDF + Excel, all 3 attached) | not run |
| ChatGPT Classic | PASS (window with the same findings) | not run | PASS (= cancel, text stays) | not run | PASS (2 files, one window, injection banner, both attached) |
- Clean copies of all runs re-read: no ID, phone, email, card or injection address left. `events.jsonl`: only `risk_remediated`, no names or values.
- Classic shows "This app will retire on January 30, 2027": lowest priority of the three apps.
- Left in the apps (drafts, not sent): new ChatGPT has 3 clean attachments in its box; Classic has 2 clean attachments plus the typed text WITH the fake original values (unscanned draft, never sent).
- Still not run anywhere: Save dialog, tray Quit, the real browser extension.

### 20.12 follow-up fixes (Michal's review of PR #10), branch `may/followup-fixes`
1. Block mode: replacement text of a locked op can no longer be edited (`agent/worker_ui/decision.py`; test `test_block_mode_ignores_edited_replacement_of_a_locked_op`).
2. Cancel from the extension now stops the work: a request cancelled while queued never scans, one cancelled during the scan never opens the window, and an open window is closed (`SubprocessWorker` kills it). Tests in `test_nm_session.py` / `test_service.py`; live check with the source agent: 2 window processes while open, 0 three seconds after the cancel. The scan itself still runs to its end once started (not interruptible).
3. Vault `retention_days` comes from the policy's `mapping_retention_days` at agent start (was hard-coded 7); a policy change applies after a restart.
4. Open question for Yair (not changed): in block mode an unscannable file (scanned PDF, unsupported type) can still be sent as the original.
