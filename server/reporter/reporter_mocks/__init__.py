"""Stand-ins for the two sides of the reporter: a local agent (mock_agent) and the server (mock_server).
Importing this package makes `agentguard_contracts` and `agentguard_reporter` importable from a plain checkout."""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent, _HERE.parents[2] / "contracts"):          # server/reporter, <repo>/contracts
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
