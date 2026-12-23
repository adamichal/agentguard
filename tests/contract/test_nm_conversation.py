"""nm.py conversation fields (contracts 1.1 / 1.2): every addition is optional, so older messages stay valid."""
import json
from pathlib import Path

from pydantic import TypeAdapter
from typing import Annotated
from pydantic import Field

from agentguard_contracts import CONTRACT_VERSION
from agentguard_contracts.nm import ScanFilesBegin, ScanText, ToAgent

INCOMING = TypeAdapter(Annotated[ToAgent, Field(discriminator="type")])
SCHEMAS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"
FILE = {"file_id": "a", "name": "x.docx", "mime": "m", "file_type": "docx", "size": 3, "chunks": 1}


def test_version():
    assert CONTRACT_VERSION == "1.2"


def test_1_0_messages_still_valid():
    m = INCOMING.validate_python({"v": 1, "type": "scan_text", "req_id": "r", "app": "claude", "text": "hi"})
    assert isinstance(m, ScanText) and m.conversation_id is None and m.previous_conversation_id is None
    f = INCOMING.validate_python({"v": 1, "type": "scan_files_begin", "req_id": "r", "app": "chatgpt",
                                  "files": [FILE]})
    assert isinstance(f, ScanFilesBegin) and f.previous_conversation_id is None


def test_new_chat_then_real_id():
    first = INCOMING.validate_python({"v": 1, "type": "scan_text", "req_id": "r1", "app": "claude", "text": "a",
                                      "conversation_id": "new:5f0c"})
    second = INCOMING.validate_python({"v": 1, "type": "scan_files_begin", "req_id": "r2", "app": "claude",
                                       "files": [FILE], "conversation_id": "c-123",
                                       "previous_conversation_id": "new:5f0c"})
    assert first.conversation_id == "new:5f0c" and first.previous_conversation_id is None
    assert second.conversation_id == "c-123" and second.previous_conversation_id == "new:5f0c"


def test_schemas_are_exported_and_optional():
    for name in ("nm_ScanText.json", "nm_ScanFilesBegin.json"):
        schema = json.loads((SCHEMAS / name).read_text(encoding="utf-8"))
        assert "previous_conversation_id" in schema["properties"]
        assert "previous_conversation_id" not in schema.get("required", [])
