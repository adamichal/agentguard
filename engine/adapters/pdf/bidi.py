"""Rebuild logical (reading) order from the visual order glyphs have on a PDF page.

A PDF only says where each glyph is drawn. Hebrew lines are drawn right to left, while numbers,
e-mails and English inside them are drawn left to right, and producers write the glyphs to the
content stream in whatever order they like (LibreOffice: roughly logical, with spaces and
punctuation out of place). So we ignore stream order and use geometry:

1. sort the glyphs of one line by x (visual order, left to right);
2. resolve each glyph to L or R: Hebrew/Arabic letters R; Latin letters and digits L (numbers
   are always drawn LTR); a run of neutrals (spaces, punctuation) takes the direction of its
   neighbours when both sides agree, otherwise the line's base direction;
3. base RTL: reverse the whole line, then put every L run back in left-to-right order;
   base LTR: reverse only the R runs;
4. mirror brackets that ended up in an R run (the glyph drawn for "(" in RTL text is ")").

This is the inverse of the Unicode bidi algorithm for the cases documents actually contain
(one embedding level), not the full UBA.
"""
from __future__ import annotations

import unicodedata
from typing import Sequence, TypeVar

T = TypeVar("T")

_MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")


def strong(c: str) -> str | None:
    """'L', 'R' or None (neutral) for one character."""
    b = unicodedata.bidirectional(c)
    if b in ("R", "AL"):
        return "R"
    if b in ("L", "EN", "AN"):
        return "L"
    return None


def base_direction(chars_in_stream_order: Sequence[str]) -> str:
    """Direction of the first letter in the order the producer wrote them (digits don't count)."""
    for c in chars_in_stream_order:
        b = unicodedata.bidirectional(c)
        if b in ("R", "AL"):
            return "R"
        if b == "L":
            return "L"
    return "L"


def resolve(visual: Sequence[str], base: str) -> list[str]:
    dirs = [strong(c) for c in visual]
    n = len(dirs)
    i = 0
    while i < n:
        if dirs[i] is not None:
            i += 1
            continue
        j = i
        while j < n and dirs[j] is None:
            j += 1
        left = dirs[i - 1] if i > 0 else base
        right = dirs[j] if j < n else base
        fill = left if left == right else base
        for k in range(i, j):
            dirs[k] = fill
        i = j
    return dirs


def visual_to_logical(items: Sequence[T], text_of, base: str) -> list[tuple[T, bool]]:
    """items in visual order -> [(item, is_rtl)] in logical order. text_of(item) -> one char."""
    dirs = resolve([text_of(x) for x in items], base)
    runs: list[tuple[str, list[T]]] = []
    for item, d in zip(items, dirs):
        if runs and runs[-1][0] == d:
            runs[-1][1].append(item)
        else:
            runs.append((d, [item]))
    if base == "R":
        runs.reverse()
    out: list[tuple[T, bool]] = []
    for d, run in runs:
        seq = reversed(run) if d == "R" else run
        out.extend((x, d == "R") for x in seq)
    return out


def mirror(c: str) -> str:
    return c.translate(_MIRROR)
