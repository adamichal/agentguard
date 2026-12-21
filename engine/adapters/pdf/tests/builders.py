"""Small PDFs for the tests, drawn with PyMuPDF."""
from __future__ import annotations

from pathlib import Path

import pymupdf


def hebrew_line(page: pymupdf.Page, y: float, text: str, size: float = 11) -> None:
    """A right-to-left line laid out the way a word processor draws it (glyphs in visual order)."""
    page.insert_htmlbox(pymupdf.Rect(72, y, 523, y + size * 2),
                        f'<p dir="rtl" style="margin:0;font-size:{size}pt;text-align:right">{text}</p>')


def save(doc: pymupdf.Document, path: Path, **kw) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path), **kw)
    doc.close()
    return path


def hidden_tricks(path: Path) -> Path:
    """Visible text plus every kind of hidden text we detect, one per line."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 72), "Visible line")
    p.insert_text((72, 100), "white secret", color=(1, 1, 1))
    p.insert_text((72, 130), "tiny secret", fontsize=1)
    p.insert_text((72, 160), "invisible secret", render_mode=3)
    p.insert_text((72, 190), "covered secret")
    p.draw_rect(pymupdf.Rect(70, 178, 200, 195), color=(0, 0, 0), fill=(0, 0, 0))
    p.draw_rect(pymupdf.Rect(70, 205, 200, 225), color=None, fill=(0, 0, 0))
    p.insert_text((72, 220), "white on black", color=(1, 1, 1))
    p.insert_text((700, 250), "offpage secret")
    return save(doc, path)


def annotated(path: Path) -> Path:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 72), "Body text")
    a = p.add_text_annot((300, 72), "Check with Israel Israeli")
    a.set_info(title="Dana Levi")
    a.update()
    doc.set_metadata({"author": "Dana Levi", "title": "Lease Israel Israeli"})
    doc.set_toc([[1, "Israel Israeli appendix", 1]])
    return save(doc, path)


def with_image(path: Path, ocr_text: str | None = None) -> Path:
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((72, 72), "Caption")
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), 0)
    pix.clear_with(200)
    p.insert_image(pymupdf.Rect(72, 100, 272, 300), pixmap=pix)
    if ocr_text:
        p.insert_text((80, 150), ocr_text, render_mode=3)
    return save(doc, path)
