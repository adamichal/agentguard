"""GET /api/v1/policy: the organization's active policy; 304 when the agent already has this version (contract 8)."""
from fastapi import APIRouter, Depends, Header, Response
from agentguard_contracts.server_api import PolicyResponse

from .. import repo
from ..deps import Device, current_device, get_engine

router = APIRouter()


def _same(if_none_match: str | None, etag: str) -> bool:
    """The agent echoes our ETag back. Accept it quoted, unquoted or weak, and a list of them."""
    if not if_none_match:
        return False
    return any(part.strip().removeprefix("W/").strip('"') == etag for part in if_none_match.split(","))


@router.get("/api/v1/policy", response_model=PolicyResponse)
def get_policy(response: Response, if_none_match: str | None = Header(default=None),
               device: Device = Depends(current_device), engine=Depends(get_engine)):
    version = str(repo.get_policy_version(engine, device.org_id))     # the ETag is the policy_version itself
    headers = {"ETag": f'"{version}"', "Cache-Control": "private, no-cache"}
    if _same(if_none_match, version):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return repo.get_policy(engine, device.org_id)
