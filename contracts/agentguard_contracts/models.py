"""AgentGuard shared contracts, version 1.0 (frozen 14.12.2026).

Every module imports its data types from here. A change after the freeze
needs the consumer's approval and a matching update to the mocks, in the same PR.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CONTRACT_VERSION = "1.1"


# ---------------------------------------------------------------- common
class Category(str, Enum):
    # structured data (regex + checksum)
    NATIONAL_ID = "NATIONAL_ID"
    CREDIT_CARD = "CREDIT_CARD"
    IBAN = "IBAN"
    BANK_ACCOUNT = "BANK_ACCOUNT"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    # entities (Hebrew + English)
    PERSON = "PERSON"
    ORG = "ORG"
    LOCATION = "LOCATION"
    PROJECT = "PROJECT"
    AMOUNT = "AMOUNT"
    DATE = "DATE"
    # organisational dictionary
    ORG_TERM = "ORG_TERM"
    # malicious instructions
    PROMPT_INJECTION = "PROMPT_INJECTION"
    HIDDEN_CONTENT = "HIDDEN_CONTENT"


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Action(str, Enum):
    PSEUDONYMIZE = "pseudonymize"  # consistent fake id, reversible
    GENERALIZE = "generalize"      # amount -> range, date -> month; not reversible
    REDACT = "redact"              # remove / black out; not reversible
    STRIP = "strip"                # delete hidden content entirely
    WARN = "warn"                  # show to the employee, change nothing
    IGNORE = "ignore"              # do not even report


class FileType(str, Enum):
    TEXT = "text"
    PDF = "pdf"
    DOCX = "docx"
    XLSX = "xlsx"


class ErrorInfo(BaseModel):
    code: Literal[
        "unsupported_type", "corrupt_file", "encrypted_file", "too_large",
        "timeout", "internal", "agent_unavailable", "bad_request",
    ]
    message: str
    retriable: bool = False


# ---------------------------------------------------------------- extraction (Michal: pdf/docx, Agam: xlsx)
class Location(BaseModel):
    file_type: FileType
    page: Optional[int] = None                 # pdf, 1-based
    bbox: Optional[tuple[float, float, float, float]] = None  # pdf points x0,y0,x1,y1
    paragraph: Optional[int] = None            # docx body paragraph index, 0-based
    table: Optional[tuple[int, int, int]] = None  # docx (table, row, col)
    part: Optional[Literal["body", "header", "footer", "comment", "footnote",
                           "textbox", "metadata", "sheet_name", "cell", "formula"]] = "body"
    sheet: Optional[str] = None                # xlsx
    cell: Optional[str] = None                 # xlsx "B7"


HiddenReason = Literal[
    "white_text", "tiny_font", "off_page", "vanish_property", "hidden_sheet",
    "hidden_row_col", "zero_opacity", "covered", "comment", "metadata",
]


class Segment(BaseModel):
    segment_id: str            # f"{file_id}:{n}", n = 0..; "text:0" for a typed message
    file_id: str
    text: str                  # offsets everywhere = Python str indices (code points)
    location: Location
    hidden: bool = False
    hidden_reason: Optional[HiddenReason] = None


class UncoveredPart(BaseModel):
    location: Location
    reason: Literal["image_no_ocr", "embedded_object", "encrypted", "unsupported_part", "parse_error"]


class Coverage(BaseModel):
    status: Literal["full", "partial", "none"]
    uncovered: list[UncoveredPart] = []


class ExtractResult(BaseModel):
    file_id: str
    file_type: FileType
    segments: list[Segment]
    coverage: Coverage
    error: Optional[ErrorInfo] = None


# ---------------------------------------------------------------- detection (Agam)
class Finding(BaseModel):
    finding_id: str            # unique within a job
    segment_id: str
    start: int                 # inclusive, code points
    end: int                   # exclusive
    text: str                  # == segment.text[start:end]; stays local, never sent to the server
    category: Category
    confidence: float = Field(ge=0, le=1)
    severity: Severity
    detector: Literal["regex", "checksum", "ner", "dictionary", "rules", "model", "hidden"]
    explanation_he: str        # one short line shown to the employee


# ---------------------------------------------------------------- edit plan (Agam) + vault (Michal)
class EditOp(BaseModel):
    op_id: str
    finding_ids: list[str]
    segment_id: str
    start: int
    end: int
    action: Action             # never WARN/IGNORE inside a plan
    replacement: str           # "" for strip; token for pseudonymize; range for generalize
    reversible: bool
    enabled: bool = True       # the employee may switch an op off


class EditPlan(BaseModel):
    file_id: str
    ops: list[EditOp]
    strip_hidden: bool = True  # remove every hidden segment from the clean copy


class RestoreResult(BaseModel):
    text: str
    replaced: int
    unknown_tokens: list[str] = []   # tokens that look like ours but are not in the vault


TOKEN_REGEX = r"(?:PERSON|ORG|LOC|PROJECT|ID|CARD|IBAN|ACCOUNT|PHONE|EMAIL|TERM)_[0-9]{3,}"


# ---------------------------------------------------------------- apply (format owner)
class Residue(BaseModel):
    op_id: str
    found_in: Location


class ApplyResult(BaseModel):
    file_id: str
    output_path: Optional[str] = None
    output_text: Optional[str] = None   # for FileType.TEXT
    applied_op_ids: list[str]
    failed_op_ids: list[str] = []
    hidden_removed: int = 0
    residue_check_passed: bool
    residues: list[Residue] = []        # original values still present after apply
    error: Optional[ErrorInfo] = None


# ---------------------------------------------------------------- job (May)
Channel = Literal["web", "desktop"]
App = Literal["chatgpt", "claude", "gemini", "chatgpt_desktop", "claude_desktop"]


class JobFile(BaseModel):
    file_id: str
    name: str                  # local only, never sent to the server
    file_type: FileType
    size: int
    path: str                  # agent temp folder, deleted after the job


class Job(BaseModel):
    contract_version: str = CONTRACT_VERSION
    job_id: str
    channel: Channel
    app: App
    text: Optional[str] = None
    files: list[JobFile] = []
    scope_id: str = "default"  # pseudonym scope; set by the agent from policy
    conversation_id: Optional[str] = None  # from the site's URL; "new:<uuid>" before the site assigns one
    created_at: datetime


class ItemReview(BaseModel):
    item_id: str               # file_id, or "text"
    display_name: str
    file_type: FileType
    coverage: Coverage
    findings: list[Finding]
    plan: EditPlan
    severity: Optional[Severity] = None    # max over findings; None = clean
    injection_detected: bool = False
    error: Optional[ErrorInfo] = None


class ScanResult(BaseModel):
    job_id: str
    items: list[ItemReview]
    needs_review: bool         # False -> release automatically, no window


class OpOverride(BaseModel):
    op_id: str
    enabled: bool
    replacement: Optional[str] = None


class ItemDecision(BaseModel):
    item_id: str
    action: Literal["clean", "original", "drop"]
    overrides: list[OpOverride] = []


class WorkerDecision(BaseModel):
    job_id: str
    action: Literal["approve", "cancel"]   # cancel = nothing is sent
    items: list[ItemDecision] = []         # empty + approve = approve all clean (batch)
    decided_at: datetime


class OutputFile(BaseModel):
    file_id: str
    name: str
    path: str


class JobResult(BaseModel):
    job_id: str
    status: Literal["released_clean", "released_original", "released_mixed",
                    "cancelled", "error"]
    text: Optional[str] = None
    files: list[OutputFile] = []
    event_ids: list[str] = []
    error: Optional[ErrorInfo] = None


# ---------------------------------------------------------------- policy (Shai serves, everyone reads)
class CategoryRule(BaseModel):
    enabled: bool = True
    action: Action
    min_confidence: float = 0.6


class DictionaryTerm(BaseModel):
    term: str
    category: Category = Category.ORG_TERM
    action: Action = Action.PSEUDONYMIZE


class AmountBucket(BaseModel):
    up_to: Optional[float]     # None = open-ended
    label_he: str              # e.g. "עד 100 אלף ₪"


class SiteRule(BaseModel):
    app: App
    host_patterns: list[str]   # e.g. ["chatgpt.com", "chat.openai.com"]


class Policy(BaseModel):
    policy_version: int
    org_name: str
    enforcement: Literal["warn", "block"] = "warn"
    block_categories: list[Category] = []
    categories: dict[Category, CategoryRule]
    dictionary: list[DictionaryTerm] = []
    amount_buckets: list[AmountBucket] = []
    injection_min_confidence: float = 0.7
    strip_hidden_content: bool = True
    # conversation: same value -> same token within one AI chat, a new chat starts over
    pseudonym_scope: Literal["device", "conversation", "job"] = "conversation"
    mapping_retention_days: int = Field(default=7, ge=1)   # conversation/job mappings unused this long are deleted
    sites: list[SiteRule]
    scan_timeout_seconds: int = 90
    max_file_mb: int = 25
    updated_at: datetime


# ---------------------------------------------------------------- metadata events (agent -> server)
class MetadataEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")  # the server rejects unknown fields

    event_id: str
    event_type: Literal["risk_remediated", "warning_ignored", "risk_sent", "unresolved"]
    device_id: str
    employee_id: str
    app: App
    channel: Channel
    event_time: datetime
    item_kind: Literal["text", "file"]
    file_type: Optional[FileType] = None
    risk_categories: list[Category]
    risk_level: Optional[Severity]
    warning_displayed: bool
    employee_response: Literal["approved", "edited", "sent_original", "cancelled", "none", "timeout"]
    message_sent: bool
    risk_still_present: bool
    coverage_status: Literal["full", "partial", "none"]
    agent_version: str
    policy_version: int
    # NEVER: content, finding text, file name, hashes of values
