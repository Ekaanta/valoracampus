"""Files Simon creates for the user to download: PDF, Word (.docx), text, Markdown, CSV, HTML and JSON.

The AI writes the content in a simple Markdown style (# heading, ## subheading, - bullet, 1. numbered,
**bold**, blank line between paragraphs); PDF and Word turn that into real formatting. Nothing here needs
a paid service: Word files are written directly (a .docx is a zip of XML), PDFs with the small fpdf2 library.
"""
from __future__ import annotations

import html
import io
import re
import unicodedata
import zipfile

FORMATS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "json": "application/json",
}


def safe_name(name: str, fmt: str) -> str:
    """A file name that works everywhere (no slashes or odd characters), with the right extension."""
    base = re.sub(r"\.(pdf|docx|txt|md|csv|html|json)$", "", (name or "").strip(), flags=re.I)
    base = re.sub(r'[\\/:*?"<>|\x00-\x1f\s]+', " ", base).strip(" .")[:80] or "Simon"
    return f"{base}.{fmt}"


def _blocks(text: str) -> list[tuple[str, str]]:
    """(kind, text) per line: h1, h2, h3, bullet, number, para, blank."""
    out = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            out.append(("blank", ""))
        elif m := re.match(r"^(#{1,3})\s+(.*)", line):
            out.append((f"h{len(m.group(1))}", m.group(2).strip()))
        elif m := re.match(r"^\s*[-*•]\s+(.*)", line):
            out.append(("bullet", m.group(1)))
        elif m := re.match(r"^\s*(\d+)[.)]\s+(.*)", line):
            out.append(("number", f"{m.group(1)}. {m.group(2)}"))
        else:
            out.append(("para", line.strip()))
    return out


def _runs(text: str) -> list[tuple[str, bool]]:
    """Text split into (piece, bold) by **bold** marks."""
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    return [(p[2:-2], True) if p.startswith("**") and p.endswith("**") else (p, False) for p in parts if p]


# ------------------------------------------------------------------------------------------ Word
def _docx(text: str, title: str) -> bytes:
    def run(t: str, bold: bool = False, size: int | None = None) -> str:
        props = ("<w:b/>" if bold else "") + (f'<w:sz w:val="{size}"/>' if size else "")
        return (f"<w:r>{f'<w:rPr>{props}</w:rPr>' if props else ''}"
                f'<w:t xml:space="preserve">{html.escape(t, quote=False)}</w:t></w:r>')

    body = []
    for kind, line in _blocks(text):
        if kind == "blank":
            continue
        if kind in ("h1", "h2", "h3"):
            size = {"h1": 36, "h2": 30, "h3": 26}[kind]
            body.append(f'<w:p><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>{run(line.replace("**", ""), True, size)}</w:p>')
            continue
        indent = '<w:ind w:left="360" w:hanging="240"/>' if kind in ("bullet", "number") else ""
        prefix = run("• ") if kind == "bullet" else ""
        runs = "".join(run(t, b) for t, b in _runs(line))
        body.append(f'<w:p><w:pPr>{indent}<w:spacing w:after="120"/></w:pPr>{prefix}{runs}</w:p>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(body) +
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
           '<w:pgMar w:top="1417" w:right="1417" w:bottom="1134" w:left="1417" w:header="708" w:footer="708" w:gutter="0"/>'
           '</w:sectPr></w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults>'
              '<w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>'
              '<w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
            '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
            '</Relationships>',
        "word/_rels/document.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>',
        "docProps/core.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f'<dc:title>{html.escape(title)}</dc:title><dc:creator>Simon</dc:creator></cp:coreProperties>',
        "word/document.xml": doc,
        "word/styles.xml": styles,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------- PDF
def _pdf_text(t: str) -> str:
    """The built-in PDF fonts know Western European characters (Windows-1252); others are simplified."""
    out = []
    for ch in t:
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            plain = unicodedata.normalize("NFKD", ch).encode("cp1252", "ignore").decode("cp1252")
            out.append(plain or "?")
    return "".join(out)


def _pdf(text: str, title: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.core_fonts_encoding = "windows-1252"
    pdf.set_title(_pdf_text(title))
    pdf.set_author("Simon")
    pdf.set_margins(20, 20, 20)
    pdf.set_auto_page_break(True, 18)
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin
    for kind, line in _blocks(text):
        if kind == "blank":
            pdf.ln(3)
            continue
        if kind in ("h1", "h2", "h3"):
            pdf.ln(3)
            pdf.set_font("helvetica", "B", {"h1": 18, "h2": 15, "h3": 13}[kind])
            pdf.multi_cell(width, 8, _pdf_text(line.replace("**", "")))
            pdf.ln(1)
            continue
        pdf.set_font("helvetica", "", 11)
        indent = 6 if kind in ("bullet", "number") else 0
        pdf.set_x(pdf.l_margin + indent)
        line = ("• " + line) if kind == "bullet" else line
        line = line.replace("--", "–").replace("__", "_")  # in markdown mode these would underline / slant
        # **bold** inside a line: fpdf2's markdown mode
        pdf.multi_cell(width - indent, 5.8, _pdf_text(line), markdown=True)
        pdf.ln(1.2)
    return bytes(pdf.output())


def render(content: str, fmt: str, title: str) -> tuple[bytes, str]:
    """(file bytes, mime type)."""
    fmt = fmt if fmt in FORMATS else "txt"
    if fmt == "pdf":
        data = _pdf(content, title)
    elif fmt == "docx":
        data = _docx(content, title)
    elif fmt == "html" and "<html" not in content.lower():
        data = ("<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>" + html.escape(title)
                + "</title></head><body>" + content + "</body></html>").encode("utf-8")
    elif fmt == "csv":
        data = "﻿".encode("utf-8") + content.encode("utf-8")  # Excel reads umlauts correctly with the BOM
    else:
        data = content.encode("utf-8")
    return data, FORMATS[fmt]
