"""Long-term personal memory.

After every exchange a small background LLM call extracts durable facts
(name, preferences, projects, decisions ...) and stores them. The most recent
memories are injected into every prompt; older conversations are reachable
through the search_memory tool.
"""
from __future__ import annotations

import json
import re

from sqlalchemy import or_, select

from .db import Conversation, Memory, Message, SessionLocal, log_activity, utcnow

EXTRACT_SYSTEM = """You maintain the long-term memory of a personal AI assistant.
From the USER's message, extract durable facts about the user worth remembering for weeks or months:
name and how they want to be addressed, where they live, preferences, interests, habits, family,
work, ongoing projects, decisions, important dates, recurring activities.
Write each fact as a short sentence starting with "User". Skip small talk, questions about the
world, and facts already stored. Never store actions the assistant prepared, executed or offered
(orders, trades, reminders, searches): those are kept in the activity log, not in memory.
If a fact updates an existing memory, set "replaces" to its id.
Answer ONLY with JSON in exactly this shape.

Example
USER: I'm Anna, please call me Annie. I work as a nurse and I hate mornings.
JSON: {"facts": [{"content": "User's name is Anna; prefers to be called Annie", "category": "profile", "replaces": null}, {"content": "User works as a nurse", "category": "profile", "replaces": null}, {"content": "User dislikes mornings", "category": "preference", "replaces": null}]}

Example
USER: What's the weather tomorrow?
JSON: {"facts": []}

Example
USER: Good morning, SIMON!
JSON: {"facts": []}

Note: SIMON is the assistant's own name, never the user's."""

EXTRACT_PROMPT = """Existing memories (id: content):
{existing}

USER: {user}
ASSISTANT: {assistant}
JSON:"""

CATEGORIES = {"profile", "preference", "project", "decision", "task", "other"}


def recent_memories(limit: int = 150, user_id: int | None = None) -> list[Memory]:
    with SessionLocal() as s:
        rows = s.scalars(select(Memory).where(Memory.user_id == user_id)
                         .order_by(Memory.updated_at.desc()).limit(limit)).all()
    return list(reversed(rows))


def memory_block(user_id: int | None = None) -> str:
    rows = recent_memories(user_id=user_id)
    if not rows:
        return "(nothing stored yet - learn about the user as you talk)"
    lines, used = [], 0
    for m in reversed(rows):  # the newest first, up to a size that keeps every request small
        line = f"- [{m.id}] {m.content} ({m.category})"
        if used + len(line) > 7000:
            break
        lines.append(line)
        used += len(line)
    return "\n".join(reversed(lines))


def add_memory(content: str, category: str = "other", source: str = "user", user_id: int | None = None) -> Memory:
    with SessionLocal() as s:
        m = Memory(content=content.strip(), category=category if category in CATEGORIES else "other", source=source,
                   user_id=user_id)
        s.add(m)
        s.commit()
        return m


def search(query: str, limit: int = 8, user_id: int | None = None) -> dict:
    """Searches only this user's memories and conversations."""
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2][:6] or [query.lower()]
    with SessionLocal() as s:
        mem = s.scalars(select(Memory).where(Memory.user_id == user_id,
                                             or_(*[Memory.content.ilike(f"%{w}%") for w in words]))
                        .order_by(Memory.updated_at.desc()).limit(limit)).all()
        msgs = s.scalars(select(Message).join(Conversation, Conversation.id == Message.conversation_id)
                         .where(Conversation.user_id == user_id,
                                or_(*[Message.content.ilike(f"%{w}%") for w in words]))
                         .order_by(Message.created_at.desc()).limit(limit)).all()
    return {
        "memories": [{"id": m.id, "content": m.content, "category": m.category} for m in mem],
        "past_messages": [{"date": m.created_at.date().isoformat(), "role": m.role, "content": m.content[:400]}
                          for m in msgs],
    }


def _parse_json(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        return {}
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}


GERMAN = """

IMPORTANT: The user speaks German. Write every fact in German, starting with "Nutzer" (not "User").
Example
USER: Ich heiße Jonas, wohne in Hamburg und trinke Kaffee ohne Zucker.
JSON: {"facts": [{"content": "Nutzer heißt Jonas", "category": "profile", "replaces": null}, {"content": "Nutzer wohnt in Hamburg", "category": "profile", "replaces": null}, {"content": "Nutzer trinkt Kaffee ohne Zucker", "category": "preference", "replaces": null}]}"""


def extract_and_store(user_text: str, assistant_text: str, lang: str = "en", user_id: int | None = None) -> None:
    from .llm import router  # local import avoids a cycle

    existing = "\n".join(f"{m.id}: {m.content}" for m in recent_memories(120, user_id)) or "(none)"
    prompt = EXTRACT_PROMPT.format(existing=existing, user=user_text[:3000], assistant=assistant_text[:2000])
    try:
        system = EXTRACT_SYSTEM + (GERMAN if lang == "de" else "")
        resp, _ = router.complete(light=True, messages=[{"role": "system", "content": system},
                                   {"role": "user", "content": prompt}], temperature=0)
    except Exception:
        return  # memory extraction never uses paid providers and never breaks the chat
    facts = _parse_json(resp.choices[0].message.content or "").get("facts") or []
    saved = []
    with SessionLocal() as s:
        for f in facts[:10]:
            content = str(f.get("content", "")).strip()
            if not content:
                continue
            category = f.get("category") if f.get("category") in CATEGORIES else "other"
            target = s.get(Memory, f.get("replaces")) if isinstance(f.get("replaces"), int) else None
            if target and target.user_id != user_id:  # never touch another user's memory
                target = None
            if target:
                target.content, target.category, target.updated_at = content, category, utcnow()
            else:
                s.add(Memory(content=content, category=category, source="auto", user_id=user_id))
            saved.append(content)
        s.commit()
    if saved:
        log_activity("memory", f"Learned {len(saved)} new fact(s)", {"facts": saved}, user_id=user_id)
