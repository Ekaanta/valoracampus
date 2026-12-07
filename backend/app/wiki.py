"""The knowledge wiki ("LLM Wiki", after Andrej Karpathy's idea).

Instead of searching raw documents again for every question, Simon builds a persistent wiki of
interlinked Markdown pages and keeps it up to date, so knowledge compounds over time. Three layers:

1. Sources  - files the user attached, conversations, web pages. Never changed.
2. The wiki - pages (topics, people, concepts, comparisons, answers) Simon writes and maintains.
3. Schema   - the instructions that say how Simon organises the wiki (editable by the user).

Operations: ingest (a source becomes or updates pages), query (search/read pages, also as a chat tool),
lint (find broken links, orphans, contradictions, outdated facts, missing connections).
Valuable answers from chats can be filed into the wiki as well.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import timedelta

from sqlalchemy import delete, or_, select

from . import store
from .db import Attachment, SessionLocal, WikiPage, log_activity, utcnow

KINDS = ("topic", "entity", "concept", "comparison", "answer")
MAX_BODY = 12_000  # characters per page
SOURCE_CHARS = 14_000  # characters of a source read in one ingest call
SCHEMA_KEY = "_wiki_schema_{uid}"

DEFAULT_SCHEMA = """How the wiki is organised:
- One page per topic, person, organisation, product, place or concept. Before creating a page, check the
  index: if a page on the subject exists, update that page instead of making a second one.
- Title: short and specific (2-6 words). Summary: one sentence that says what the page is about.
- Body in Markdown: a short overview paragraph first, then "## " sections with the key facts, figures,
  dates, definitions and open questions. Bullet points over long prose.
- Link related pages with [[Page title]] wherever another page is mentioned.
- Every fact comes from a source. Keep numbers and quotes exact. Never invent anything.
- When new information contradicts a page, keep both and mark it: "Contradiction: ... (source A vs. source B)".
- Mark facts that can go out of date with "(as of <month year>)".
- Comparisons get their own page (kind "comparison"); valuable answers from chats get kind "answer"."""

SYNTH_SYSTEM = """You maintain a personal knowledge wiki of interlinked Markdown pages for an AI assistant (an "LLM Wiki").
You read a new source and integrate what is worth keeping into the wiki: update existing pages (merge, do not
duplicate) and create new pages where needed. Follow the schema of the wiki exactly.

Schema of the wiki:
{schema}

Write all pages in {lang}. Answer ONLY with JSON in exactly this shape (at most 6 pages):
{{"pages": [{{"title": "...", "summary": "one sentence", "kind": "topic|entity|concept|comparison|answer",
  "body": "Markdown with [[links]]", "links": ["Other page title", ...]}}]}}
For a page that already exists, use its exact title and give the complete new body (old content merged with the new).
If the source holds nothing worth keeping, answer {{"pages": []}}."""

SYNTH_PROMPT = """Index of the wiki (title - summary):
{index}

{existing}

New source ({source_name}):
{source}

JSON:"""

LINT_SYSTEM = """You check a personal knowledge wiki for problems. Look for: contradictions between pages,
information that is probably out of date, important missing connections between pages (pages that should
link to each other), and pages that are too thin to be useful. Write each note in {lang}, one short sentence.
Answer ONLY with JSON: {{"issues": [{{"page": "exact page title", "type": "contradiction|outdated|missing_link|thin",
"note": "..."}}]}} (at most 12 issues; {{"issues": []}} when the wiki is fine)."""


# ---------------------------------------------------------------------------- helpers
def slugify(title: str) -> str:
    t = unicodedata.normalize("NFKD", title.lower().replace("ß", "ss"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:120] or "page"


def link_titles(body: str) -> list[str]:
    return [m.strip() for m in re.findall(r"\[\[([^\[\]|]{1,120})(?:\|[^\[\]]*)?\]\]", body or "")]


def _parse_json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}


def public(p: WikiPage, full: bool = False) -> dict:
    out = {"id": p.id, "slug": p.slug, "title": p.title, "summary": p.summary, "kind": p.kind,
           "links": p.links or [], "sources": p.sources or [], "updated_at": p.updated_at, "created_at": p.created_at,
           "size": len(p.body or "")}
    if full:
        out["body"] = p.body
    return out


# ---------------------------------------------------------------------------- schema
def get_schema(user_id: int | None) -> str:
    return store._read(SCHEMA_KEY.format(uid=user_id), None) or DEFAULT_SCHEMA


def set_schema(user_id: int | None, text: str) -> str:
    text = (text or "").strip()[:6000]
    store._write(SCHEMA_KEY.format(uid=user_id), text or None)
    return get_schema(user_id)


# ---------------------------------------------------------------------------- pages
def pages(user_id: int | None) -> list[WikiPage]:
    with SessionLocal() as s:
        return list(s.scalars(select(WikiPage).where(WikiPage.user_id == user_id).order_by(WikiPage.updated_at.desc())))


def get(user_id: int | None, ref: int | str) -> WikiPage | None:
    with SessionLocal() as s:
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            p = s.get(WikiPage, int(ref))
            return p if p and p.user_id == user_id else None
        return s.scalars(select(WikiPage).where(WikiPage.user_id == user_id, WikiPage.slug == slugify(str(ref)))).first()


def index_block(user_id: int | None, budget: int = 1600) -> str:
    """Page titles and summaries for the system prompt (the most recently changed first)."""
    lines, size = [], 0
    for p in pages(user_id):
        line = f"- {p.title}: {p.summary}"[:220]
        if size + len(line) > budget:
            lines.append(f"- … and more (use wiki search)")
            break
        lines.append(line)
        size += len(line)
    return "\n".join(lines)


def write(user_id: int | None, title: str, body: str, summary: str = "", kind: str = "topic",
          links: list | None = None, sources: list | None = None, page_id: int | None = None) -> WikiPage:
    """Creates a page or updates the page with the same title (or page_id). Sources are added, never dropped."""
    title = " ".join((title or "").split())[:200] or "Untitled"
    body = (body or "").strip()[:MAX_BODY]
    slug = slugify(title)
    found = set(link_titles(body)) | {str(x) for x in (links or []) if x}
    link_slugs = sorted({slugify(x) for x in found} - {slug})
    with SessionLocal() as s:
        p = s.get(WikiPage, page_id) if page_id else None
        if p and p.user_id != user_id:
            p = None
        if p is None:
            p = s.scalars(select(WikiPage).where(WikiPage.user_id == user_id, WikiPage.slug == slug)).first()
        if p is None:
            p = WikiPage(user_id=user_id, slug=slug, title=title, sources=[])
            s.add(p)
        p.title, p.slug, p.body = title, slug, body
        p.summary = " ".join((summary or "").split())[:400] or p.summary or ""
        p.kind = kind if kind in KINDS else (p.kind or "topic")
        p.links = link_slugs
        have = list(p.sources or [])
        for src in sources or []:
            if src and src not in have:
                have.append(src)
        p.sources = have[-30:]
        p.updated_at = utcnow()
        s.commit()
        return p


def remove(user_id: int | None, page_id: int) -> bool:
    with SessionLocal() as s:
        gone = s.execute(delete(WikiPage).where(WikiPage.id == page_id, WikiPage.user_id == user_id)).rowcount > 0
        s.commit()
        return gone


def search(user_id: int | None, query: str, limit: int = 6) -> list[dict]:
    words = [w for w in re.findall(r"\w+", (query or "").lower()) if len(w) > 2][:8] or [(query or "").lower()]
    with SessionLocal() as s:
        rows = s.scalars(select(WikiPage).where(WikiPage.user_id == user_id, or_(
            *[WikiPage.title.ilike(f"%{w}%") for w in words], *[WikiPage.summary.ilike(f"%{w}%") for w in words],
            *[WikiPage.body.ilike(f"%{w}%") for w in words]))).all()

    def score(p: WikiPage) -> int:
        t, sm, b = p.title.lower(), (p.summary or "").lower(), (p.body or "").lower()
        return sum(5 * (w in t) + 2 * (w in sm) + min(3, b.count(w)) for w in words)
    rows = sorted(rows, key=score, reverse=True)[:limit]
    return [{"title": p.title, "summary": p.summary, "kind": p.kind,
             "excerpt": (p.body or "")[:700] + (" …" if len(p.body or "") > 700 else "")} for p in rows]


# ---------------------------------------------------------------------------- ingest
def _lang_name(lang: str) -> str:
    return "German" if lang == "de" else "English"


def integrate(user_id: int | None, source_text: str, source: dict, lang: str = "de") -> list[str]:
    """One LLM call: the source becomes new pages or updates existing ones. Returns the page titles written."""
    from .llm import router  # local import avoids a cycle

    source_text = (source_text or "").strip()
    if not source_text:
        return []
    all_pages = pages(user_id)
    index = "\n".join(f"- {p.title}: {p.summary}" for p in all_pages[:120]) or "(the wiki is still empty)"
    # the pages the source probably touches are sent in full, so the model can merge instead of overwrite
    words = {w for w in re.findall(r"\w{4,}", source_text.lower()[:6000])}
    related = [p for p in all_pages if p.title.lower() in source_text.lower()
               or len(words & set(re.findall(r"\w{4,}", p.title.lower()))) >= 1][:3]
    existing = "\n\n".join(f"Existing page \"{p.title}\":\n{p.body[:3000]}" for p in related)
    prompt = SYNTH_PROMPT.format(index=index, existing=existing, source_name=source.get("name", "source"),
                                 source=source_text[:SOURCE_CHARS])
    system = SYNTH_SYSTEM.format(schema=get_schema(user_id), lang=_lang_name(lang))
    resp, _ = router.complete(messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                              temperature=0.2, max_tokens=4000)
    data = _parse_json(resp.choices[0].message.content or "")
    written = []
    for pg in (data.get("pages") or [])[:6]:
        if not isinstance(pg, dict) or not str(pg.get("title", "")).strip() or not str(pg.get("body", "")).strip():
            continue
        p = write(user_id, str(pg["title"]), str(pg["body"]), str(pg.get("summary", "")), str(pg.get("kind", "topic")),
                  [str(x) for x in pg.get("links") or [] if isinstance(x, str)], [source])
        written.append(p.title)
    if written:
        log_activity("wiki", f"Wiki: {len(written)} page(s) from {source.get('name', 'a source')}",
                     {"pages": written, "source": source}, user_id=user_id)
    return written


def ingest_file(user_id: int | None, file_id: int, lang: str = "de") -> dict:
    with SessionLocal() as s:
        f = s.get(Attachment, file_id)
        if not f or f.user_id != user_id:
            return {"error": "There is no such file."}
        name, text = f.name, f.text or ""
    if not text.strip():
        return {"error": "This file has no readable text."}
    titles = integrate(user_id, text, {"type": "file", "id": file_id, "name": name}, lang)
    return {"pages": titles, "source": name, "truncated": len(text) > SOURCE_CHARS}


def file_answer(user_id: int | None, question: str, answer: str, conversation_id: int | None, lang: str = "de") -> dict:
    text = f"Question of the user:\n{question.strip()}\n\nAnswer of the assistant:\n{answer.strip()}"
    titles = integrate(user_id, text, {"type": "chat", "id": conversation_id, "name": question.strip()[:80]}, lang)
    return {"pages": titles}


# ---------------------------------------------------------------------------- lint
def lint(user_id: int | None, lang: str = "de", deep: bool = True) -> dict:
    """Broken links, orphans and stale pages are found directly; contradictions and gaps by one LLM call."""
    rows = pages(user_id)
    by_slug = {p.slug: p for p in rows}
    inbound: dict[str, int] = {p.slug: 0 for p in rows}
    issues = []
    for p in rows:
        for target in p.links or []:
            if target in by_slug:
                inbound[target] += 1
            else:
                issues.append({"page": p.title, "page_id": p.id, "type": "broken_link",
                               "note": target.replace("-", " ")})
    if len(rows) > 2:
        for p in rows:
            if not inbound[p.slug] and not (p.links or []):
                issues.append({"page": p.title, "page_id": p.id, "type": "orphan", "note": ""})
    old = utcnow() - timedelta(days=180)
    for p in rows:
        updated = p.updated_at if p.updated_at.tzinfo else p.updated_at.replace(tzinfo=old.tzinfo)
        if updated < old:
            issues.append({"page": p.title, "page_id": p.id, "type": "stale", "note": ""})
    checked_by_ai = False
    if deep and len(rows) >= 2:
        from .llm import router
        listing, size = [], 0
        for p in rows:
            part = f"## {p.title}\n{p.summary}\n{(p.body or '')[:700]}"
            if size + len(part) > 11_000:
                break
            listing.append(part)
            size += len(part)
        try:
            resp, _ = router.complete(light=True, temperature=0, max_tokens=1500, messages=[
                {"role": "system", "content": LINT_SYSTEM.format(lang=_lang_name(lang))},
                {"role": "user", "content": "\n\n".join(listing) + "\n\nJSON:"}])
            titles = {p.title.lower(): p for p in rows}
            for it in (_parse_json(resp.choices[0].message.content or "").get("issues") or [])[:12]:
                if not isinstance(it, dict):
                    continue
                kind = it.get("type") if it.get("type") in ("contradiction", "outdated", "missing_link", "thin") else "thin"
                p = titles.get(str(it.get("page", "")).lower())
                issues.append({"page": p.title if p else str(it.get("page", ""))[:120], "page_id": p.id if p else None,
                               "type": kind, "note": str(it.get("note", ""))[:300]})
            checked_by_ai = True
        except Exception:
            pass  # the direct checks still count
    log_activity("wiki", f"Wiki checked: {len(issues)} note(s)", None, user_id=user_id)
    return {"issues": issues, "pages": len(rows), "checked_by_ai": checked_by_ai}


def stats(user_id: int | None) -> dict:
    rows = pages(user_id)
    with SessionLocal() as s:
        files = s.scalars(select(Attachment.id).where(Attachment.user_id == user_id)).all()
    used = {(src.get("type"), src.get("id")) for p in rows for src in (p.sources or []) if isinstance(src, dict)}
    return {"pages": len(rows), "links": sum(len(p.links or []) for p in rows), "files": len(files),
            "sources_used": len(used), "ingested_files": sorted(i for (t, i) in used if t == "file" and i is not None)}
