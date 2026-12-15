"""Is a run invisible to the reader? Effective run properties, resolved through the styles.

Order of precedence (first one that sets a property wins): the run's own w:rPr, its character
style and that style's basedOn chain, the paragraph style (or the default paragraph style)
and its chain, then w:docDefaults. This is the order Word uses for the properties we read;
toggle-property XOR between style levels is not modelled (rare, and errs towards "visible").
"""
from __future__ import annotations

from .ns import TC, is_on, val, w

TINY_HALF_POINTS = 4          # <= 2pt is unreadable: treat as hidden
_WHITE = {"FFFFFF", "WHITE"}
_NO_FILL = {None, "", "auto", "FFFFFF", "ffffff"}


class StyleResolver:
    def __init__(self, styles_el):
        self.by_id: dict[str, object] = {}
        self.default_paragraph: str | None = None
        self.doc_rpr = None
        if styles_el is None:
            return
        for s in styles_el.iterfind(w("style")):
            sid = s.get(w("styleId"))
            self.by_id[sid] = s
            if s.get(w("type")) == "paragraph" and is_on_attr(s.get(w("default"))):
                self.default_paragraph = sid
        self.doc_rpr = styles_el.find(f"{w('docDefaults')}/{w('rPrDefault')}/{w('rPr')}")

    def _style_rprs(self, style_id: str | None):
        seen = set()
        while style_id and style_id not in seen and style_id in self.by_id:
            seen.add(style_id)
            s = self.by_id[style_id]
            rpr = s.find(w("rPr"))
            if rpr is not None:
                yield rpr
            style_id = val(s.find(w("basedOn")))

    def rpr_chain(self, run, p) -> list:
        chain = []
        rpr = run.find(w("rPr"))
        if rpr is not None:
            chain.append(rpr)
            chain.extend(self._style_rprs(val(rpr.find(w("rStyle")))))
        ppr = p.find(w("pPr")) if p is not None else None
        pstyle = val(ppr.find(w("pStyle"))) if ppr is not None else None
        chain.extend(self._style_rprs(pstyle or self.default_paragraph))
        if self.doc_rpr is not None:
            chain.append(self.doc_rpr)
        return chain


def is_on_attr(v: str | None) -> bool:
    return v is not None and v.lower() in {"1", "true", "on"}


def _first(chain, tag: str):
    for rpr in chain:
        el = rpr.find(w(tag))
        if el is not None:
            return el
    return None


def _background_filled(run, p, chain) -> bool:
    """White text on a coloured highlight / run, paragraph or cell shading is readable."""
    hl = _first(chain, "highlight")
    if hl is not None and (val(hl) or "none").lower() not in {"none", "white"}:
        return True
    shd = _first(chain, "shd")
    if shd is not None and shd.get(w("fill")) not in _NO_FILL:
        return True
    ppr = p.find(w("pPr")) if p is not None else None
    if ppr is not None and ppr.find(w("shd")) is not None and ppr.find(w("shd")).get(w("fill")) not in _NO_FILL:
        return True
    a = p.getparent() if p is not None else None
    while a is not None:
        if a.tag == TC:
            tcpr = a.find(w("tcPr"))
            shd = tcpr.find(w("shd")) if tcpr is not None else None
            if shd is not None and shd.get(w("fill")) not in _NO_FILL:
                return True
            break
        a = a.getparent()
    return False


def hidden_reason(run, p, styles: StyleResolver, page_is_white: bool = True) -> str | None:
    """'vanish_property' | 'tiny_font' | 'white_text' | None."""
    chain = styles.rpr_chain(run, p)
    if is_on(_first(chain, "vanish")) or is_on(_first(chain, "specVanish")):
        return "vanish_property"
    complex_script = is_on(_first(chain, "rtl")) or is_on(_first(chain, "cs"))
    size = _first(chain, "szCs" if complex_script else "sz")
    if size is None:
        size = _first(chain, "sz")
    try:
        if size is not None and int(val(size)) <= TINY_HALF_POINTS:
            return "tiny_font"
    except (TypeError, ValueError):
        pass
    color = _first(chain, "color")
    if (page_is_white and color is not None and (val(color) or "").upper() in _WHITE
            and not _background_filled(run, p, chain)):
        return "white_text"
    return None
