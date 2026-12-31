"""Shared EditPlan logic for every document adapter (pdf, docx, mock).

Rules this module enforces (proposed as contract clarifications, see CONTRACT_NOTES.md):
- offsets are Python str indices (code points) into Segment.text, 0 <= start < end <= len(text)
  (start == end is allowed only for nothing; an empty range is rejected)
- ops on the same segment must not overlap; overlapping ops are rejected, not merged
- WARN / IGNORE never appear in a plan
- disabled ops (enabled=False) are skipped and are not reported as applied or failed
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from agentguard_contracts import Action, EditOp, EditPlan, ExtractResult, Segment

LONG_NUMBER = 9
_LETTER = r"[^\W\d_]"
_PREFIX = "[ובכלמשה]"             # Hebrew letters written glued to the next word, up to three
_WORD_START = "(?:" + "|".join(rf"(?<=(?<!{_LETTER}){_PREFIX * n})" for n in range(4)) + ")"
HIDDEN_KEY = "hidden:"          # prefix of the removed_values() key of a stripped hidden segment


@dataclass
class PlanCheck:
    """Result of validating a plan against the segments it was made for."""
    ok_ops: list[EditOp] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)   # op_id -> reason


def check_plan(segments: list[Segment], plan: EditPlan) -> PlanCheck:
    by_id = {s.segment_id: s for s in segments}
    out = PlanCheck()
    per_segment: dict[str, list[EditOp]] = {}
    for op in plan.ops:
        if not op.enabled:
            continue
        seg = by_id.get(op.segment_id)
        if seg is None:
            out.failed[op.op_id] = "unknown_segment"
            continue
        if op.action in (Action.WARN, Action.IGNORE):
            out.failed[op.op_id] = "action_not_allowed_in_plan"
            continue
        if not (0 <= op.start < op.end <= len(seg.text)):
            out.failed[op.op_id] = "bad_offsets"
            continue
        per_segment.setdefault(op.segment_id, []).append(op)

    for ops in per_segment.values():
        ops.sort(key=lambda o: (o.start, o.end))
        prev: EditOp | None = None
        for op in ops:
            if prev is not None and op.start < prev.end:
                out.failed[op.op_id] = f"overlaps:{prev.op_id}"
                continue
            out.ok_ops.append(op)
            prev = op
    return out


def apply_to_text(text: str, ops: list[EditOp]) -> str:
    """Apply non-overlapping ops of ONE segment; right to left so offsets stay valid."""
    for op in sorted(ops, key=lambda o: o.start, reverse=True):
        text = text[: op.start] + op.replacement + text[op.end:]
    return text


def apply_to_segments(segments: list[Segment], plan: EditPlan) -> tuple[list[Segment], PlanCheck, int]:
    """Clean copy of the segments: ops applied, hidden segments dropped if plan.strip_hidden.

    Returns (clean segments, plan check, number of hidden segments removed).
    """
    check = check_plan(segments, plan)
    by_seg: dict[str, list[EditOp]] = {}
    for op in check.ok_ops:
        by_seg.setdefault(op.segment_id, []).append(op)

    clean: list[Segment] = []
    hidden_removed = 0
    for seg in segments:
        if seg.hidden and plan.strip_hidden:
            hidden_removed += 1
            continue
        new_text = apply_to_text(seg.text, by_seg.get(seg.segment_id, []))
        clean.append(seg.model_copy(update={"text": new_text}))
    return clean, check, hidden_removed


def removed_values(extract: ExtractResult, plan: EditPlan, applied: list[EditOp]) -> dict[str, str]:
    """op_id -> original text that must NOT survive in the clean copy (residue check input).

    Values of hidden segments that were stripped are reported under the key 'hidden:<segment_id>'.
    A hidden value that the clean copy also shows as visible text (a title property equal to the
    heading, a bookmark, a comment that quotes one word) is left out: it is there on purpose, and
    counting it as a residue would block a valid file. So is a value that a generalization writes.
    """
    by_id = {s.segment_id: s for s in extract.segments}
    vals = {op.op_id: by_id[op.segment_id].text[op.start:op.end] for op in applied}
    vals = {op_id: value for op_id, value in vals.items() if value.strip() and not is_published(value, applied)}
    if plan.strip_hidden:
        by_seg: dict[str, list[EditOp]] = {}
        for op in applied:
            by_seg.setdefault(op.segment_id, []).append(op)
        # visible text as it should look after the edits, so a value the plan replaced still counts
        kept = [_norm(apply_to_text(s.text, by_seg.get(s.segment_id, [])))
                for s in extract.segments if not s.hidden]
        for s in extract.segments:
            if s.hidden and s.text.strip() and not any(
                    contains_value(text, _norm(s.text), HIDDEN_KEY) for text in kept):
                vals[f"{HIDDEN_KEY}{s.segment_id}"] = s.text
    return vals


def _norm(s: str) -> str:
    return " ".join(s.split())


def value_regex(value: str, key: str) -> str:
    """Regex for a removed value that is really still there, not part of something longer.

    - number: 1500 is not in 15000, 11500 or 1,500,000; "500" is not in "1,500". From 9 digits on
      (IDs, cards, phones) it counts anywhere: such a match is never chance.
    - one word: as a word, also with Hebrew prefix letters glued to it: "כהן" is in "לכהן",
      "לוי" is not in "תלוי". Punctuation, digits and "_" around it do not hide it.
    - several words: the same, at both ends: "מתן שירותי" is not in "מתן שירותים".
    - an e-mail, a name with punctuation and the like: anywhere.
    - stripped hidden value (HIDDEN_KEY): whole words only. A hidden cell "1500" is neither left
      in, nor excused by, a visible "15000".
    """
    body = r"\s+".join(re.escape(word) for word in value.split())
    if key.startswith(HIDDEN_KEY):
        return rf"(?<!\w){body}(?!\w)"
    if "".join(value.split()).isalpha():
        return _WORD_START + body + rf"(?!{_LETTER})"
    before = after = ""
    if sum(c.isdigit() for c in value) < LONG_NUMBER:
        if value[0].isdigit():
            before = r"(?<!\d)" + (r"(?<!\d,)" if re.match(r"\d{3}(?!\d)", value) else "")
        if value[-1].isdigit():
            after = r"(?!\d)" + (r"(?!,\d{3}(?!\d))" if re.search(r"(?<!\d)\d{1,3}$", value) else "")
    return before + body + after


def contains_value(text: str, value: str, key: str) -> bool:
    """Is a removed value still in `text`? See value_regex for what counts."""
    return re.search(value_regex(value, key), text) is not None


def is_published(value: str, ops: list[EditOp]) -> bool:
    """Does a generalization write this very text? "100 אלף ₪" becomes "עד 100 אלף ₪": finding it in
    the clean copy says nothing about the original, so it cannot be searched for as a residue."""
    return any(op.action == Action.GENERALIZE and contains_value(_norm(op.replacement), _norm(value), op.op_id)
               for op in ops)


def find_residues(clean_segments: list[Segment], removed: dict[str, str], min_len: int = 3):
    """Search the re-extracted clean copy for every removed value.

    Whitespace is normalised on both sides (a docx run split or a pdf line break must not
    hide a residue). Values shorter than min_len are skipped: they match by chance.
    """
    from agentguard_contracts import Residue

    residues: list[Residue] = []
    texts = [(_norm(seg.text), seg) for seg in clean_segments]
    for key, value in removed.items():
        needle = _norm(value)
        if len(needle) < min_len:
            continue
        for text, seg in texts:
            # the plain search first: it is a must for any match, and a regex for every pair took minutes on long files
            if needle in text and contains_value(text, needle, key):
                residues.append(Residue(op_id=key, found_in=seg.location))
                break
    return residues
