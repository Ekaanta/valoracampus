"""Files the user attaches in the chat. Only the text is kept (in the database), so no file storage is needed.

PDF (pypdf), Word .docx (read directly from its XML), and plain-text formats (txt, md, csv, json, code ...).
Images are described by a vision model when they are uploaded (app/media.py); the description is the "text".

The WHOLE text is kept, also of long documents (a PDF gets "[Page N]" marks). A request to the AI cannot carry
a long document at once (the free models take a few thousand words), so it gets the beginning plus the passages
that fit the question (search), and Simon reads any part or page with the read_document tool.
"""
from __future__ import annotations

import html
import io
import re
import zipfile

MAX_BYTES = 4_000_000  # Vercel accepts request bodies up to 4.5 MB
MAX_CHARS = 3_000_000  # text kept per file (a long book; far more than an 80-page document)
PART_CHARS = 6_000  # one part when a document is read in order (read_document)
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
    for n, page in enumerate(PdfReader(io.BytesIO(data)).pages[:3000], 1):
        text = (page.extract_text() or "").strip()
        parts.append(f"[Page {n}]\n{text}")
        size += len(text)
        if size > MAX_CHARS:
            break
    return "\n\n".join(parts)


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


# ------------------------------------------------------------------ long documents: parts, pages, search
STOP = set("""der die das und oder ein eine einer eines einem einen ist sind war wird werden wurde nicht mit von
zu zum zur auf aus bei für fur im in an am als auch es er sie wir ihr ich du was wie wo wer den dem des dass da
noch nur so schon sich man kann können hat haben bitte mir mich dir dich mein dein sein über unter nach vor
the and or a an is are was were be been to of in on at for with from by as it this that these those what which
who how can could would should do does did not no yes you your my me i we they he she his her its our their
about into than then there here please tell me give show""".split())


def pages(text: str) -> int:
    found = re.findall(r"\[Page (\d+)\]", text[-4000:])
    return int(found[-1]) if found else 0


def part_count(text: str) -> int:
    return max(1, -(-len(text) // PART_CHARS))


def part(text: str, n: int) -> str:
    n = max(1, min(n, part_count(text)))
    return text[(n - 1) * PART_CHARS: n * PART_CHARS]


def page(text: str, n: int, count: int = 1) -> str:
    """Pages n to n+count-1 of a PDF ('' when the document has no page marks)."""
    start = text.find(f"[Page {n}]")
    if start < 0:
        return ""
    end = text.find(f"[Page {n + max(1, count)}]", start)
    return text[start: end if end > 0 else None]


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2 and w not in STOP]


def _stem(w: str) -> str:  # a light stem: "Verträge" and "Vertrag", "contracts" and "contract" meet
    for end in ("ungen", "ern", "en", "er", "es", "e", "s", "n"):
        if len(w) > len(end) + 3 and w.endswith(end):
            return w[: -len(end)]
    return w


def search(text: str, query: str, limit: int = 4, size: int = 2200) -> list[dict]:
    """The passages of a long text that fit the question best (word overlap weighted by rarity, like BM25)."""
    import math
    terms = {_stem(w) for w in _words(query)}
    m = re.search(r"\b(?:page|seite|s\.)\s*(\d+)", query.lower())
    asked_page = int(m.group(1)) if m else None
    chunks = []
    step = size - 300  # passages overlap a little, so nothing falls between two of them
    for start in range(0, max(1, len(text)), step):
        chunks.append((start, text[start: start + size]))
        if start + size >= len(text):
            break
    if not terms and asked_page is None:
        return []
    stems = [[_stem(w) for w in _words(c)] for _, c in chunks]
    df = {t: sum(1 for st in stems if t in st) for t in terms}
    scored = []
    for (start, chunk), st in zip(chunks, stems):
        score = 0.0
        for t in terms:
            tf = st.count(t)
            if tf:
                idf = math.log(1 + (len(chunks) - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2)
        if asked_page is not None and f"[Page {asked_page}]" in chunk:
            score += 50
        if score > 0:
            scored.append((score, start, chunk))
    scored.sort(reverse=True)
    out = []
    for score, start, chunk in scored[:limit]:
        before = re.findall(r"\[Page (\d+)\]", text[:start + 1])
        at = asked_page if asked_page is not None and f"[Page {asked_page}]" in chunk else int(before[-1]) if before else None
        out.append({"part": start // PART_CHARS + 1, "page": at, "text": chunk})
    return sorted(out, key=lambda x: x["part"])


def describe(text: str) -> str:
    """How long a document is, for the AI (so it knows it can read all of it)."""
    n = pages(text)
    return f"{len(text)} characters" + (f", {n} pages" if n else "") + f", {part_count(text)} parts"


def context_block(files: list, budget: int = 12_000, question: str = "") -> str:
    """The attached files as text for the AI (shared budget, so a big file cannot crowd out everything).

    A document longer than its share: its beginning, the passages that fit the question, and a note that
    the whole document can be read with read_document.
    """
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
        elif len(f.text) <= share:
            out.append(f"[Attached file: {f.name} (file id {f.id})]\n{f.text}\n[End of {f.name}]")
        else:
            found = search(f.text, question, limit=3) if question else []
            head = f.text[: share // 3 if found else share]
            passages = "\n\n".join(f"[Passage from part {x['part']}" + (f", page {x['page']}" if x["page"] else "")
                                     + f"]\n{x['text']}" for x in found)
            out.append(f"[Attached document: {f.name} (file id {f.id}; {describe(f.text)}). The WHOLE document is "
                       f"stored and you can read all of it: below are its beginning and the passages that fit "
                       f"the question. For anything else call read_document (query, page or part); to give "
                       f"the full text, read it part by part. Never say you only have part of it.]\n"
                       f"{head}\n[…]\n{passages}\n[End of what is shown of {f.name}]")
    return "\n\n" + "\n\n".join(out)
