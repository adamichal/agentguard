# AgentGuard

**Protects sensitive data when employees work with AI chats.**

Employees paste contracts, customer lists and salary reports into ChatGPT and Claude, and that data leaves the organization. AgentGuard holds the message or file before it is sent, finds the sensitive data, and replaces it with consistent pseudonyms. The chat gets a clean version it can still work with, and when the answer comes back, the real values can be restored.

Scanning, cleaning and restoring all happen on the employee's computer. The server only holds the policy and receives events that carry no content. It works on Hebrew and English.

## Quick start (Windows)

Requires Python 3.12 or later, Node.js and Chrome. From the repository folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

The script installs everything, starts the server, the management console and the agent, connects the agent to the server and registers the browser extension. The first run takes a few minutes.

**One manual step:** load the extension in Chrome (Chrome does not allow a script to do it). Open `chrome://extensions`, turn on *Developer mode*, choose *Load unpacked* and select the `extension` folder.

Then open the console at http://localhost:5173 (development login: `admin` / `admin-dev-password`, plus a 6-digit code from an authenticator app; the secret is in [SETUP.md](SETUP.md)). Stop everything with `.\start.ps1 -Stop`. More detail: [Running it](#running-it) and [SETUP.md](SETUP.md).

## Example

| | Text |
|---|---|
| **The employee wrote** | Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract. |
| **The chat receives** | Our client Mr. `PERSON_001`, ID number `ID_001`, phone `PHONE_001`, email `EMAIL_001`, signed the contract. |
| **After restoring** | Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract. |

Amounts are replaced with a range (for example "1 to 5 million ₪", shown in Hebrew). This is one-way by design, so they are not restored.

## The system at a glance

```mermaid
flowchart LR
    subgraph PC["Employee's computer"]
        EXT["Browser extension<br/>(ChatGPT, Claude, Gemini)"]
        APP["Desktop apps<br/>(Claude, ChatGPT)"]
        AGENT["Local agent"]
        ENG["Engine<br/>adapters, detector, planner, vault"]
        EXT -- "Native Messaging" --> AGENT
        APP -- "capture" --> AGENT
        AGENT --> ENG
    end
    subgraph SRV["Server"]
        API["API<br/>policy, enrollment, events"]
        CON["Management console"]
        CON --> API
    end
    AGENT -- "policy (pull)" --> API
    AGENT -- "events, no content (push)" --> API
```

There are three places where code runs: the **browser** (extension), the **employee's PC** (agent and engine) and the **server** (API and console). The pieces talk through fixed, shared data models in `contracts`.

## Repository map: what each module does

### `contracts/` — the shared language
Pydantic models (`Policy`, `Finding`, `EditPlan`, `MetadataEvent`, ...), the interfaces every engine part implements (`FileAdapter`, `Detector`, `Planner`, `Vault`, `EventReporter`), and the messages between the extension and the agent. It is the single source of truth: if two modules disagree, `contracts` decides. JSON Schemas and examples are generated from it. Version 1.2. See [contracts/README.md](contracts/README.md).

### `engine/` — what happens to a document
The part that understands content. It has no UI and no network.

| Folder | Responsibility |
|---|---|
| `engine/adapters` | Read and write files: Word (`docx`), PDF (`pdf`), Excel (`xlsx`). Extract text, including hidden content (white text, comments, hidden sheets, metadata), and apply the edits back to a clean copy. `doccommon` holds what they share. |
| `engine/detect` | Find sensitive data and prompt-injection attempts. Regular expressions with check digits (ID numbers, cards, IBAN), Hebrew and English rules for names, companies, places and projects, the organization's dictionary, and an optional DictaBERT name model. See [engine/detect/README.md](engine/detect/README.md). |
| `engine/plan` | Turn findings into an edit plan by the policy: pseudonym, range, redaction, removal or warning only. A dictionary term can have its own action. See [engine/plan/README.md](engine/plan/README.md). |
| `engine/vault` | Remember which pseudonym stands for which real value, so answers can be restored. Encrypted with AES-256-GCM; the key is protected by Windows DPAPI. Includes the **restore panel** (paste the chat's answer, get the original values back). |

### `agent/` — the program on the employee's PC
Runs in the tray and ties everything together. See also [agent/KNOWN_GAPS.md](agent/KNOWN_GAPS.md) and [agent/CONTRACT_CHANGE.md](agent/CONTRACT_CHANGE.md).

| Folder | Responsibility |
|---|---|
| `agent/pipeline` | The core: loads the policy (cached, refreshed from the server), runs a scan job (extract, detect, plan, residue check), keeps the device identity and enrollment, and reports events. |
| `agent/desktop` | Catches sends in the Claude and ChatGPT Windows apps (Enter key, paste, file dialog) and holds them until the employee decides. |
| `agent/nm_relay` | The small program Chrome starts for Native Messaging. It relays messages between the extension and the running agent. |
| `agent/worker_ui` | The approval window: shows what was found and what will replace it; the employee edits, approves or cancels. |
| `agent/installer` | Registers the Native Messaging host and autostart, and builds the Windows installer. |

### `extension/` — the browser side
A Chrome/Edge extension for ChatGPT, Claude and Gemini. It holds the send, passes the text or files to the agent in 512 KB chunks, and replaces them with the clean versions before the site sends them. If the agent is unreachable, nothing is sent. See [extension/README.md](extension/README.md).

### `server/` — the organization side
| Folder | Responsibility |
|---|---|
| `server/api` | FastAPI + SQLAlchemy. Enrolls devices with a code, serves the policy (with ETag), stores events, and exposes the management routes behind a login (password + TOTP). SQLite locally, Postgres in the cloud. See [server/api/README.md](server/api/README.md). |
| `server/console` | The management console (React + Vite): edit the policy and the dictionary, manage employees and enrollment codes, see devices and events. |
| `server/reporter` | A library the agent uses to send events: a durable encrypted queue on disk, sent in the background, safe to resend. See [server/reporter/README.md](server/reporter/README.md). |

### Supporting folders
| Folder | What it is |
|---|---|
| `mocks/`, `mock_agent/` | Stand-ins for development: a mock engine for the agent, and a mock Native Messaging host (digits become `X`) to try the extension without the real agent. |
| `fixtures/` | Fake documents (Word, PDF, Excel) with expected results, used by tests and evaluation. All data is fake. |
| `tests/` | Cross-module tests: `contract` (the models), `e2e` (extension against agent). Each module also has its own tests. |
| `docs/` | The C2 test corpus and report, and the console design screens. |
| `scripts/` | Development helpers used by `start.ps1`. |

## How a scan works

1. **Extract.** Text is read from the message or file, including hidden content.
2. **Detect.** Sensitive data and malicious instructions to the chat are found.
3. **Plan.** The policy decides what happens to each type of data.
4. **Approve.** The employee sees what was found and can edit, approve or cancel. If nothing was found and the file was fully scanned, no window opens.
5. **Check for residue.** The clean copy is scanned again. If a removed value still appears in it, it is not released as clean.
6. **Restore.** The employee pastes the chat's answer into the restore panel, and the pseudonyms turn back into the original values.

## Principles

- **Nothing is released silently.** If a scan fails, nothing is sent without an explicit decision by the employee.
- **The vault is encrypted.** A copy of the files will not open on another computer.
- **Pseudonyms are per conversation.** The same person keeps the same pseudonym through a conversation; a new conversation starts over. Mappings unused for 7 days are deleted.
- **Events carry no content.** The event log records the risk type, the app and the employee's response, never the content or the file name.

## Running it

Requires **Python 3.12 or later** (3.11 does not work), Node.js and Chrome, on Windows. From the repository folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

It installs everything, starts the server, the console and the agent, connects the agent to the server and registers the extension. Loading the extension in Chrome is the one manual step. Stop with `.\start.ps1 -Stop`. Everything you need, step by step (including the Claude and ChatGPT desktop apps): [SETUP.md](SETUP.md).

**The engine alone**, on a message or a sample file (after `pip install -r requirements.txt` and `pip install -e contracts`):

```powershell
python -m engine.plan.pseudonym_planner protect-text "Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract."
python -m engine.plan.pseudonym_planner protect fixtures/customers.xlsx ../customers_clean.xlsx
```

**Tests:**

```powershell
python -m pytest engine tests          # engine, contracts, integration
python -m pytest agent                 # Windows, after pip install -r agent/requirements.txt
python -m pytest server/api            # run server/reporter separately: python -m pytest server/reporter
```

## Detection quality

Measured on synthetic labeled documents and on shared fixtures. Rules alone are fast; adding the DictaBERT name model raises recall but is slower and is off by default. Current numbers: [engine/detect/eval_report.md](engine/detect/eval_report.md).

## Known limits

- In the desktop apps, sending with Enter is protected. Sending with a mouse click and dragging files in are not held.
- Images and scanned pages are not read, because there is no OCR.
- The desktop apps give no conversation id, so a pseudonym can change between messages.
- DictaBERT is off by default, so rare names and companies without a suffix such as "Ltd" can be missed.

Full list of the agent's limits: [agent/KNOWN_GAPS.md](agent/KNOWN_GAPS.md).

## Team

Agam, Michal, Shay and May. Final project, December 2026.

The PDF adapter uses PyMuPDF, which is licensed under the AGPL.
