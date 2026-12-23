# AgentGuard

**Protects sensitive data when employees work with AI chats.**

Employees paste contracts, customer lists and salary reports into ChatGPT and Claude, and that data leaves the organization. AgentGuard holds the message or file before it is sent, finds the sensitive data, and replaces it with consistent pseudonyms. The chat gets a clean version it can still work with, and when the answer comes back, the real values can be restored.

Scanning, cleaning and restoring all happen on the employee's computer. It works on Hebrew and English.

## Example

| | Text |
|---|---|
| **The employee wrote** | Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract. |
| **The chat receives** | Our client Mr. `PERSON_001`, ID number `ID_001`, phone `PHONE_001`, email `EMAIL_001`, signed the contract. |
| **After restoring** | Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract. |

Amounts are replaced with a range (for example "1 to 5 million ₪", shown in Hebrew). This is one-way by design, so they are not restored.

## How it works

```mermaid
flowchart TD
    A["Message or file"] --> B["Local agent holds the send"]
    B --> C["Extract text, including hidden content"]
    C --> D["Detect sensitive data and malicious instructions"]
    D --> E["Plan replacements by the organization's policy"]
    E --> F["Employee approval window"]
    F --> G["Clean copy and residue check"]
    G --> H["AI chat"]
    H --> I["Restore panel"]
    E <--> V[("Encrypted vault")]
    V --> I
```

1. **Extract.** Text is read from the message or from a Word, PDF or Excel file, including white text, comments, hidden sheets and metadata.
2. **Detect.** Regular expressions with check digits, Hebrew and English rules, and an organization dictionary. A DictaBERT model can be added. Malicious instructions to the chat (prompt injection) hidden in a file are detected too.
3. **Plan.** The policy decides what happens to each type of data: pseudonym, range, redaction, removal or warning only.
4. **Approve.** The employee sees what was found and what will replace it, and can edit, approve or cancel. If nothing was found and the file was fully scanned, no window opens.
5. **Check for residue.** The clean copy is scanned again. If a removed value still appears in it, it is not released as clean.
6. **Restore.** The employee pastes the chat's answer into the restore panel, and the pseudonyms turn back into the original values.

## Principles

- **Nothing is released silently.** If a scan fails, nothing is sent without an explicit decision by the employee.
- **The vault is encrypted.** Values are encrypted with AES-256-GCM, and the key is protected by Windows DPAPI. A copy of the files will not open on another computer.
- **Pseudonyms are per conversation.** In a conversation with an id, the same person keeps the same pseudonym throughout, and a new conversation starts over. Mappings unused for 7 days are deleted.
- **Events carry no content.** The event log records the risk type, the app and the employee's response, never the content or the file name.

## Status

| Component | Folder | Owner | State |
|---|---|---|---|
| Word and PDF adapters | [`engine/adapters`](engine/adapters/doccommon/README.md) | Michal | In main |
| Encrypted vault and restore panel | [`engine/vault`](engine/adapters/doccommon/README.md) | Michal | In main |
| Detector | [`engine/detect`](engine/detect/README.md) | Agam | In main |
| Replacement planner | [`engine/plan`](engine/plan/README.md) | Agam | In main |
| Excel adapter | [`engine/adapters/xlsx`](engine/adapters/xlsx/README.md) | Agam | In main |
| Local agent, approval window, and capture in the Claude and ChatGPT Windows apps | `agent` | May | In main |
| Shared data contracts | [`contracts`](contracts/README.md) | Whole team | In main, version 1.2 |
| Browser extension for ChatGPT, Claude and Gemini | `extension` | Shay | In review, [PR 15](https://github.com/adamichal/agentguard/pull/15) |
| Event reporting to the server | `server/reporter` | Shay | In review, [PR 16](https://github.com/adamichal/agentguard/pull/16) |
| Server and management console | `server` | Shay | In review, [PR 17](https://github.com/adamichal/agentguard/pull/17) |

## Running it

Requires Python 3.11 or later. From the repository folder, in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e contracts
```

**The engine alone**, on a message and on a sample file. All data in the sample files is fake:

```powershell
python -m engine.plan.pseudonym_planner protect-text "Our client Mr. David Cohen, ID number 123456782, phone 050-1234567, email david@example.com, signed the contract."
python -m engine.plan.pseudonym_planner protect fixtures/customers.xlsx ../customers_clean.xlsx
```

**The full agent**, with the approval window, tray icon and desktop app capture (Windows only):

```powershell
python -m pip install -r agent/requirements.txt
python -m agent
```

**Tests** for the engine, the contracts and the integration:

```powershell
python -m pytest engine tests
```

The agent's tests run on Windows, after installing its requirements and `uiautomation`: `python -m pytest agent`.

## Detection results

| Configuration | Precision | Recall | F1 |
|---|---|---|---|
| Rules only (default) | 1.00 | 0.89 | 0.94 |
| Rules with DictaBERT | 0.94 | 0.99 | 0.97 |

Measured on 24 synthetic documents written alongside the rules, so the rules-only result is optimistic. See the [evaluation report](engine/detect/eval_report.md) for details.

## Known limits

- In the desktop apps, sending with Enter is protected. Sending with a mouse click and dragging files in are not held.
- Images and scanned pages are not read, because there is no OCR.
- The desktop apps give no conversation id, so a pseudonym can change between messages.
- DictaBERT is off by default, so rare names and companies without a suffix such as "Ltd" can be missed.

Full list of the agent's limits: [`agent/KNOWN_GAPS.md`](agent/KNOWN_GAPS.md).

## Team

Agam, Michal, Shay and May. Final project, December 2026.

The PDF adapter uses PyMuPDF, which is licensed under the AGPL.
