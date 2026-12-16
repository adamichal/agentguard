"""Interim EventReporter until Shai's library lands: appends metadata-only events to a local JSONL.
MetadataEvent has extra="forbid" and holds no content, so this file is safe to inspect in the demo."""
from __future__ import annotations

import threading
from pathlib import Path

from agentguard_contracts import MetadataEvent


class JsonlReporter:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def report(self, event: MetadataEvent) -> None:
        line = MetadataEvent.model_validate(event).model_dump_json()      # validate on the way out
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def flush(self) -> int:
        return 0
