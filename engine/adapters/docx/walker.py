"""Walk a .docx in a fixed order and cut it into slots: the editable units behind Segments.

extract() and apply() both call walk() on the same file, so slot n in apply is the slot that
became segment n in extract. Order: headers, body, footers, footnotes, endnotes, comments,
metadata. A textbox follows the paragraph that anchors it.

One slot = the visible runs of one paragraph, or one group of consecutive hidden runs
(white / tiny / vanish), or one metadata value. Locations follow CONTRACT_NOTES item 5:
paragraph in a cell -> table=(t, r, c) + paragraph index inside the cell; elsewhere
paragraph = index inside its part. Nested tables keep the outer cell's (t, r, c).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from lxml import etree

from agentguard_contracts import EditOp, FileType, Location, UncoveredPart

from . import runs as runmod, unread
from .hidden import StyleResolver, hidden_reason
from .ns import (A_NS, ALTERNATE_CONTENT, CUSTOM_XML, DEL, FALLBACK, MOVE_FROM, P, R, R_NS,
                 SDT, SDT_CONTENT, TBL, TC, TR, TXBX_CONTENT, V_NS, has_ancestor, owned, val, w)

RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
RT_HEADER, RT_FOOTER = RT + "header", RT + "footer"
RT_FOOTNOTES, RT_ENDNOTES, RT_COMMENTS = RT + "footnotes", RT + "endnotes", RT + "comments"
RT_EXTENDED = RT + "extended-properties"
RT_THUMBNAIL = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
EP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"

CORE_FIELDS = ("author", "last_modified_by", "title", "subject", "keywords", "comments",
               "category", "content_status", "identifier", "version")
APP_FIELDS = ("Company", "Manager")


# ------------------------------------------------------------------ slots
@dataclass
class RunSlot:
    location: Location
    runs: list
    hidden_reason: str | None = None

    @property
    def text(self) -> str:
        return runmod.text_of(self.runs)

    def apply(self, ops: list[EditOp]) -> dict[str, str]:
        return runmod.apply_ops(self.runs, ops)

    def strip(self) -> None:
        runmod.remove_runs(self.runs)


@dataclass
class ValueSlot:
    """A value that is not run text: a core property, a comment author."""
    location: Location
    get: Callable[[], str]
    set: Callable[[str], None]
    hidden_reason: str | None = "metadata"

    @property
    def text(self) -> str:
        return self.get() or ""

    def apply(self, ops: list[EditOp]) -> dict[str, str]:
        from engine.adapters.doccommon.ops import apply_to_text
        self.set(apply_to_text(self.text, ops))
        return {}

    def strip(self) -> None:
        self.set("")


@dataclass
class Walk:
    slots: list = field(default_factory=list)
    uncovered: list[UncoveredPart] = field(default_factory=list)
    xml_parts: dict = field(default_factory=dict)     # id(part) -> (part, root) parsed from a blob
    comments_root: object = None


# ------------------------------------------------------------------ parts
def xml_root(part, walk: Walk):
    """python-docx parses some parts (document, header, comments); others (footnotes,
    app.xml) stay a blob. Parse those once and remember to write them back."""
    if hasattr(part, "element"):
        return part.element
    if id(part) not in walk.xml_parts:
        walk.xml_parts[id(part)] = (part, etree.fromstring(part.blob))
    return walk.xml_parts[id(part)][1]


def flush_xml_parts(walk: Walk) -> None:
    for part, root in walk.xml_parts.values():
        part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _related(part, reltype: str):
    rels = [r for r in part.rels.values() if r.reltype == reltype and not r.is_external]
    rels.sort(key=lambda r: (len(r.rId), r.rId))
    return [r.target_part for r in rels]


# ------------------------------------------------------------------ the walk
class _Walker:
    def __init__(self, doc):
        self.doc = doc
        self.walk = Walk()
        self.styles = StyleResolver(doc.styles.element if doc.styles is not None else None)
        bg = doc.element.find(w("background"))
        self.page_is_white = bg is None or (bg.get(w("color")) or "FFFFFF").upper() in {"FFFFFF", "AUTO"}
        self.textbox_paragraphs = 0

    def loc(self, part: str, **kw) -> Location:
        return Location(file_type=FileType.DOCX, part=part, **kw)

    # -- stories
    def story(self, container, part: str, comment: bool = False) -> None:
        """Paragraphs and tables of a body, header, footer, note or comment, in order."""
        counter = {"p": 0, "tbl": 0}
        for child in self._blocks(container):
            if child.tag == P:
                self.paragraph(child, self.loc(part, paragraph=counter["p"]), comment)
                counter["p"] += 1
            elif child.tag == TBL:
                self.table(child, counter["tbl"], part, comment)
                counter["tbl"] += 1

    def _blocks(self, container):
        """Block children, looking through content controls (w:sdt) and w:customXml."""
        for child in container:
            if child.tag in (P, TBL):
                yield child
            elif child.tag == SDT:
                content = child.find(SDT_CONTENT)
                if content is not None:
                    yield from self._blocks(content)
            elif child.tag == CUSTOM_XML:
                yield from self._blocks(child)

    def table(self, tbl, t: int, part: str, comment: bool) -> None:
        for r, tr in enumerate(self._rows(tbl)):
            col = 0
            for tc in self._cells(tr):
                k = 0
                for p in self._cell_paragraphs(tc):
                    self.paragraph(p, self.loc(part, table=(t, r, col), paragraph=k), comment)
                    k += 1
                span = tc.find(f"{w('tcPr')}/{w('gridSpan')}")
                col += int(val(span) or 1)

    def _rows(self, tbl):
        for child in tbl:
            if child.tag == TR:
                yield child
            elif child.tag in (SDT, CUSTOM_XML):
                yield from (tr for tr in child.iter(TR) if self._parent_table(tr) is tbl)

    def _cells(self, tr):
        for child in tr:
            if child.tag == TC:
                yield child
            elif child.tag in (SDT, CUSTOM_XML):
                yield from (tc for tc in child.iter(TC) if tc.getparent() is not None
                            and self._parent_row(tc) is tr)

    @staticmethod
    def _parent_table(el):
        a = el.getparent()
        while a is not None and a.tag != TBL:
            a = a.getparent()
        return a

    @staticmethod
    def _parent_row(el):
        a = el.getparent()
        while a is not None and a.tag != TR:
            a = a.getparent()
        return a

    def _cell_paragraphs(self, container):
        """Every paragraph in a cell, nested tables included (they keep the outer location)."""
        for child in self._blocks(container):
            if child.tag == P:
                yield child
            else:
                for tr in self._rows(child):
                    for tc in self._cells(tr):
                        yield from self._cell_paragraphs(tc)

    # -- one paragraph
    def paragraph(self, p, location: Location, comment: bool) -> None:
        runs = [r for r in owned(p, R) if not has_ancestor(r, {DEL, MOVE_FROM}, p)]
        visible, groups = [], []          # groups: [(reason, [runs])]
        for r in runs:
            if not runmod.pieces([r]):
                continue                  # no text: a drawing, a comment mark, an empty run
            reason = hidden_reason(r, p, self.styles, self.page_is_white)
            if reason is None:
                visible.append(r)
            elif groups and groups[-1][0] == reason and groups[-1][2] == len(visible):
                groups[-1][1].append(r)   # same reason, no visible text in between
            else:
                groups.append((reason, [r], len(visible)))
        if comment:                       # a comment is hidden as a whole
            self.walk.slots.append(RunSlot(location, visible + [r for g in groups for r in g[1]], "comment"))
        else:
            self.walk.slots.append(RunSlot(location, visible))
            for reason, group, _ in groups:
                self.walk.slots.append(RunSlot(location, group, reason))
        self._uncovered(p, location)
        for txbx in owned(p, TXBX_CONTENT):
            for tp in self._cell_paragraphs(txbx):
                self.paragraph(tp, self.loc("textbox", paragraph=self.textbox_paragraphs), comment)
                self.textbox_paragraphs += 1

    def _uncovered(self, p, location: Location) -> None:
        def add(reason):
            self.walk.uncovered.append(UncoveredPart(location=location, reason=reason))

        if any(el.text for tag in (w("delText"), w("t")) for el in owned(p, tag)
               if has_ancestor(el, {DEL, MOVE_FROM}, p)):
            add("unsupported_part")       # tracked deletion: still in the file, not scanned
        if any(True for _ in owned(p, f"{{{A_NS}}}blip")) or any(True for _ in owned(p, f"{{{V_NS}}}imagedata")):
            add("image_no_ocr")
        if any(True for _ in owned(p, w("object"))):
            add("embedded_object")
        if (any(h.get(f"{{{R_NS}}}id") for h in owned(p, w("hyperlink")))
                or any(True for _ in owned(p, w("instrText")))
                or any(True for _ in owned(p, w("fldSimple")))):
            add("unsupported_part")       # link target / field code: text outside the runs

    # -- notes, comments, metadata
    def notes(self, reltype: str, tag: str) -> None:
        for part in _related(self.doc.part, reltype):
            root = xml_root(part, self.walk)
            k = 0
            for note in root.iterfind(w(tag)):
                if note.get(w("type")) in ("separator", "continuationSeparator", "continuationNotice"):
                    continue
                for p in self._cell_paragraphs(note):
                    self.paragraph(p, self.loc("footnote", paragraph=k), False)
                    k += 1

    def comments(self) -> None:
        for part in _related(self.doc.part, RT_COMMENTS):
            root = xml_root(part, self.walk)
            self.walk.comments_root = root
            k = 0
            for c in root.iterfind(w("comment")):
                self.walk.slots.append(ValueSlot(self.loc("comment"), *_attr(c, w("author")),
                                                 hidden_reason="comment"))
                for p in self._cell_paragraphs(c):
                    self.paragraph(p, self.loc("comment", paragraph=k), True)
                    k += 1

    def metadata(self) -> None:
        cp = self.doc.core_properties
        for name in CORE_FIELDS:
            self.walk.slots.append(ValueSlot(
                self.loc("metadata"),
                lambda n=name: getattr(cp, n) or "",
                lambda v, n=name: setattr(cp, n, v)))
        for part in _related(self.doc.part.package, RT_EXTENDED):
            root = xml_root(part, self.walk)
            for name in APP_FIELDS:
                el = root.find(f"{{{EP_NS}}}{name}")
                if el is not None:
                    self.walk.slots.append(ValueSlot(self.loc("metadata"), *_elem_text(el)))

    def run(self) -> Walk:
        main = self.doc.part
        for part in _related(main, RT_HEADER):
            self.story(xml_root(part, self.walk), "header")
        self.story(self.doc.element.body, "body")
        for part in _related(main, RT_FOOTER):
            self.story(xml_root(part, self.walk), "footer")
        self.notes(RT_FOOTNOTES, "footnote")
        self.notes(RT_ENDNOTES, "endnote")
        self.comments()
        self.metadata()
        unread.report(self.doc, self.walk)
        return self.walk


def _attr(el, name: str):
    def get():
        return el.get(name) or ""

    def set_(v: str):
        el.set(name, v)
        if el.get(w("initials")) is not None:
            el.set(w("initials"), "")
    return get, set_


def _elem_text(el):
    def set_(v: str):
        el.text = v
    return (lambda: el.text or ""), set_


def walk(doc) -> Walk:
    return _Walker(doc).run()


# ------------------------------------------------------------------ clean-up used by apply
def drop_comments(doc, walk: Walk) -> None:
    """Remove every comment and its anchors (range marks and reference runs) from all stories."""
    if walk.comments_root is None:
        return
    for c in list(walk.comments_root.iterfind(w("comment"))):
        walk.comments_root.remove(c)
    roots = [doc.element] + [xml_root(p, walk) for rt in (RT_HEADER, RT_FOOTER, RT_FOOTNOTES, RT_ENDNOTES)
                             for p in _related(doc.part, rt)]
    for root in roots:
        for tag in ("commentRangeStart", "commentRangeEnd"):
            for el in list(root.iter(w(tag))):
                el.getparent().remove(el)
        for ref in list(root.iter(w("commentReference"))):
            run = ref.getparent()
            if run.tag == R and all(ch.tag in (w("rPr"), w("commentReference")) for ch in run):
                run.getparent().remove(run)
            else:
                run.remove(ref)
    # comments{Extended,Ids,Extensible} and people.xml carry author names: drop them
    for rId, rel in list(doc.part.rels.items()):
        tail = rel.reltype.rsplit("/", 1)[-1]
        if tail in ("commentsExtended", "commentsIds", "commentsExtensible", "people"):
            doc.part.drop_rel(rId)


def drop_thumbnail(doc) -> None:
    """docProps/thumbnail.* is a picture of page 1 of the ORIGINAL: never ship it."""
    rels = doc.part.package.rels
    for rId in [rId for rId, rel in rels.items() if rel.reltype == RT_THUMBNAIL]:
        del rels[rId]


def drop_textbox_fallbacks(doc, walk: Walk) -> None:
    """A textbox is stored twice (DrawingML + VML fallback); we edit the first, so drop the second."""
    roots = [doc.element] + [xml_root(p, walk) for rt in (RT_HEADER, RT_FOOTER) for p in _related(doc.part, rt)]
    for root in roots:
        for alt in root.iter(ALTERNATE_CONTENT):
            for fb in alt.findall(FALLBACK):
                if any(True for _ in fb.iter(TXBX_CONTENT)):
                    alt.remove(fb)
