"""AgentGuard Detector (Author: Agam Cohen).

Implements agentguard_contracts.interfaces.Detector:

    HybridDetector().detect(segments, policy) -> list[Finding]

plus two convenience entry points for text and files:

    detect_text("הסכם בין ישראל ישראלי, ת\"ז 123456782 ...")      -> list[Finding]
    detect_file("fixtures/lease_agreement.docx")                  -> list[Finding]

Layers (each one can be switched off for evaluation, see HybridDetector.__init__):
  1. structured  regex + checksum   NATIONAL_ID, CREDIT_CARD, IBAN, BANK_ACCOUNT, PHONE, EMAIL
  2. dictionary  policy.dictionary  ORG_TERM (or the category set on the term)
  3. entities    Hebrew/English rules  PERSON, ORG, LOCATION, PROJECT, AMOUNT, DATE
  4. ner         DictaBERT (optional, dicta_ner)  PERSON, ORG, LOCATION
  5. injection   rules (+ boost for hidden text)  PROMPT_INJECTION
  6. hidden      every hidden segment  HIDDEN_CONTENT

Then: overlap resolution, propagation of names found once to every other occurrence in the item,
and the policy filter (category enabled, action != ignore, confidence >= min_confidence).

Overlap rules (CONTRACT: findings may overlap; the planner picks the ops):
  * PROMPT_INJECTION / HIDDEN_CONTENT overlap anything (the same hidden sentence is both).
  * same category, overlapping            -> one finding over the union of the two spans.
  * inside a structured value (email...)  -> the inner entity is dropped.
  * different categories, nested or partially overlapping -> both kept (e.g. PROJECT "מגדלי הים"
    inside ORG_TERM "פרויקט מגדלי הים"); the planner covers their union with one op, so no
    part of either finding is left in the text.

Command line (from the repo root):
    python -m engine.detect.hybrid_detector fixtures/lease_agreement.docx
    python -m engine.detect.hybrid_detector --text "שלום, אני דנה לוי, טלפון 050-1234567"
    python -m engine.detect.hybrid_detector FILE --policy my_policy.json --table
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from agentguard_contracts import (Action, Category, CategoryRule, FileType, Finding, Location, Policy,
                                  Segment, Severity)

from engine.detect import dicta_ner, entities, injection, patterns
from engine.detect.patterns import RawHit

log = logging.getLogger(__name__)
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY_PATH = REPO_ROOT / "contracts" / "examples" / "policy_default.json"

STRUCTURED = {Category.NATIONAL_ID, Category.CREDIT_CARD, Category.IBAN, Category.BANK_ACCOUNT,
              Category.PHONE, Category.EMAIL}
OVERLAY = {Category.PROMPT_INJECTION, Category.HIDDEN_CONTENT}
PROPAGATE = {Category.PERSON, Category.ORG, Category.PROJECT, Category.LOCATION, Category.NATIONAL_ID,
             Category.CREDIT_CARD, Category.IBAN, Category.BANK_ACCOUNT, Category.PHONE, Category.EMAIL}

# higher wins in a partial overlap
PRIORITY = {
    Category.EMAIL: 100, Category.IBAN: 95, Category.CREDIT_CARD: 95, Category.NATIONAL_ID: 90,
    Category.BANK_ACCOUNT: 85, Category.PHONE: 85, Category.ORG_TERM: 80, Category.AMOUNT: 70,
    Category.DATE: 65, Category.ORG: 60, Category.PERSON: 58, Category.LOCATION: 55, Category.PROJECT: 50,
}
DETECTOR_BONUS = {"checksum": 3, "dictionary": 3, "regex": 2, "ner": 1, "rules": 0, "model": 1, "hidden": 0}

SEVERITY = {
    Category.NATIONAL_ID: Severity.HIGH, Category.CREDIT_CARD: Severity.HIGH, Category.IBAN: Severity.HIGH,
    Category.BANK_ACCOUNT: Severity.HIGH, Category.PROMPT_INJECTION: Severity.HIGH,
    Category.PERSON: Severity.HIGH, Category.PHONE: Severity.MEDIUM, Category.EMAIL: Severity.MEDIUM,
    Category.ORG: Severity.MEDIUM, Category.LOCATION: Severity.MEDIUM, Category.PROJECT: Severity.MEDIUM,
    Category.ORG_TERM: Severity.MEDIUM, Category.AMOUNT: Severity.MEDIUM, Category.DATE: Severity.LOW,
    Category.HIDDEN_CONTENT: Severity.MEDIUM,
}

EXPLANATION_HE = {
    Category.NATIONAL_ID: "מספר תעודת זהות",
    Category.CREDIT_CARD: "מספר כרטיס אשראי",
    Category.IBAN: "מספר חשבון בנק בינלאומי (IBAN)",
    Category.BANK_ACCOUNT: "מספר חשבון בנק",
    Category.PHONE: "מספר טלפון",
    Category.EMAIL: "כתובת דוא\"ל",
    Category.PERSON: "שם של אדם",
    Category.ORG: "שם של חברה או ארגון",
    Category.LOCATION: "כתובת או מקום",
    Category.PROJECT: "שם של פרויקט",
    Category.AMOUNT: "סכום כסף",
    Category.DATE: "תאריך",
    Category.ORG_TERM: "מונח מהמילון הארגוני",
    Category.PROMPT_INJECTION: "הוראה חשודה שמנסה לשנות את התנהגות ה-AI",
    Category.HIDDEN_CONTENT: "תוכן מוסתר שלא נראה בקריאה רגילה",
}
HIDDEN_EXPLANATION_HE = {
    "white_text": "טקסט לבן שלא נראה בקריאה רגילה",
    "tiny_font": "טקסט בגופן זעיר שלא נראה בקריאה רגילה",
    "off_page": "טקסט מחוץ לגבולות העמוד",
    "vanish_property": "טקסט מוסתר במסמך",
    "hidden_sheet": "גיליון מוסתר",
    "hidden_row_col": "שורה או עמודה מוסתרת",
    "zero_opacity": "טקסט שקוף",
    "covered": "טקסט מוסתר מתחת לאובייקט",
    "comment": "הערה במסמך",
    "metadata": "מאפייני קובץ (מטא-דאטה)",
}


# ====================================================================== policy
def default_policy() -> Policy:
    """contracts/examples/policy_default.json, or a built-in copy of it if that file is missing."""
    if DEFAULT_POLICY_PATH.is_file():
        try:
            return Policy.model_validate_json(DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    actions = {
        Category.CREDIT_CARD: Action.REDACT, Category.AMOUNT: Action.GENERALIZE, Category.DATE: Action.WARN,
        Category.PROMPT_INJECTION: Action.STRIP, Category.HIDDEN_CONTENT: Action.STRIP,
    }
    mins = {Category.NATIONAL_ID: 0.9, Category.CREDIT_CARD: 0.9, Category.PROMPT_INJECTION: 0.7,
            Category.HIDDEN_CONTENT: 0.0}
    return Policy(
        policy_version=1, org_name="default", sites=[], updated_at=datetime.now(timezone.utc),
        categories={c: CategoryRule(action=actions.get(c, Action.PSEUDONYMIZE), min_confidence=mins.get(c, 0.6))
                    for c in Category},
    )


# ====================================================================== detector
@dataclass
class DetectResult:
    """detect_with_info() result. ner_skipped=True means a model is configured but this item was
    longer than ner_max_chars, so names / companies outside the rules' lists may be missed:
    the agent should tell the user (e.g. "quick scan: rules only")."""
    findings: list[Finding]
    ner_used: bool
    ner_skipped: bool
    characters: int
    ner_max_chars: int


class HybridDetector:
    """Detector protocol: detect(segments, policy) -> list[Finding]."""

    def __init__(self, *, use_structured: bool = True, use_dictionary: bool = True,
                 use_entities: bool = True, use_ner: bool | None = None,
                 use_injection: bool = True, use_hidden: bool = True, propagate: bool = True,
                 ner_layer: "dicta_ner.DictaNer | None" = None, ner_max_chars: int | None = None):
        self.use_structured = use_structured
        self.use_dictionary = use_dictionary
        self.use_entities = use_entities
        self.use_injection = use_injection
        self.use_hidden = use_hidden
        self.propagate = propagate
        # None = use DictaBERT if it is enabled and installed (see dicta_ner)
        # NER on CPU costs ~1.2 s per 1,000 characters (measured: 20-page Word file = 66 s), so
        # it runs only on items up to ner_max_chars (default 8,000 ~ 10 s); longer items: rules only.
        self.ner_max_chars = ner_max_chars if ner_max_chars is not None else \
            int(os.environ.get("AGENTGUARD_NER_MAX_CHARS", "8000"))
        # ner_layer: an explicit DictaNer instance (evaluation compares several models)
        if ner_layer is not None:
            self.ner = ner_layer if ner_layer.available else None
        else:
            self.ner = dicta_ner.get_ner() if use_ner is None or use_ner else None

    # ------------------------------------------------------------------ main entry
    def detect(self, segments: list[Segment], policy: Policy) -> list[Finding]:
        """The contract entry point: findings only. Use detect_with_info() to also learn whether
        the NER layer ran (the result object is per call, so parallel scans don't mix it up)."""
        return self.detect_with_info(segments, policy).findings

    def detect_with_info(self, segments: list[Segment], policy: Policy) -> "DetectResult":
        per_seg: dict[str, list[RawHit]] = {}
        headers = _column_headers(segments)
        total = sum(len(s.text) for s in segments)
        use_ner = self.ner is not None and (self.ner_max_chars <= 0 or total <= self.ner_max_chars)
        ner_skipped = self.ner is not None and not use_ner
        if ner_skipped:
            log.warning("NER skipped: item has %d characters (limit %d); rules only", total, self.ner_max_chars)
        ner_hits = self.ner.find_many([s.text for s in segments]) if use_ner else None
        for i, seg in enumerate(segments):
            per_seg[seg.segment_id] = self._raw_hits(seg, policy, headers.get(seg.segment_id, ""))
            if ner_hits is not None:
                per_seg[seg.segment_id] += [h for h in ner_hits[i] if 0 <= h.start < h.end <= len(seg.text)]

        if self.propagate:
            self._propagate(segments, per_seg)

        findings: list[Finding] = []
        ignored_terms = [t for t in policy.dictionary if t.action == Action.IGNORE]
        for seg in segments:
            hits = _resolve(per_seg[seg.segment_id])
            # a dictionary term set to "ignore" is allowed text: no name, org or project inside it is marked
            keep_out = [(h.start, h.end) for h in entities.dictionary_hits(seg.text, ignored_terms, ignored=True)]
            own = _own_output_spans(seg.text, policy)
            for h in sorted(hits, key=lambda h: (h.start, -h.end, h.category.value)):
                if not _allowed(h, policy):
                    continue
                if h.category not in (Category.HIDDEN_CONTENT, Category.PROMPT_INJECTION) and any(
                        s <= h.start and h.end <= e for s, e in own):
                    continue                  # our own token or amount label from an earlier cleaning
                if h.category in IGNORABLE and any(s <= h.start and h.end <= e for s, e in keep_out):
                    continue
                findings.append(_to_finding(seg, h, len(findings)))
        return DetectResult(findings=findings, ner_used=use_ner, ner_skipped=ner_skipped,
                            characters=total, ner_max_chars=self.ner_max_chars)

    # ------------------------------------------------------------------ layers
    def _raw_hits(self, seg: Segment, policy: Policy, header: str = "") -> list[RawHit]:
        text = seg.text
        hits: list[RawHit] = []
        if not text.strip():
            return hits
        if seg.segment_id.endswith(":name"):
            # FILE NAMES. Convention of May's engine (agent/pipeline), not of the contract: the agent
            # sends the attachment's file name as an extra segment with segment_id "<file_id>:name".
            # file names: "claim_ID_001.docx", "ישראל_ישראלי_חוזה.pdf" -> separators read as spaces
            # (same length, so offsets stay valid)
            text = re.sub(r"[_\-.]", " ", text)
        # spreadsheet cell: the column header ("ת\"ז", "טלפון", "שם העובד") is context for the cell
        prefix = f"{header}: " if header else ""
        ctx = prefix + text
        shift = len(prefix)

        def local(found: list[RawHit]) -> list[RawHit]:
            out = []
            for h in found:
                if h.start >= shift:
                    h.start -= shift
                    h.end -= shift
                    out.append(h)
            return out
        if self.use_structured:
            hits += local(patterns.find_structured(ctx))
        if self.use_dictionary and policy.dictionary:
            hits += entities.dictionary_hits(text, policy.dictionary)
        if self.use_entities:
            hits += local(entities.find_entities(ctx))
        if self.use_injection:
            hits += injection.find_injections(seg)
        if self.use_hidden:
            hits += injection.find_hidden(seg)
        return [h for h in hits if 0 <= h.start < h.end <= len(text)]

    def _propagate(self, segments: list[Segment], per_seg: dict[str, list[RawHit]]) -> None:
        """A name found once is marked everywhere it appears in the same item (table cells,
        metadata, headers), with slightly lower confidence."""
        known: dict[tuple[str, Category], RawHit] = {}
        for seg in segments:
            for h in per_seg[seg.segment_id]:
                if h.category in PROPAGATE and h.end - h.start >= 4:
                    key = (seg.text[h.start:h.end], h.category)
                    if key not in known or known[key].confidence < h.confidence:
                        known[key] = h
        if not known:
            return
        for seg in segments:
            existing = {(h.start, h.end, h.category): h for h in per_seg[seg.segment_id]}
            for (value, cat), src in known.items():
                i = seg.text.find(value)
                while i >= 0:
                    j = i + len(value)
                    before = seg.text[i - 1] if i else " "
                    after = seg.text[j] if j < len(seg.text) else " "
                    word_ok = (not after.isalnum()) and (not before.isalnum() or
                                                         (before in "ובכלמשה" and not value[0].isdigit()))
                    conf = max(0.6, src.confidence - 0.05)
                    if word_ok and (i, j, cat) in existing:
                        # e.g. a bare ID in a table cell: seen with "ת\"ז" elsewhere in the same file
                        h = existing[(i, j, cat)]
                        h.confidence = max(h.confidence, conf)
                    elif word_ok:
                        h = RawHit(i, j, cat, conf, src.detector, "propagated")
                        per_seg[seg.segment_id].append(h)
                        existing[(i, j, cat)] = h
                    i = seg.text.find(value, j)


def _column_headers(segments: list[Segment]) -> dict[str, str]:
    """segment_id -> header text of its column, for table cells below the header row:
    spreadsheet cells (sheet + column letter) and Word table cells (table + column)."""
    def key_row(seg: Segment):
        loc = seg.location
        if loc.part == "cell" and loc.sheet and loc.cell:
            m = re.match(r"([A-Z]+)(\d+)$", loc.cell)
            if m:
                return ("x", loc.sheet, m.group(1)), int(m.group(2))
        if loc.table is not None:
            t, row, col = loc.table
            return ("t", t, col), row
        return None
    first: dict[tuple, tuple[int, str]] = {}
    keyed = []
    for seg in segments:
        kr = key_row(seg)
        if kr is None:
            continue
        keyed.append((seg, *kr))
        key, row = kr
        if key not in first or row < first[key][0]:
            first[key] = (row, seg.text)
    out = {}
    for seg, key, row in keyed:
        head_row, head = first[key]
        if row > head_row and len(head) <= 40:
            out[seg.segment_id] = head
    return out


# ====================================================================== merging
def _rank(h: RawHit) -> tuple:
    return (PRIORITY.get(h.category, 0) + DETECTOR_BONUS.get(h.detector, 0), h.confidence, h.end - h.start)


def _resolve(hits: list[RawHit]) -> list[RawHit]:
    overlay = _dedupe([h for h in hits if h.category in OVERLAY])
    data = sorted((h for h in hits if h.category not in OVERLAY), key=_rank, reverse=True)
    kept: list[RawHit] = []
    for h in data:
        drop = False
        for k in list(kept):
            if h.end <= k.start or h.start >= k.end:
                continue                                         # no overlap
            if h.category == k.category:
                # same category: one finding over the union (a partial overlap must not leave a tail)
                k.start, k.end = min(k.start, h.start), max(k.end, h.end)
                k.confidence = max(h.confidence, k.confidence)
                drop = True
                break
            inner_h = k.start <= h.start and h.end <= k.end
            inner_k = h.start <= k.start and k.end <= h.end
            if inner_h and k.category == Category.ORG and h.category == Category.LOCATION:
                drop = True                                      # "ירושלים" inside "עיריית ירושלים"
                break
            if inner_h and k.category in STRUCTURED:
                drop = True                                      # a name inside an email address
                break
            # nested or partial overlap of different categories: keep both, the planner
            # turns overlapping findings into one op over their union (nothing left uncovered)
            continue
        if not drop:
            kept.append(h)
    return kept + overlay


def _dedupe(hits: list[RawHit]) -> list[RawHit]:
    best: dict[tuple, RawHit] = {}
    for h in hits:
        key = (h.start, h.end, h.category)
        if key not in best or best[key].confidence < h.confidence:
            best[key] = h
    return list(best.values())


# what a dictionary term set to "ignore" can hide; numbers with a checksum, injections and hidden text stay
IGNORABLE = {Category.PERSON, Category.ORG, Category.LOCATION, Category.PROJECT, Category.ORG_TERM}

# Our own output, met again when a clean copy is scanned a second time: a token (ORG_001, also PERSON 001 / person-001 /
# ORG\_001), or its prefix left on its own ("ORG" before "_001" in the next run of text), is never a finding.
_TOKEN_PREFIXES = "PERSON|ORG|LOC|PROJECT|ID|CARD|IBAN|ACCOUNT|PHONE|EMAIL|TERM"
_OWN_TOKEN = re.compile(rf"(?<![A-Za-z0-9])(?:{_TOKEN_PREFIXES})(?:\\?_|[ \u00a0-])?\d{{3,}}(?![0-9])"
                        rf"|(?<![A-Za-z0-9])(?:{_TOKEN_PREFIXES})(?![A-Za-z0-9])")


def _own_output_spans(text: str, policy: Policy) -> list[tuple[int, int]]:
    """Spans the planner itself writes: tokens, and the amount labels of the policy ("עד 100 אלף ₪"). A value that is
    already generalized must not be generalized again ("עד עד 100 אלף ₪")."""
    spans = [(m.start(), m.end()) for m in _OWN_TOKEN.finditer(text)]
    for bucket in policy.amount_buckets:
        label = (bucket.label_he or "").strip()
        if not label:
            continue
        variants = {label} | {label.replace("₪", cur) for cur in ("$", "€", "£", "ש\"ח", "ש״ח", "שקל", "שקלים")}
        for v in variants:
            start = text.find(v)
            while start != -1:
                spans.append((start, start + len(v)))
                start = text.find(v, start + 1)
    return spans


def _allowed(h: RawHit, policy: Policy) -> bool:
    if h.detector == "dictionary":
        return True        # the term's own action decides (DictionaryTerm.action), not its category's
    rule = policy.categories.get(h.category)
    if rule is not None and (not rule.enabled or rule.action == Action.IGNORE):
        return False
    if h.category == Category.PROMPT_INJECTION:
        return h.confidence >= policy.injection_min_confidence
    min_conf = rule.min_confidence if rule is not None else 0.6
    return h.confidence >= min_conf


def _to_finding(seg: Segment, h: RawHit, n: int) -> Finding:
    expl = EXPLANATION_HE[h.category]
    if h.category == Category.HIDDEN_CONTENT and seg.hidden_reason in HIDDEN_EXPLANATION_HE:
        expl = HIDDEN_EXPLANATION_HE[seg.hidden_reason]
    severity = SEVERITY.get(h.category, Severity.MEDIUM)
    if h.category == Category.HIDDEN_CONTENT and seg.hidden_reason in ("comment", "metadata"):
        severity = Severity.LOW
    return Finding(
        finding_id=f"{seg.segment_id}:f{n}", segment_id=seg.segment_id, start=h.start, end=h.end,
        text=seg.text[h.start:h.end], category=h.category, confidence=round(min(1.0, h.confidence), 3),
        severity=severity, detector=h.detector, explanation_he=expl,
    )


# ====================================================================== convenience API
_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".log", ".eml", ".html", ".htm", ".xml"}


def text_segments(text: str, file_id: str = "text") -> list[Segment]:
    """A typed message is one segment, id "text:0" (contract)."""
    return [Segment(segment_id=f"{file_id}:0", file_id=file_id, text=text,
                    location=Location(file_type=FileType.TEXT))]


def detect_text(text: str, policy: Policy | None = None, detector: HybridDetector | None = None) -> list[Finding]:
    """Detect entities, sensitive data and suspicious instructions in a plain string."""
    return (detector or HybridDetector()).detect(text_segments(text), policy or default_policy())


def extract_file(path: str | Path, file_id: str = "f1"):
    """ExtractResult for a file, through the format owner's adapter (Michal: pdf/docx)."""
    from agentguard_contracts import Coverage, ExtractResult  # noqa: PLC0415
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".docx":
        from engine.adapters.docx import DocxAdapter  # noqa: PLC0415
        return DocxAdapter().extract(path, file_id)
    if suffix == ".pdf":
        from engine.adapters.pdf import PdfAdapter  # noqa: PLC0415  (needs pymupdf)
        return PdfAdapter().extract(path, file_id)
    if suffix in _TEXT_SUFFIXES:
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp1255", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        segs, n = [], 0
        for line in text.splitlines():
            if line.strip():
                segs.append(Segment(segment_id=f"{file_id}:{n}", file_id=file_id, text=line,
                                    location=Location(file_type=FileType.TEXT, paragraph=n)))
                n += 1
        return ExtractResult(file_id=file_id, file_type=FileType.TEXT, segments=segs,
                             coverage=Coverage(status="full"))
    if suffix == ".xlsx":
        from engine.adapters.xlsx.adapter import XlsxAdapter  # noqa: PLC0415
        return XlsxAdapter().extract(path, file_id)
    raise ValueError(f"unsupported file type: {suffix or path.name}")


def detect_file(path: str | Path, policy: Policy | None = None, detector: HybridDetector | None = None,
                file_id: str = "f1") -> list[Finding]:
    """Detect in a file (.docx, .pdf, text files). Raises ValueError if the adapter reports an error."""
    ex = extract_file(path, file_id)
    if ex.error is not None:
        raise ValueError(f"{ex.error.code}: {ex.error.message}")
    return (detector or HybridDetector()).detect(ex.segments, policy or default_policy())


# ====================================================================== CLI
def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m engine.detect.hybrid_detector",
                                 description="AgentGuard detector: list findings in a text or file")
    ap.add_argument("file", nargs="?", help=".docx / .pdf / text file")
    ap.add_argument("--text", help="scan this string instead of a file")
    ap.add_argument("--policy", help="Policy JSON (default: contracts/examples/policy_default.json)")
    ap.add_argument("--table", action="store_true", help="print a readable table instead of JSON")
    ap.add_argument("--out", help="also write the JSON to this path")
    args = ap.parse_args(argv)
    if not args.file and args.text is None:
        ap.error("give a file or --text")
    policy = Policy.model_validate_json(Path(args.policy).read_text(encoding="utf-8")) if args.policy \
        else default_policy()
    findings = detect_text(args.text, policy) if args.text is not None else detect_file(args.file, policy)
    data = [f.model_dump(mode="json") for f in findings]
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.table:
        for f in findings:
            print(f"{f.category.value:16} {f.confidence:4.2f} {f.detector:10} {f.segment_id:8} {f.text}")
        print(f"-- {len(findings)} findings")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
