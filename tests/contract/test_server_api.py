"""Contract 8, POST /api/v1/events: the request and answer bodies (contracts/agentguard_contracts/server_api.py)."""
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentguard_contracts import MAX_EVENTS_PER_REQUEST, EventBatch, EventBatchResponse, MetadataEvent

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"


def _event() -> dict:
    return json.loads((EXAMPLES / "event_remediated.json").read_text(encoding="utf-8"))


def test_example_batch_and_response_are_valid():
    batch = EventBatch.model_validate_json((EXAMPLES / "event_batch.json").read_text(encoding="utf-8"))
    assert len(batch.root) == 1 and isinstance(batch.root[0], MetadataEvent)
    EventBatchResponse.model_validate_json((EXAMPLES / "event_batch_response.json").read_text(encoding="utf-8"))


def test_batch_is_a_plain_json_array():
    assert json.loads(EventBatch([MetadataEvent(**_event())]).model_dump_json())[0]["event_id"] == "e-1"


def test_batch_holds_at_most_100_events():
    EventBatch.model_validate([_event()] * MAX_EVENTS_PER_REQUEST)
    with pytest.raises(ValidationError):
        EventBatch.model_validate([_event()] * (MAX_EVENTS_PER_REQUEST + 1))


def test_an_event_with_a_field_outside_the_contract_is_refused():
    with pytest.raises(ValidationError):
        EventBatch.model_validate([_event() | {"message_text": "secret"}])


def test_response_is_two_counts():
    assert EventBatchResponse(accepted=3, duplicates=1).model_dump() == {"accepted": 3, "duplicates": 1}
    with pytest.raises(ValidationError):
        EventBatchResponse(accepted=-1, duplicates=0)
    with pytest.raises(ValidationError):
        EventBatchResponse(accepted=1, duplicates=0, note="x")


def test_enroll_and_policy_models_are_exported_with_schemas():
    import agentguard_contracts as c
    for name in ("EnrollRequest", "EnrollResponse", "PolicyResponse"):
        assert hasattr(c, name)
        assert (EXAMPLES.parent / "schemas" / f"{name}.json").is_file()
