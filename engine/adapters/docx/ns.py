"""WordprocessingML names and small lxml helpers shared by the docx adapter modules."""
from __future__ import annotations

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def w(tag: str) -> str:
    """Clark name of a w: element or attribute, e.g. w("t") -> '{...main}t'."""
    return f"{{{W_NS}}}{tag}"


P, R, T, TBL, TR, TC, SDT, SDT_CONTENT = (w(t) for t in ("p", "r", "t", "tbl", "tr", "tc", "sdt", "sdtContent"))
CUSTOM_XML = w("customXml")
DEL, MOVE_FROM = w("del"), w("moveFrom")
TXBX_CONTENT = w("txbxContent")
FALLBACK = f"{{{MC_NS}}}Fallback"
ALTERNATE_CONTENT = f"{{{MC_NS}}}AlternateContent"

OFF_VALUES = {"0", "false", "off", "none"}


def val(el) -> str | None:
    return None if el is None else el.get(w("val"))


def is_on(el) -> bool:
    """A toggle property (<w:vanish/>, <w:rtl w:val="0"/>): present and not switched off."""
    return el is not None and (val(el) or "1").lower() not in OFF_VALUES


def nearest_paragraph(el):
    """The closest w:p above `el` (a textbox paragraph, not its host, for text inside a textbox)."""
    a = el.getparent()
    while a is not None and a.tag != P:
        a = a.getparent()
    return a


def has_ancestor(el, tags: set[str], stop) -> bool:
    """True if any ancestor of `el` below `stop` has one of `tags`."""
    a = el.getparent()
    while a is not None and a is not stop:
        if a.tag in tags:
            return True
        a = a.getparent()
    return False


def owned(p, tag: str):
    """Descendants of paragraph `p` with `tag` that belong to `p` itself.

    Skips content of nested textbox paragraphs (they are walked as their own story) and the
    VML fallback copy of a textbox (mc:Fallback duplicates mc:Choice).
    """
    for el in p.iter(tag):
        if el is p:
            continue
        if nearest_paragraph(el) is p and not has_ancestor(el, {FALLBACK}, p):
            yield el
