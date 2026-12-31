# AgentGuard: everything you need to run it on your PC

One document. It takes a Windows PC with **nothing installed** to AgentGuard holding a message in the **Claude** or **ChatGPT desktop app**
(and, if you want, in the browser), scanning it on the PC, asking you to approve, and sending the clean version.

Everything is processed locally. No certificate is installed and TLS is not decrypted. The server (which this script also starts for you)
only ever receives metadata: categories and counts, never values or file names.

**Fast path:** do Part 1, then run `start.ps1` (Part 2), then test in the desktop app (Part 3). Everything else is reference.

---

## Part 1: install these once

| Need | Notes |
|---|---|
| Windows 10 or 11, 64-bit | An ordinary office PC. No GPU. |
| **Git** | https://git-scm.com/download/win |
| **Python 3.12 or newer** (3.13 is fine) | https://www.python.org/downloads/ . Tick **"Add python.exe to PATH"**. **3.11 does not work** (the vault code uses newer syntax). |
| **Node.js** (includes npm) | https://nodejs.org . Used by the management console. |
| **Claude desktop** and/or **ChatGPT desktop** | Installed and **signed in**. These are the apps AgentGuard protects. |
| Chrome | Only for the browser extension (Part 4). The desktop apps do not need it. |
| WebView2 runtime | The approval window needs it. Already present on Windows 11 and up-to-date Windows 10; `start.ps1` tells you if it is missing. |

**Put the code in a normal folder such as `C:\dev`. Do not use OneDrive or another synced folder.** OneDrive locks files and breaks installs and builds.

```powershell
cd C:\dev
git clone https://github.com/adamichal/agentguard.git
cd agentguard
```

---

## Part 2: run it

In PowerShell, from the `agentguard` folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

The first run takes a few minutes. It does all of this and stops with a clear message if any step fails:

1. Checks Python 3.12+ and Node.js.
2. Checks that the Claude and ChatGPT desktop apps and WebView2 are present (warnings only).
3. Creates `.venv` and installs the Python packages (`contracts` first, which is required).
4. Installs the console packages (`npm install`).
5. Starts the **server** (http://127.0.0.1:8000) and the **console** (http://localhost:5173).
6. Gets an enrollment code from the local server and **enrolls this PC** as employee `E-17`.
7. Starts the **agent**, including **desktop capture**, and waits until it reports `desktop capture: running`.
8. Registers the browser extension host for Chrome and Edge.
9. Prints what is left to do.

When it finishes you should see a **green shield in the tray** (click the `^` next to the clock if it is hidden).
Hover: "AgentGuard: פעיל". A **red** shield means the agent is up but desktop capture is down: quit from the tray and run the script again.

Options:

| Command | Meaning |
|---|---|
| `.\start.ps1 -Stop` | Stop what the script started (server, console, agent) |
| `.\start.ps1 -StopInstalled` | First quit an **installed** AgentGuard (from `AgentGuard-Setup.exe`). Only one agent can run per user. |
| `.\start.ps1 -Mock` | Agent with the mock detector (finds only a valid Israeli ID and a few names) |
| `.\start.ps1 -Employee E-18` | Enroll as another employee id |
| `.\start.ps1 -Reinstall` | Install the Python packages again |
| `.\start.ps1 -SkipExtension` | Do not register the extension host |
| `.\start.ps1 -Autostart` | Also start the agent at Windows login (off by default) |
| `.\start.ps1 -NoBrowser` | Do not open Chrome pages |

Logs are in `%LOCALAPPDATA%\AgentGuard\dev-run` (`agent.err.log`, `server.log`, ...). The script is for **development**: it uses the dev admin password of the local server.

If you ever installed AgentGuard with the installer, the script refuses to start a second agent and tells you to use `-StopInstalled`.

---

## Part 3: use it in the Claude or ChatGPT desktop app

Open the app (restart it if it was already open before the agent started) and make sure you are signed in.

### Typed text
1. Click in the message box and type fake data with a **full name**, for example:
   `שלום, אני דוד כהן, ת.ז 123456782, טלפון 050-1234567, מייל david@example.com`
   (`123456782` is a valid test ID. Invalid IDs are ignored by the detector on purpose. A lone first name is not found.)
2. Press **Enter on the keyboard**. The message is held and the approval window opens (Hebrew, right to left) with each finding and its
   replacement (`PERSON_001`, `ID_001`, `PHONE_001`, `EMAIL_001`).
3. **"אשר הכול"** puts the clean text in the box and sends it. **"בטל שליחה"**, or closing the window with X, cancels: nothing is sent and your text stays.

### Files
- Attach with the app's attach button. When the Windows open-file dialog shows, pick the file and press Open. AgentGuard scans it, shows
  one window (several files picked together = one window), and attaches the **clean copy** instead.
- Pasting a file with Ctrl+V from Explorer works the same way.
- Types: Word (`.docx`), PDF, Excel (`.xlsx`). Others are reported as "not scanned" and you decide.
- Hidden text (for example white text with an instruction) gets a **red banner** that quotes it.
- Fake test files: `docs\c2-corpus\demo\` (`C2_claim.docx`, `C2_partial_bill.xlsx`, ...).

### Restoring real values in an answer
Copy the AI's answer, then tray icon, right-click, **"שחזור תשובה"**, and paste. Real names, IDs, companies and phones come back.
Amounts stay as ranges, by design. Restoring is manual in the desktop apps.

---

## Part 4: browser extension (optional)

Chrome does not let a script do this, so it is manual:

1. `chrome://extensions`, turn on **Developer mode**.
2. **Load unpacked**, choose the `extension` folder.
3. The extension ID must be `ddkadcfaffefijndpiicnpejjahjnkik` (fixed by the `key` in `extension/manifest.json`).
4. Open claude.ai or ChatGPT (refresh the tab), type `הת.ז שלי 123456782` and send. The approval window opens, and after approval the chat receives `ID_001`.

---

## Part 5: the console

http://localhost:5173 , user `admin`, password `admin-dev-password`, plus a 6-digit code from an authenticator app.
Add this secret **by hand** to the authenticator: `JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP`.

- **Events** shows what the agent reported (metadata only: category, counts, no values, no file names).
- **Employees** and **Codes** create employee ids and enrollment codes (a code is shown once).
- The policy and the dictionary can be changed there and reach the agent within about 5 minutes.

The dev password and secret are defaults for development only. In production the server refuses to start with them (`AGENTGUARD_ENV=production`).

---

## Part 6: doing the steps by hand (if `start.ps1` fails)

```powershell
py -3.13 -m venv .venv                  # or 3.12; never 3.11
.venv\Scripts\activate
pip install -e contracts                # FIRST, or pip says "No matching distribution found for agentguard-contracts"
pip install -r requirements.txt -r agent/requirements.txt -e "server/api[test]"
cd server\console; npm install; cd ..\..
```

Window 1, server: `cd server\api` then `..\..\.venv\Scripts\python -m uvicorn app.main:app --reload` (check http://127.0.0.1:8000/healthz).
Window 2, console: `cd server\console` then `npm run dev`.
Then in the console create an employee (`E-17`) and a code, and in window 3:

```powershell
.venv\Scripts\python -m agent enroll --server http://127.0.0.1:8000 --code <CODE> --employee E-17
.venv\Scripts\python -m agent                  # keep open; the log shows "desktop capture: running"
.venv\Scripts\python -m agent register --extension-id ddkadcfaffefijndpiicnpejjahjnkik --dev    # for the browser
```

`register --dev` also adds autostart at login: the `AgentGuard` value under `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` points at `agentguard-agent.bat` (in `%LOCALAPPDATA%\AgentGuard`), which enters the repository and runs `python -m agent`, so it works from any folder, also with spaces or Hebrew letters in the path. `.\start.ps1 -Stop` stops an agent started this way. To remove the autostart: run `.\start.ps1` without `-Autostart`, or `python -m agent unregister` (it also removes the `.bat`).
Run only one agent.

---

## Part 7: a real installer for other PCs (optional)

`start.ps1` runs from source. To give the agent to another PC as a normal program, build an installer **once** on a PC that has Part 1, plus
**Inno Setup 6** (https://jrsoftware.org/isdl.php). Use PowerShell (Git Bash rewrites the `/D` switches). Build outside OneDrive.

```powershell
# 1. package the agent (venv from Part 6)
python -m PyInstaller agent\installer\agentguard.spec --noconfirm `
  --distpath $env:LOCALAPPDATA\agentguard_build\dist --workpath $env:LOCALAPPDATA\agentguard_build\work

# 2. build the installer; ALWAYS pass the pinned extension id
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" `
  "/DSourceDir=$env:LOCALAPPDATA\agentguard_build\dist\AgentGuard" `
  "/DExtensionId=ddkadcfaffefijndpiicnpejjahjnkik" `
  "/O$env:LOCALAPPDATA\agentguard_build" agent\installer\agentguard.iss
```

Result: `%LOCALAPPDATA%\agentguard_build\AgentGuard-Setup.exe`. Build from the **current `main`**: an installer built before PR #35 still has the
Hebrew-keyboard bug (Part 8).

On the other PC (it needs only the desktop apps, not Python or Git):
1. Run `AgentGuard-Setup.exe`. It installs **per user**, with no administrator rights.
2. SmartScreen warns because the file is **unsigned**: **More info**, then **Run anyway**.
3. On "Connect to your organization": leave all three boxes empty to install **without a server** (default policy, events stay on that PC),
   or enter the server address, enrollment code and employee id. A server address must be `https://`, except `localhost`.
4. The app is copied to `%LOCALAPPDATA%\AgentGuard\app`, registered for Chrome and Edge, and set to start at login. Silent install:
   `/VERYSILENT` (with `/SERVER=... /CODE=... /EMPLOYEE=...` to enroll).
   Setup closes a running AgentGuard (the agent, its helper processes and the relay, only those that run from the install folder) before it copies
   files. A silent install or update starts the agent again afterwards if it was running before; if it was not running it stays off. If the agent cannot be closed, Setup stops
   before changing anything (exit code 7) and the installed copy keeps working: quit AgentGuard from the tray and run Setup again. The uninstaller closes it the same way. Your data
   (vault, identity, logs, queued events) is never touched.
5. Then use it exactly as in Part 3.

**Dev run and installed copy cannot run together.** Stop one before using the other (`.\start.ps1 -Stop` / `-StopInstalled`).

**What a dev run changes in an installed copy.** `-StopInstalled` only quits it. But a normal `start.ps1` run (without `-SkipExtension`) also runs
`agent register --dev`, which points the Chrome and Edge native host at the **source** agent, and (without `-Autostart`) removes the installed
copy's autostart value. To get the installed setup back, run `AgentGuard-Setup.exe` again, or run
`& "$env:LOCALAPPDATA\AgentGuard\app\agentguard-agent.exe" register --extension-id ddkadcfaffefijndpiicnpejjahjnkik --install-dir "$env:LOCALAPPDATA\AgentGuard\app" --relay "$env:LOCALAPPDATA\AgentGuard\app\agentguard-relay.exe"`.
`start.ps1 -SkipExtension` leaves all of that alone.

---

## Part 8: known limits (say them out loud in a demo)

| Limit | What happens |
|---|---|
| **Sending with the mouse** in the desktop apps | **Not held.** Only **Enter** is intercepted. |
| **Hebrew keyboard layout** | Older builds pressed Ctrl+A/C/V by letter and could read the box as empty and let the message out **unscanned**. Fixed on `main` (PR #35). An installer built before that still has it: rebuild, and test once with the Hebrew layout on. |
| **Unreadable input box** | Capture treats it as empty (breaks the fail-safe rule). Open decision with the mentor. |
| **Drag and drop** of files into an app | Not held (tray warning and an `unresolved` event). Attach with the button or Ctrl+V. |
| **Text typed by software** (AutoHotkey, remote desktop, on-screen keyboard, speech typing, password-manager auto-type) | Ignored on purpose, goes out unscanned. |
| **Names** | Only **full names** are found. |
| **Agent not running** | Nothing is protected. Green tray = on. |
| **One mapping per desktop app** | All chats in one app share tokens. |
| **Clean copies stay 24 hours** in `%LOCALAPPDATA%\AgentGuard\clean` | A file re-attached after that is scanned again. |
| **Unsigned installer** | SmartScreen warning. |
| **Browser: restoring answers** | The extension now asks the agent to restore answers on the page itself (PR #33: the first answer of a new chat, a page reload, and a fallback when the site's answer selector is stale). **It has not been confirmed on the live ChatGPT and Claude pages yet**, and text inside an editable element (for example an email card) deliberately keeps its tokens. Use the tray panel as the fallback. In the desktop apps restoring is always manual. |
| **Browser: text box or send button not recognized** | The extension now falls back to finding them when the site's selectors are stale (PR #33), but this is a safety net, not a fix for the selectors, and it is not confirmed live. If a message ever goes out without the approval window, treat the site's selectors in `extension/sites.js` as out of date. |

More: `agent\KNOWN_GAPS.md`, `agent\desktop\DECISION.md`, test log `agent\TESTING.md`.

---

## Part 9: when something does not work

| Symptom | Check |
|---|---|
| Script: "Python 3.12 or newer is needed" | Install 3.12 or 3.13. If `.venv` exists with an older Python, delete the `.venv` folder. |
| Script: "An INSTALLED AgentGuard is running" | Quit it from the tray, or `.\start.ps1 -StopInstalled`. |
| `No matching distribution found for agentguard-contracts` | Install `contracts` before everything else (Part 6). |
| Scripts are blocked | Run with `powershell -ExecutionPolicy Bypass -File .\start.ps1`. |
| No tray icon | The agent is not running. Run the script again. "Already running" means one is up: look in the hidden tray area. |
| Red tray icon | Capture is down. Quit from the tray, run again. Read `%LOCALAPPDATA%\AgentGuard\capture.log`. |
| Enter sends straight away, no window | The app is not Claude or ChatGPT; or a build older than PR #35 with a Hebrew layout; or the keys were typed by software. |
| A message with no findings goes straight through | Correct: no findings and full coverage means nothing to approve. |
| Approval window blank or never opens | WebView2 runtime missing (Part 1). |
| Extension cannot reach the agent | The agent is not running, or the extension ID is not `ddkadcfaffefijndpiicnpejjahjnkik`. |
| `Enrollment failed` | The code was used or expired, or the employee id was not added (the script does both for you). |
| Agent works but no policy from the server | The server is not running, or the enrollment step did not complete. |
| Tests fail with "Access is denied" on the pipe | An agent is running and holds `\\.\pipe\agentguard-<user>`. Stop it and run `python -m pytest -q --ignore=server/api` again. |
| Build or install fails with files "in use" | The folder is inside OneDrive. Move it. |

---

## Part 10: stop and clean up

- Stop: `.\start.ps1 -Stop`. Quit the agent from the tray ("יציאה").
- Uninstall the installed copy: Settings, Apps, **AgentGuard**. It removes the app, the Chrome and Edge keys and the autostart entry.
- **Data stays on purpose** in `%LOCALAPPDATA%\AgentGuard` (clean copies for 24 hours, the vault, logs). There is no "delete my data" step yet: delete that folder by hand.
- The dev run's logs and pids are in `%LOCALAPPDATA%\AgentGuard\dev-run`.

## The rules this project keeps

- Scanning happens **on the PC**. Content never goes to a server.
- The server receives **metadata only**: categories and counts, never values, file names or hashes.
- No certificate is installed and TLS is not decrypted.
- If a scan fails or is partial, the original is never released silently: the employee sees what was not scanned and decides.
- Default is **warn, the employee decides**. Blocking only for categories the policy marks `block`.
- Tests use **synthetic data only**. Never real client files.
