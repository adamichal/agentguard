"""POST /api/v1/events: a batch of MetadataEvent from one agent (contract 8)."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from agentguard_contracts.server_api import MAX_EVENTS_PER_REQUEST, EventBatch, EventBatchResponse

from .. import repo
from ..deps import Device, current_device, get_engine

router = APIRouter()


@router.post("/api/v1/events", response_model=EventBatchResponse)
async def post_events(request: Request, device: Device = Depends(current_device), engine=Depends(get_engine)):
    # The body is read by hand, not declared as `body: EventBatch`: FastAPI would answer 422 for a list over the limit,
    # and the contract says 413. Order: shape (422), then size (413), then every event's fields (422).
    try:
        raw = json.loads(await request.body())
    except ValueError:
        raise HTTPException(422, "body is not valid JSON") from None
    if not isinstance(raw, list):
        raise HTTPException(422, "body must be a JSON array of events")
    if len(raw) > MAX_EVENTS_PER_REQUEST:
        raise HTTPException(413, f"at most {MAX_EVENTS_PER_REQUEST} events per request")
    try:
        batch = EventBatch.model_validate(raw)
    except ValidationError as e:
        # never echo the input back: a rejected event is exactly the one that might hold content
        raise HTTPException(422, e.errors(include_input=False, include_url=False, include_context=False)) from None
    accepted, duplicates = await run_in_threadpool(repo.insert_events, engine, device.org_id, batch.root)
    return EventBatchResponse(accepted=accepted, duplicates=duplicates)
