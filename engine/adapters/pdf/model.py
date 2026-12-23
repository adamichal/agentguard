"""Characters, lines and blocks of a PDF page, with the hidden-text checks.

Everything here is computed from geometry and the drawing order, so extract() and apply()
get the same result from the same file.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pymupdf

from . import bidi

TINY_POINTS = 2.0          # a glyph this small is not meant to be read
SPACE_GAP = 0.15           # gap between glyphs, as a fraction of the font size, that means a space
CELL_GAP = 1.0             # a gap this wide next to a number separates two table cells
_WHITE = 0xFFFFFF

# no TEXT_MEDIABOX_CLIP: text outside the page must be seen (and removed), not silently dropped
TEXT_FLAGS = (pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE
              | pymupdf.TEXT_ACCURATE_BBOXES)


@dataclass
class Glyph:
    c: str
    bbox: tuple[float, float, float, float]
    origin: tuple[float, float]
    size: float
    color: int
    stream: int                    # position in extraction order (≈ content stream order)
    hidden_reason: str | None = None

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) / 2, (y0 + y1) / 2


@dataclass
class LChar:
    """One character of a segment's text; glyph is None for a space we inserted."""
    c: str
    glyph: Glyph | None
    line: int                      # index of the visual line inside the block


@dataclass
class Block:
    page: int                      # 0-based
    lines: list[list[LChar]] = field(default_factory=list)


def _contains(rect, pt) -> bool:
    x0, y0, x1, y1 = rect
    return x0 <= pt[0] <= x1 and y0 <= pt[1] <= y1


class PageScanner:
    """Glyphs of one page plus what is drawn around them (fills, images, invisible text)."""

    def __init__(self, page: pymupdf.Page):
        self.page = page
        self.rect = tuple(page.rect)
        self.images = [tuple(i["bbox"]) for i in page.get_image_info()]
        self.fills = []            # (rect, seqno, is_white)
        for d in page.get_drawings():
            fill = d.get("fill")
            if fill is None or (d.get("fill_opacity") or 1) == 0:
                continue
            self.fills.append((tuple(d["rect"]), d.get("seqno", 0), tuple(fill) == (1.0, 1.0, 1.0)))
        self.rotated = []          # boxes of lines not written left to right; filled by glyphs()
        self._trace = {}           # rounded origin -> (render type, opacity, seqno)
        for span in page.get_texttrace():
            for ch in span["chars"]:
                key = (round(ch[2][0], 1), round(ch[2][1], 1))
                self._trace[key] = (span.get("type", 0), span.get("opacity", 1), span.get("seqno", 0))

    def glyphs(self) -> list[list[Glyph]]:
        """Glyphs grouped by MuPDF text block, hidden reason filled in."""
        blocks: list[list[Glyph]] = []
        n = 0
        for b in self.page.get_text("rawdict", flags=TEXT_FLAGS, clip=pymupdf.INFINITE_RECT())["blocks"]:
            if b.get("type") != 0:
                continue
            out: list[Glyph] = []
            for line in b["lines"]:
                if line["dir"][0] < 0.99 and any(ch["c"].strip() for s in line["spans"] for ch in s["chars"]):
                    self.rotated.append(tuple(line["bbox"]))
                for span in line["spans"]:
                    for ch in span["chars"]:
                        g = Glyph(ch["c"], tuple(ch["bbox"]), tuple(ch["origin"]), span["size"],
                                  span["color"], n)
                        n += 1
                        g.hidden_reason = self._hidden(g)
                        out.append(g)
            if out:
                blocks.append(out)
        return blocks

    def _over_image(self, g: Glyph) -> bool:
        return any(_contains(r, g.center) for r in self.images)

    def _hidden(self, g: Glyph) -> str | None:
        x0, y0, x1, y1 = g.bbox
        px0, py0, px1, py1 = self.rect
        if x1 <= px0 or x0 >= px1 or y1 <= py0 or y0 >= py1:
            return "off_page"
        rtype, opacity, seq = self._trace.get((round(g.origin[0], 1), round(g.origin[1], 1)), (0, 1, 0))
        if rtype == 3 or opacity == 0:
            # invisible text over a picture is an OCR layer: it is what the picture says
            return None if self._over_image(g) else "zero_opacity"
        if g.size <= TINY_POINTS and not g.c.isspace():
            return "tiny_font"
        if g.color == _WHITE and not g.c.isspace():
            under = any(not white and s < seq and _contains(r, g.center) for r, s, white in self.fills)
            if not under and not self._over_image(g):
                return "white_text"
        if any(s > seq and not white and _contains(r, g.center) for r, s, white in self.fills):
            return "covered"           # a box drawn on top of the text (a fake redaction)
        return None

    def ocr_covers(self, image_rect) -> bool:
        return any(rtype == 3 for (x, y), (rtype, _, _) in self._trace.items()
                   if _contains(image_rect, (x, y)))


# ------------------------------------------------------------------ lines and logical order
def cluster_lines(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """Group glyphs whose baselines are within a third of the font size."""
    lines: list[list[Glyph]] = []
    for g in sorted(glyphs, key=lambda g: (g.origin[1], g.origin[0])):
        if lines:
            last = lines[-1]
            if abs(last[0].origin[1] - g.origin[1]) <= max(last[0].size, g.size, 1.0) / 3:
                last.append(g)
                continue
        lines.append([g])
    return lines


def _visual_with_spaces(line: list[Glyph]) -> list[Glyph | str]:
    vis = sorted(line, key=lambda g: (g.bbox[0], g.stream))
    out: list[Glyph | str] = []
    for g in vis:
        if out and isinstance(out[-1], Glyph):
            prev = out[-1]
            gap = g.bbox[0] - prev.bbox[2]
            if gap > SPACE_GAP * max(g.size, prev.size) and not prev.c.isspace() and not g.c.isspace():
                out.append(" ")
        out.append(g)
    return out


def _cells(items: list[Glyph | str]) -> list[list[Glyph | str]]:
    """Cut a line (visual order) at wide gaps next to a number or a currency sign.

    In a price table the quantity and the price sit side by side with no letter between them. Read as
    one run they come out in the wrong order and the currency sign lands on the quantity. A gap next to
    a letter needs no cut: the order is the same, and an English phrase must stay in one piece.
    """
    cells: list[list[Glyph | str]] = [[]]
    prev: Glyph | None = None
    for item in items:
        if isinstance(item, Glyph) and not item.c.isspace():
            if (prev is not None and item.bbox[0] - prev.bbox[2] > CELL_GAP * max(item.size, prev.size)
                    and not prev.c.isalpha() and not item.c.isalpha()):
                cells.append([])
            prev = item
        cells[-1].append(item)
    return cells


def logical_line(line: list[Glyph], index: int) -> list[LChar]:
    base = bidi.base_direction([g.c for g in sorted(line, key=lambda g: g.stream)])
    text_of = lambda x: x if isinstance(x, str) else x.c   # noqa: E731
    cells = _cells(_visual_with_spaces(line))
    out: list[LChar] = []
    for cell in reversed(cells) if base == "R" else cells:
        if out:
            out.append(LChar("\t", None, index))      # not a space: "1,450 620" would read as one number
        for item, rtl in bidi.visual_to_logical(cell, text_of, base):
            c = text_of(item)
            out.append(LChar(bidi.mirror(c) if rtl else c, None if isinstance(item, str) else item, index))
    return out


def build_block(page: int, glyphs: list[Glyph]) -> Block:
    return Block(page, [logical_line(l, i) for i, l in enumerate(cluster_lines(glyphs))])


def segment_chars(block: Block, keep) -> list[LChar]:
    """The block's characters that pass keep(glyph), lines joined by one space, spaces collapsed."""
    out: list[LChar] = []
    for line in block.lines:
        chars = [lc for lc in line if lc.glyph is None or lc.c.isspace() or keep(lc.glyph)]
        if not any(lc.glyph is not None and not lc.c.isspace() for lc in chars):
            continue
        if out:
            out.append(LChar(" ", None, line[0].line))
        out.extend(chars)
    collapsed: list[LChar] = []
    for lc in out:
        if lc.c.isspace() and (not collapsed or collapsed[-1].c.isspace()):
            if lc.c == "\t" and collapsed and lc.glyph is None:
                collapsed[-1] = lc                    # the cell border wins over the space before it
            continue
        plain = not lc.c.isspace() or lc.c == " " or (lc.c == "\t" and lc.glyph is None)
        collapsed.append(lc if plain else LChar(" ", lc.glyph, lc.line))
    while collapsed and collapsed[-1].c.isspace():
        collapsed.pop()
    return collapsed
