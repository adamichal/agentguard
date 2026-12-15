"""Text model of a group of w:r runs, and in-place replacement inside it.

A Word paragraph keeps its text in runs, and one value (a name, an ID) is often split across
several runs because of formatting, spell-check marks or editing history. This module maps
Segment offsets (Python str indices) to the run children that hold those characters, so an
EditOp can be applied without losing formatting: the replacement takes the formatting of the
run where the value starts, and the rest of the value is removed from the following runs.
"""
from __future__ import annotations

from dataclasses import dataclass

from agentguard_contracts import EditOp

from .ns import XML_SPACE, w

# run child -> the text it stands for. w:t is the only editable one.
_CHAR_OF = {w("tab"): "\t", w("ptab"): "\t", w("br"): "\n", w("cr"): "\n", w("noBreakHyphen"): "-"}
_T = w("t")


@dataclass
class Piece:
    el: object       # the run child (w:t, w:tab, ...)
    start: int       # offset of its first character in the joined text
    text: str

    @property
    def end(self) -> int:
        return self.start + len(self.text)

    @property
    def editable(self) -> bool:
        return self.el.tag == _T


def pieces(runs) -> list[Piece]:
    out: list[Piece] = []
    pos = 0
    for r in runs:
        for child in r:
            if child.tag == _T:
                text = child.text or ""
            elif child.tag in _CHAR_OF:
                text = _CHAR_OF[child.tag]
            else:
                continue
            if text:
                out.append(Piece(child, pos, text))
                pos += len(text)
    return out


def text_of(runs) -> str:
    return "".join(p.text for p in pieces(runs))


def _set_text(t_el, text: str) -> None:
    t_el.text = text
    if text != text.strip():
        t_el.set(XML_SPACE, "preserve")


def replace(runs, start: int, end: int, replacement: str) -> str | None:
    """Replace [start, end) of text_of(runs). Returns None on success, else a failure reason."""
    hit = [p for p in pieces(runs) if p.start < end and p.end > start]
    first_text = next((p for p in hit if p.editable), None)
    if first_text is None:
        return "no_text_run"         # the range holds only tabs/breaks: nothing to put text in
    for p in hit:
        if not p.editable:           # a tab or break inside the value goes with it
            p.el.getparent().remove(p.el)
            continue
        keep_before = p.text[: max(0, start - p.start)]
        keep_after = p.text[max(0, end - p.start):] if end < p.end else ""
        middle = replacement if p is first_text else ""
        _set_text(p.el, keep_before + middle + keep_after)
    return None


def apply_ops(runs, ops: list[EditOp]) -> dict[str, str]:
    """Apply non-overlapping ops (already validated by doccommon.ops.check_plan).

    Right to left, so earlier offsets stay valid. Returns {op_id: reason} for ops that failed.
    """
    failed: dict[str, str] = {}
    for op in sorted(ops, key=lambda o: o.start, reverse=True):
        reason = replace(runs, op.start, op.end, op.replacement)
        if reason:
            failed[op.op_id] = reason
    return failed


def remove_runs(runs) -> None:
    for r in runs:
        parent = r.getparent()
        if parent is not None:
            parent.remove(r)
