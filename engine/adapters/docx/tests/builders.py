"""Build small .docx files for the tests: python-docx for the common parts, raw XML for the rest."""
from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import docx
from docx.oxml import parse_xml
from docx.shared import Pt, RGBColor

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def run_xml(text: str, rpr: str = "") -> str:
    return f'<w:r {W}><w:rPr>{rpr}</w:rPr><w:t xml:space="preserve">{text}</w:t></w:r>'


def paragraph_xml(inner: str, ppr: str = "") -> str:
    return f'<w:p {W}><w:pPr>{ppr}</w:pPr>{inner}</w:p>'


def add_raw_paragraph(doc, inner: str, ppr: str = ""):
    """Append a paragraph built from raw run XML (no namespace on inner elements needed)."""
    p = parse_xml(f'<w:p {W}><w:pPr>{ppr}</w:pPr>{inner}</w:p>')
    doc.element.body.insert(len(doc.element.body) - 1, p)   # before w:sectPr
    return p


def basic_doc() -> docx.Document:
    """Header, split-run body paragraph, a table with a merged cell, white/tiny/vanish text, footer."""
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "חסוי – משרד כהן"
    d.sections[0].footer.paragraphs[0].text = "עמוד תחתון"
    d.add_paragraph("כותרת")
    p = d.add_paragraph("הסכם בין ")
    r = p.add_run("ישראל "); r.bold = True
    r = p.add_run("ישראלי"); r.italic = True
    p.add_run(", ת\"ז 123456782.")
    d.add_paragraph("")                                     # empty: no segment
    t = d.add_table(rows=2, cols=3)
    a = t.cell(0, 0).merge(t.cell(0, 1))
    a.text = "מוזג"
    t.cell(0, 2).text = "שמאל"
    t.cell(1, 0).text = "שם"
    t.cell(1, 2).text = "050-1234567"
    inner = t.cell(1, 1).add_table(rows=1, cols=1)
    inner.cell(0, 0).text = "פנימי"
    p = d.add_paragraph("גלוי ")
    r = p.add_run("סוד לבן"); r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    p.add_run(" עוד גלוי ")
    r = p.add_run("זעיר"); r.font.size = Pt(1)
    p = d.add_paragraph()
    r = p.add_run("נעלם"); r.font.hidden = True
    d.core_properties.author = "Dana Levi"
    d.core_properties.title = "הסכם – ישראל ישראלי"
    return d


def save(doc, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def add_zip_part(path: Path, name: str, xml: str, content_type: str, reltype: str, rid: str) -> None:
    """Add a part related from word/document.xml (e.g. footnotes) by rewriting the zip."""
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(b"</Types>", (f'<Override PartName="/{name}" ContentType="{content_type}"/>'
                                                  "</Types>").encode())
            elif item.filename == "word/_rels/document.xml.rels":
                data = data.replace(b"</Relationships>", (f'<Relationship Id="{rid}" Type="{reltype}" '
                                                          f'Target="{name.split("/", 1)[1]}"/></Relationships>').encode())
            zout.writestr(item, data)
        zout.writestr(name, xml.encode("utf-8"))
    shutil.move(tmp, path)


FOOTNOTES_XML = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:footnotes {W}>
  <w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>
  <w:footnote w:id="1"><w:p><w:r><w:t>מקור: ישראל ישראלי</w:t></w:r></w:p></w:footnote>
</w:footnotes>"""
FOOTNOTES_CT = "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"
FOOTNOTES_RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"

TEXTBOX_RUN = """<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
  xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
  xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
  xmlns:v="urn:schemas-microsoft-com:vml">
 <mc:AlternateContent>
  <mc:Choice Requires="wps"><w:drawing><wps:wsp><wps:txbx><w:txbxContent>
    <w:p><w:r><w:t>תיבה: ישראל ישראלי</w:t></w:r></w:p>
  </w:txbxContent></wps:txbx></wps:wsp></w:drawing></mc:Choice>
  <mc:Fallback><w:pict><v:shape><v:textbox><w:txbxContent>
    <w:p><w:r><w:t>תיבה: ישראל ישראלי</w:t></w:r></w:p>
  </w:txbxContent></v:textbox></v:shape></w:pict></mc:Fallback>
 </mc:AlternateContent>
</w:r>"""
