# agentguard_contracts — v1.2 (frozen 14.12.2026; all later changes are optional fields)

- 1.1 (17.12): per-conversation mapping (`pseudonym_scope="conversation"`, `mapping_retention_days`, `conversation_id` in Job and NM)
- 1.2 (20.12): `previous_conversation_id` in nm `ScanText` / `ScanFilesBegin`: a new chat that just got its real id
  tells the agent which temporary `new:<uuid>` it used, so its tokens carry on

Shared data contracts for AgentGuard. The design doc "AgentGuard – חוזי ממשק ומדריך חיבור" explains every rule.

- `agentguard_contracts/models.py` — Pydantic models (single source of truth)
- `agentguard_contracts/interfaces.py` — Python Protocols: FileAdapter, Detector, Planner, Vault, Engine, EventReporter
- `agentguard_contracts/nm.py` — extension <-> agent Native Messaging messages (512 KB chunks)
- `schemas/*.json` — JSON Schema for the extension / server / console (`python export_schemas.py`)
- `examples/*.json` — valid examples, incl. `policy_default.json` (`python make_examples.py`)

Install for development: `pip install -e contracts` (needs pydantic>=2).
Changing anything here after the freeze: PR approved by every consumer of the changed contract, with mocks and examples updated in the same PR.
