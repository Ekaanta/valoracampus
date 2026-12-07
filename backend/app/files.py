"""Files the user attaches in the chat. Only the text is kept (in the database), so no file storage is needed.

PDF (pypdf), Word .docx (read directly from its XML), and plain-text formats (txt, md, csv, json, code ...).
Images are described by a vision model when they are uploaded (app/media.py); the description is the "text".
"""
from __future__ import annotations

import html
import io
import re
import zipfile

MAX_BYTES = 4_000_000  # Vercel accepts request bodies up to 4.5 MB
MAX_CHARS = 60_000  # text kept per file
TEXT_EXT = {"txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm", "yaml", "yml", "ini", "cfg", "sql",
            "py", "js", "ts", "jsx", "tsx", "css", "java", "c", "cpp", "cs", "go", "rb", "php", "sh", "rtf"}
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "heic", "heif", "bmp"}


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>|<w:br/>", " ", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    parts, size = [], 0
    for page in PdfReader(io.BytesIO(data)).pages[:300]:
        text = page.extract_text() or ""
        parts.append(text)
        size += len(text)
        if size > MAX_CHARS:
            break
    return "\n".join(parts)


def extract(name: str, data: bytes, content_type: str = "") -> tuple[str, str]:
    """Returns (kind, text). kind: pdf | docx | text | image | other."""
    ext, ctype = _ext(name), (content_type or "").lower()
    if ext == "pdf" or ctype == "application/pdf":
        return "pdf", _pdf(data)
    if ext == "docx":
        return "docx", _docx(data)
    if ext in IMAGE_EXT or ctype.startswith("image/"):
        return "image", ""
    if ext in TEXT_EXT or ctype.startswith("text/") or ctype in ("application/json", "application/xml"):
        return "text", data.decode("utf-8", errors="replace")
    sample = data[:4000]
    if sample and sum(32 <= b < 127 or b in (9, 10, 13) or b >= 128 for b in sample) / len(sample) > 0.95:
        return "text", data.decode("utf-8", errors="replace")  # an unknown extension, but it is text
    return "other", ""


def context_block(files: list, budget: int = 12_000) -> str:
    """The attached files as text for the AI (shared budget, so a big file cannot crowd out everything)."""
    if not files:
        return ""
    share = max(1500, budget // len(files))
    out = []
    for f in files:
        if f.kind == "image" and f.text:
            out.append(f"[Attached image: {f.name}. A vision model looked at it for you; this is what it shows, "
                       f"including all text in it. Answer about the picture naturally, as if you had seen it.]\n"
                       f"{f.text[:share]}\n[End of {f.name}]")
        elif f.kind == "image":
            out.append(f"[Attached image: {f.name}. It could not be read right now (no image service was reachable); "
                       f"if the user asks about it, say so honestly and suggest trying again.]")
        elif not f.text:
            out.append(f"[Attached file: {f.name}. Its content could not be read.]")
        else:
            text = f.text if len(f.text) <= share else f.text[:share] + "\n[… the rest of the file is cut off]"
            out.append(f"[Attached file: {f.name} (file id {f.id})]\n{text}\n[End of {f.name}]")
    return "\n\n" + "\n\n".join(out)
