"""POST /api/v1/enroll: the agent installer trades an enrollment code for a device id and token (contract 8)."""
from fastapi import APIRouter, Depends, HTTPException
from agentguard_contracts.server_api import EnrollRequest, EnrollResponse

from .. import repo
from ..deps import get_engine

router = APIRouter()


@router.post("/api/v1/enroll", response_model=EnrollResponse)
def enroll(body: EnrollRequest, engine=Depends(get_engine)) -> EnrollResponse:
    # one answer for every reason (unknown, used, expired or revoked code; employee not on the list):
    # the agent shows "the enrollment code was not accepted" for 400/401/403/404
    result = repo.enroll(engine, body.enroll_code, body.employee_id.strip(), body.hostname)
    if result is None:
        raise HTTPException(403, "enrollment code not accepted")
    device_id, token = result
    return EnrollResponse(device_id=device_id, device_token=token)
