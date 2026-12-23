"""Report the places of a .docx that hold text but never become a Segment.

The walk reads paragraphs, tables, notes, comments and the main properties. Word can keep text in
many other places (charts, SmartArt, equations, custom properties, the author of a tracked change).
We do not edit them, so each one is reported as uncovered: coverage becomes "partial" and the
employee sees the approval window instead of the file being released as fully scanned.

Package parts work by exclusion: a part is fine only if it is known to be read, or known to hold
no document text. A part nobody thought of is therefore reported, not silently accepted.
"""
from __future__ import annotations

from lxml import etree

from agentguard_contracts import FileType, Location, UncoveredPart

from .ns import W_NS, val, w

_WML = "application/vnd.openxmlformats-officedocument.wordprocessingml."
_READ = {_WML + n + "+xml" for n in ("document.main", "header", "footer", "footnotes", "endnotes", "comments")} | {
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.extended-properties+xml",
}
_NO_TEXT = {_WML + n + "+xml" for n in ("styles", "fontTable", "numbering", "webSettings", "settings",
                                        "commentsExtended", "commentsIds", "commentsExtensible")} | {
    "application/vnd.ms-word.stylesWithEffects+xml",
    "application/vnd.openxmlformats-officedocument.theme+xml",
    "application/vnd.openxmlformats-officedocument.themeOverride+xml",
    "application/vnd.openxmlformats-officedocument.customXmlProperties+xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.printerSettings",
    "application/vnd.openxmlformats-officedocument.obfuscatedFont",
    "application/vnd.ms-office.chartstyle+xml",
    "application/vnd.ms-office.chartcolorstyle+xml",
    "application/vnd.ms-office.classificationlabels+xml",              # sensitivity label: ids only
}
# customXml that Word and SharePoint add by themselves: definitions, not values
_BOILERPLATE = {"http://schemas.microsoft.com/office/2006/metadata/contentType",
                "http://schemas.microsoft.com/sharepoint/v3/contenttype/forms"}
_BIBLIOGRAPHY = "http://schemas.openxmlformats.org/officeDocument/2006/bibliography"
_XSI = "http://www.w3.org/2001/XMLSchema-instance"
_M_T = "{http://schemas.openxmlformats.org/officeDocument/2006/math}t"
_DOC_PR = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}docPr"


def _part_holds_text(part) -> bool:
    ct = part.content_type
    if ct in _READ or ct in _NO_TEXT or ct.startswith("image/"):       # pictures: reported per paragraph
        return False
    try:
        root = part.element if hasattr(part, "element") else etree.fromstring(part.blob)
    except (etree.XMLSyntaxError, ValueError):
        return True                                                    # html, rtf, xlsx, macros...
    namespace = etree.QName(root).namespace
    if namespace in _BOILERPLATE:
        return False
    if any(t.strip() for t in root.itertext()):
        return True
    if namespace == _BIBLIOGRAPHY:                   # Word adds an empty one to most files
        return False
    return any(v.strip() for el in root.iter(etree.Element) for k, v in el.attrib.items()
               if etree.QName(k).namespace != _XSI)                    # xsi:nil="true"


def _story_holds_text(root) -> bool:
    """Text inside a story that is not in a w:r the walk reads."""
    for el in root.iter(etree.Element):
        if el.tag == _M_T and (el.text or "").strip():
            return True                                                # equation
        if el.tag == _DOC_PR and (el.get("descr") or el.get("title")):
            return True                                                # alt text
        if el.tag == w("alias") and val(el):
            return True                                                # name of a content control
        if (el.get(w("author")) or "").strip():
            return True                                                # who made a tracked change
    return False


def report(doc, walk) -> None:
    from .walker import RT_ENDNOTES, RT_FOOTER, RT_FOOTNOTES, RT_HEADER, _related, xml_root

    def add(part: str) -> None:
        walk.uncovered.append(UncoveredPart(location=Location(file_type=FileType.DOCX, part=part),
                                            reason="unsupported_part"))

    main = doc.part
    if _story_holds_text(doc.element):
        add("body")
    for reltype, name in ((RT_HEADER, "header"), (RT_FOOTER, "footer"),
                          (RT_FOOTNOTES, "footnote"), (RT_ENDNOTES, "footnote")):
        if any(_story_holds_text(xml_root(p, walk)) for p in _related(main, reltype)):
            add(name)
    if main.settings.element.find(f"{{{W_NS}}}docVars") is not None:
        add("metadata")
    if any(_part_holds_text(p) for p in main.package.iter_parts()):
        add("metadata")
