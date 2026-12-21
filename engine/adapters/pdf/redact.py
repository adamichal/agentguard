"""Turn character ranges into redaction rectangles, and put replacement text back.

A logical range of a Hebrew line can be visually split (a number inside RTL text is drawn
apart from the words around it), so a range becomes one rectangle per visually contiguous run
of its glyphs. Each rectangle is a thin band through the middle of the glyphs, inset from the
first and last glyph: MuPDF removes every glyph whose box touches a redaction, so a full-size
box would also take the neighbours (collateral). The neighbours are checked afterwards anyway.
"""
from __future__ import annotations

import html
from dataclasses import dataclass

import pymupdf

from . import bidi, model

INSET = 0.25          # of a glyph's width, on each side of a run
BAND = 0.2            # half-height of the band, as a fraction of the glyph height


@dataclass
class Run:
    glyphs: list[model.Glyph]        # visual order

    @property
    def bbox(self) -> pymupdf.Rect:
        return pymupdf.Rect(min(g.bbox[0] for g in self.glyphs), min(g.bbox[1] for g in self.glyphs),
                            max(g.bbox[2] for g in self.glyphs), max(g.bbox[3] for g in self.glyphs))

    @property
    def band(self) -> pymupdf.Rect:
        first, last = self.glyphs[0], self.glyphs[-1]
        x0 = first.bbox[0] + INSET * (first.bbox[2] - first.bbox[0])
        x1 = last.bbox[2] - INSET * (last.bbox[2] - last.bbox[0])
        cy = sum(g.center[1] for g in self.glyphs) / len(self.glyphs)
        h = max(g.bbox[3] - g.bbox[1] for g in self.glyphs)
        return pymupdf.Rect(x0, cy - BAND * h, max(x1, x0 + 0.1), cy + BAND * h)


def runs_for(chars: list[model.LChar], page_glyphs: list[model.Glyph]) -> list[Run]:
    """Visually contiguous runs of the glyphs behind `chars`, first logical one first."""
    chosen = [c.glyph for c in chars if c.glyph is not None]
    if not chosen:
        return []
    ids = {id(g) for g in chosen}
    runs: list[Run] = []
    for line in model.cluster_lines(chosen):
        others = [g for g in page_glyphs if id(g) not in ids
                  and abs(g.origin[1] - line[0].origin[1]) <= max(g.size, line[0].size, 1.0) / 3]
        line = sorted(line, key=lambda g: g.bbox[0])
        cur = [line[0]]
        for g in line[1:]:
            between = any(cur[-1].center[0] < o.center[0] < g.center[0] and not o.c.isspace() for o in others)
            if between:
                runs.append(Run(cur))
                cur = [g]
            else:
                cur.append(g)
        runs.append(Run(cur))
    first = chosen[0]
    runs.sort(key=lambda r: 0 if any(g is first for g in r.glyphs) else 1)
    return runs


def neighbours(run: Run, page_glyphs: list[model.Glyph], removed: set[int]) -> list[model.Glyph]:
    """The closest kept glyph on each side of a run, on the same line."""
    y, size = run.glyphs[0].origin[1], run.glyphs[0].size
    same = [g for g in page_glyphs if id(g) not in removed and not g.c.isspace()
            and abs(g.origin[1] - y) <= max(g.size, size, 1.0) / 3]
    left = [g for g in same if g.center[0] < run.glyphs[0].center[0]]
    right = [g for g in same if g.center[0] > run.glyphs[-1].center[0]]
    out = []
    if left:
        out.append(max(left, key=lambda g: g.center[0]))
    if right:
        out.append(min(right, key=lambda g: g.center[0]))
    return out


def insert_text(page: pymupdf.Page, rect: pymupdf.Rect, text: str, size: float, color: int,
                rtl_context: bool = False) -> bool:
    """Write `text` into rect (shrinks to fit). Hebrew is laid out right to left; in a
    right-to-left line the text sits at the right edge of the freed space."""
    if not text.strip():
        return True
    rtl = any(bidi.strong(c) == "R" for c in text)
    r = pymupdf.Rect(rect.x0, rect.y0 - 0.15 * rect.height, rect.x1, rect.y1 + 0.15 * rect.height)
    css = (f"margin:0;padding:0;line-height:1;font-family:sans-serif;"
           f"font-size:{size:.2f}pt;color:#{color:06x};")
    if rtl or rtl_context:
        css += "text-align:right;"
    body = f'<p dir="{"rtl" if rtl else "ltr"}" style="{css}">{html.escape(text)}</p>'
    spare, _scale = page.insert_htmlbox(r, body, scale_low=0)
    return spare >= 0
