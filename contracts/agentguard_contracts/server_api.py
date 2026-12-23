"""Server API bodies, contract 8: what travels over HTTPS between the agent's EventReporter and the server.

    POST /api/v1/events          Authorization: Bearer <device_token>   (the token from POST /api/v1/enroll)
      request    EventBatch          a JSON array of MetadataEvent, at most 100 per request
      response   EventBatchResponse  200 {"accepted": n, "duplicates": m}
      errors     401/403 token not valid; 413 more than 100 events; 422 an event has a field outside MetadataEvent
                 (MetadataEvent forbids extras, so content can never slip in by mistake)

Rules:
- Any 2xx means the server took the whole batch. The client may send the same events again at any time:
  the server ignores an event_id it already has and counts it in `duplicates`.
- accepted + duplicates == the number of events in the request.
- Never in a batch: content, finding text, file names, hashes of values (see MetadataEvent).

Who an event belongs to:
- `employee_id` is typed by whoever installs the agent (a field in the installer). It is NOT authenticated. At enrollment
  the server checks only that it exists in the organization's employee list; it does not check that the person typing it
  is that employee. This is deliberate: AgentGuard assumes innocent use (it protects against accidental leaks and prompt
  injection, not against a malicious employee), so an event filed under a colleague's id is an accepted case, and the
  record simply belongs to that colleague.
- `device_id` is assigned by the server at enrollment and changes if the agent enrolls again. Events that were queued
  before the change still carry the old one. The server accepts them (what is checked is the token and the organization,
  not that the event's device_id equals the token's device) and keeps the event's own device_id, which is what was true
  when it was created.
- Console and reports must not present `employee_id` or `device_id` as proof of identity.

Enrollment (POST /api/v1/enroll) and the policy (GET /api/v1/policy) are described in the section at the end of this file.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, RootModel

from .models import MetadataEvent
from .models import Policy

MAX_EVENTS_PER_REQUEST = 100


class EventBatch(RootModel[list[MetadataEvent]]):
    """The request body of POST /api/v1/events: the JSON array itself, with no wrapper object."""
    root: list[MetadataEvent] = Field(max_length=MAX_EVENTS_PER_REQUEST)


class EventBatchResponse(BaseModel):
    """The 200 answer of POST /api/v1/events. Counts, not lists of ids."""
    model_config = ConfigDict(extra="forbid")

    accepted: int = Field(ge=0)      # events stored now
    duplicates: int = Field(ge=0)    # events whose event_id the server already had; ignored


# ---------------------------------------------------------------- enrollment and policy (as the agent calls them)
# What the agent does today (agent/pipeline/enroll.py, agent/pipeline/policy.py); the server must answer exactly so.
#
#   POST /api/v1/enroll          no Authorization header; the enrollment code is the credential
#     request    EnrollRequest       the code comes from the console; the agent strips surrounding spaces
#     response   EnrollResponse      200 {"device_id": ..., "device_token": ...}
#     errors     400/401/403/404     the agent shows "the enrollment code was not accepted" (bad code, used, expired,
#                                    or employee_id not in the organization's employee list)
#                any other non-200 status, or a 200 without both fields, is shown as "unexpected answer"
#     The device_id returned replaces the agent's local one. Enrolling again gives a new device_id and a new token.
#     The token is shown once; the server keeps only a hash of it.
#
#   GET /api/v1/policy           Authorization: Bearer <device_token>
#     request    optional header If-None-Match: <the ETag the agent got last time>
#     response   200 body = Policy, with an ETag header; or 304 with no body when the agent's ETag is current
#     ETag       whatever the server sends is stored and echoed back unchanged by the agent. It must change exactly
#                when Policy.policy_version changes (use the version number itself).
#     errors     401/403 token not valid. The agent keeps the policy it has on any failure.
#     No new body model: the 200 body is `Policy` (models.py), named PolicyResponse below.

PolicyResponse = Policy
"""The 200 body of GET /api/v1/policy: the Policy itself, with no wrapper object. (304 has no body.)"""


class EnrollRequest(BaseModel):
    """The request body of POST /api/v1/enroll."""
    model_config = ConfigDict(extra="forbid")

    enroll_code: str = Field(min_length=1)    # created in the console
    employee_id: str = Field(min_length=1)    # typed in the installer; must exist in the organization's employee list
    hostname: str                             # the computer's name, for the console's device list


class EnrollResponse(BaseModel):
    """The 200 answer of POST /api/v1/enroll."""
    model_config = ConfigDict(extra="forbid")

    device_id: str = Field(min_length=1)      # assigned by the server; goes into every MetadataEvent from this device
    device_token: str = Field(min_length=1)   # the Bearer token for /events and /policy
