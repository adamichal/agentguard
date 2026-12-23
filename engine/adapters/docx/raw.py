"""Removed values in the raw XML: the places of a .docx the walk does not turn into Segments.

A value the plan took out of the visible text is often stored again elsewhere: the mailto: target
of its hyperlink, a field code, a tracked deletion, the author of a change, a custom property.
scrub() replaces it there too, before saving; residues() then reads the saved file and reports
whatever is still left, so a place scrub() could not handle blocks the file instead of leaking.

Both look at the same places, through _fields(). Purely technical XML (styles, sizes, dates,
page counts) is not looked at: an amount such as "1200" would match a width by chance.
Not covered: files embedded inside the document (an .xlsx behind a chart); coverage reports them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import unquote

import docx
from lxml import etree

from agentguard_contracts import FileType, Location, Residue

from engine.adapters.doccommon.ops import HIDDEN_KEY, _norm, contains_value

from .ns import T, w
from .unread import _NO_TEXT, _WML

MIN_LEN = 3
_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"
_FREE_FORM = {"application/xml", "application/vnd.openxmlformats-officedocument.custom-properties+xml"}
_TEXT_ATTRS = {"author", "userId", "descr", "title", "tooltip", "instr"}
_VAL_OWNERS = {w("alias"), w("tag"), w("docVar")}
_TECHNICAL = {"posOffset", "pctWidth", "pctHeight", "created", "modified", "lastPrinted", "revision",
              "Words", "Pages", "Characters", "CharactersWithSpaces", "Lines", "Paragraphs", "TotalTime",
              "AppVersion", "DocSecurity", "Application"}


# The element's own text node. python-docx overrides .text on w:p and w:r with the joined text.
_NODE_TEXT = etree._Element.text


@dataclass
class _Field:
    """One piece of text that may be stored in several nodes (Word splits it between runs)."""
    get: list[Callable[[], str]]
    set: list[Callable[[str], None]]
    visible: bool = False            # w:t: edited by the walk only

    @property
    def text(self) -> str:
        return "".join(g() for g in self.get)

    def replace(self, pattern: re.Pattern[str], replacement: str) -> bool:
        spans = [m.span() for m in pattern.finditer(self.text)]
        for start, end in reversed(spans):
            pos, first = 0, True
            for get, set_ in zip(self.get, self.set):
                text = get()
                a, b = max(start - pos, 0), min(end - pos, len(text))
                pos += len(text)
                if a < b:
                    set_(text[:a] + (replacement if first else "") + text[b:])
                    first = False
        return bool(spans)


def _pattern(value: str, key: str) -> re.Pattern[str] | None:
    """Any whitespace between words, any letter case; a number does not match inside a longer one,
    and a stripped hidden value only as whole words (as in doccommon.ops.contains_value)."""
    value = _norm(value)
    if len(value) < MIN_LEN:
        return None
    body = r"\s+".join(re.escape(word) for word in value.split(" "))
    if key.startswith(HIDDEN_KEY):
        return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)
    return re.compile((r"(?<!\d)" if value[0].isdigit() else "") + body
                      + (r"(?!\d)" if value[-1].isdigit() else ""), re.IGNORECASE)


def _text_field(els, visible=False) -> _Field:
    return _Field([lambda e=e: _NODE_TEXT.__get__(e) or "" for e in els],
                  [lambda v, e=e: _NODE_TEXT.__set__(e, v) for e in els], visible)


def _attr_field(el, name) -> _Field:
    return _Field([lambda: el.get(name) or ""], [lambda v: el.set(name, v)])


def _paragraph(el):
    a = el.getparent()
    while a is not None and etree.QName(a).localname != "p":
        a = a.getparent()
    return a


def _fields(root, content_type: str) -> Iterator[_Field]:
    groups: dict = {}                              # (paragraph, tag) -> its text nodes, in order
    for el in root.iter(etree.Element):
        name = etree.QName(el).localname
        if (_NODE_TEXT.__get__(el) or "").strip() and name not in _TECHNICAL:
            p = _paragraph(el)
            groups.setdefault((el if p is None else p, el.tag), []).append(el)
        for attr in el.attrib:
            local = etree.QName(attr).localname
            if (local in _TEXT_ATTRS or content_type in _FREE_FORM
                    or (el.tag in _VAL_OWNERS and local in ("val", "name"))):
                yield _attr_field(el, attr)
    for (_, tag), els in groups.items():
        yield _text_field(els, visible=tag == T)


def _roots(package):
    """(part, root, parsed here from a blob?) for every XML part that can hold text."""
    settings = _WML + "settings+xml"
    for part in package.iter_parts():
        if part.content_type in _NO_TEXT and part.content_type != settings:
            continue
        if hasattr(part, "element"):
            yield part, part.element, False
            continue
        try:
            yield part, etree.fromstring(part.blob), True
        except (etree.XMLSyntaxError, ValueError):
            continue                               # not XML: a picture, an embedded file


def _targets(package):
    """External relationships (links) of the package and of every part."""
    for holder in [package, *package.iter_parts()]:
        for rel in holder.rels.values():
            if rel.is_external:
                yield rel


def scrub(package, removed: dict[str, str], new_text: dict[str, str]) -> None:
    """Replace every removed value (key -> value) outside the visible text by new_text[key], or by
    nothing. Longest value first."""
    rules = [(p, new_text.get(k, "")) for k, v in sorted(removed.items(), key=lambda kv: -len(kv[1]))
             if (p := _pattern(v, k))]
    for part, root, from_blob in _roots(package):
        changed = False
        for field in _fields(root, part.content_type):
            if not field.visible:
                for pattern, replacement in rules:
                    changed |= field.replace(pattern, replacement)
        if changed and from_blob:
            part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    for rel in _targets(package):
        if any(p.search(unquote(rel.target_ref)) for p, _ in rules):
            rel._target = "about:blank"            # the link text stays, it just leads nowhere


def residues(path: Path, removed: dict[str, str]) -> list[Residue]:
    """Removed values (key -> value) that the saved file still holds anywhere we can read."""
    package = docx.Document(str(path)).part.package
    texts = [(_norm(f.text), f.visible) for part, root, _ in _roots(package)
             for f in _fields(root, part.content_type)]
    texts += [(_norm(unquote(rel.target_ref)), False) for rel in _targets(package)]
    found = []
    for key, value in removed.items():
        pattern = _pattern(value, key)
        # the visible text is compared exactly, as in doccommon.ops.find_residues
        if pattern and any(contains_value(t, _norm(value), key) if visible else pattern.search(t) for t, visible in texts):
            found.append(Residue(op_id=key, found_in=Location(file_type=FileType.DOCX, part="metadata")))
    return found
