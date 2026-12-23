"""Walk a PDF in a fixed order and cut it into slots, the editable units behind Segments.

Order: for each page, its text blocks (visible text of the block, then one slot per kind of
hidden text in it), then its annotations (note text, author); after all pages, the outline
(bookmarks) and the document metadata. extract() and apply() both walk the same file, so slot
n in apply is segment n of the extract.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import pymupdf

from agentguard_contracts import EditOp, FileType, Location, UncoveredPart

from . import model

META_FIELDS = ("author", "title", "subject", "keywords")
MIN_IMAGE_POINTS = 12.0          # smaller pictures are bullets and rules, not content


def _union(boxes) -> tuple[float, float, float, float] | None:
    boxes = list(boxes)
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


@dataclass
class TextSlot:
    page: int
    chars: list[model.LChar]
    hidden_reason: str | None = None

    @property
    def text(self) -> str:
        return "".join(c.c for c in self.chars)

    @property
    def location(self) -> Location:
        bbox = _union(c.glyph.bbox for c in self.chars if c.glyph is not None)
        return Location(file_type=FileType.PDF, page=self.page + 1,
                        bbox=tuple(round(v, 2) for v in bbox) if bbox else None)


@dataclass
class ValueSlot:
    """Text that is not drawn on the page: annotation content, bookmarks, metadata."""
    location: Location
    get: Callable[[], str]
    set: Callable[[str], None]
    hidden_reason: str | None = "metadata"

    @property
    def text(self) -> str:
        return self.get() or ""

    def apply(self, ops: list[EditOp]) -> None:
        from engine.adapters.doccommon.ops import apply_to_text
        self.set(apply_to_text(self.text, ops))

    def strip(self) -> None:
        self.set("")


@dataclass
class Walk:
    slots: list = field(default_factory=list)
    uncovered: list[UncoveredPart] = field(default_factory=list)
    pages: dict = field(default_factory=dict)      # keeps Page objects alive for annotation slots


def _annot_slots(doc, pno: int, page: pymupdf.Page, walk: Walk) -> None:
    walk.pages[pno] = page
    for xref in [a.xref for a in page.annots() or []]:
        def annot(x=xref):
            return page.load_annot(x)

        def setter(key, x=xref):
            def set_(v):
                a = annot(x)
                a.set_info({key: v})
                a.update()
            return set_

        a = annot()
        if a.type[0] in (pymupdf.PDF_ANNOT_LINK, pymupdf.PDF_ANNOT_WIDGET, pymupdf.PDF_ANNOT_REDACT):
            continue
        loc = Location(file_type=FileType.PDF, page=pno + 1, part="comment",
                       bbox=tuple(round(v, 2) for v in a.rect))
        for key in ("content", "title"):
            walk.slots.append(ValueSlot(loc, (lambda k=key, x=xref: annot(x).info.get(k, "")),
                                        setter(key), "comment"))


def _uncovered(doc, pno: int, page: pymupdf.Page, scanner: model.PageScanner, walk: Walk) -> None:
    def add(reason, rect=None):
        walk.uncovered.append(UncoveredPart(location=Location(
            file_type=FileType.PDF, page=pno + 1,
            bbox=tuple(round(v, 2) for v in rect) if rect else None), reason=reason))

    for rect in scanner.rotated:
        add("unsupported_part", rect)                 # vertical / slanted text: read in the wrong order
    for rect in scanner.images:
        if (rect[2] - rect[0] >= MIN_IMAGE_POINTS and rect[3] - rect[1] >= MIN_IMAGE_POINTS
                and not scanner.ocr_covers(rect)):
            add("image_no_ocr", rect)
    if any(w.field_value not in (None, "", "Off") for w in page.widgets() or []):
        add("unsupported_part")                       # form field values
    if any(link.get("uri") for link in page.get_links()):
        add("unsupported_part")                       # link targets (mailto:, urls)


def walk(doc: pymupdf.Document) -> Walk:
    w = Walk()
    for pno in range(doc.page_count):
        page = doc[pno]
        w.pages[pno] = page
        scanner = model.PageScanner(page)
        for glyphs in scanner.glyphs():
            block = model.build_block(pno, glyphs)
            w.slots.append(TextSlot(pno, model.segment_chars(block, lambda g: g.hidden_reason is None)))
            reasons = sorted({g.hidden_reason for g in glyphs if g.hidden_reason})
            for reason in reasons:
                w.slots.append(TextSlot(pno, model.segment_chars(block, lambda g, r=reason: g.hidden_reason == r),
                                        reason))
        _annot_slots(doc, pno, page, w)
        _uncovered(doc, pno, page, scanner, w)

    toc = doc.get_toc(simple=False)
    for i in range(len(toc)):
        def get(i=i):
            return doc.get_toc(simple=False)[i][1]

        def set_(v, i=i):
            t = doc.get_toc(simple=False)
            t[i][1] = v
            doc.set_toc(t)
        w.slots.append(ValueSlot(Location(file_type=FileType.PDF, part="metadata"), get, set_))

    for key in META_FIELDS:
        def get(k=key):
            return (doc.metadata or {}).get(k) or ""

        def set_(v, k=key):
            m = dict(doc.metadata or {})
            m[k] = v
            doc.set_metadata({kk: vv for kk, vv in m.items() if kk in META_FIELDS + ("creator", "producer")})
        w.slots.append(ValueSlot(Location(file_type=FileType.PDF, part="metadata"), get, set_))

    if any(not layer.get("on", True) for layer in doc.get_ocgs().values()):
        w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.PDF),
                                         reason="unsupported_part"))    # a switched-off layer: not extracted
    if doc.embfile_count():
        w.uncovered.append(UncoveredPart(location=Location(file_type=FileType.PDF), reason="embedded_object"))
    return w
