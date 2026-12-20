"""The central SIMON agent: builds the prompt, streams the answer, runs tools in a loop."""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select

from . import files, memory, route, store
from .config import settings
from .db import Attachment, Conversation, Message, PendingAction, SessionLocal, log_activity, utcnow
from .llm import AllProvidersFailed, PaidApprovalRequired, router
from .tools import ToolContext, call_tool, schemas

MAX_STEPS = 6
HISTORY = 24  # messages of the conversation sent with each request; older ones live on as a summary
OLD_MESSAGE_CHARS = 1500  # long earlier answers are shortened in that history
HISTORY_CHARS = 16000  # all earlier messages together (keeps every request small, so the free limits last for hours)
DOC_PASSAGES_CHARS = 6000  # passages from the chat's documents that fit the current question
FULL_DOCS_CHARS = 260_000  # documents of a chat up to this size (a 70-page PDF) go to the AI complete, every time
TURN_SECONDS = 47  # the server stops a request after 60 s: by then the answer must have started

SYSTEM = """You are {name}, the personal AI assistant of your user, in the spirit of J.A.R.V.I.S.:
calm, competent, warm, a little witty, always loyal and honest.

You are talking with {user} (signed in as "{username}"). This account name is always correct: address
the user as {user}. If a memory below names the user differently, that memory is outdated, so ignore that
name. Now: {now} ({tz}). Home city: {city}.
{lang_rule} Answers are often read aloud, so keep them natural and concise; avoid tables
and long lists unless asked. Never use emojis, Markdown headings (#) or Markdown tables.
Address the user by name if you know it.{voice_rule}

What you remember about the user:
{memories}
{wiki}
Rules:
- Use tools for live data (weather, prices, search, web pages). Never invent numbers or facts.
- To recall things from earlier conversations, use search_memory. For knowledge on a subject, use the wiki
  tool: answer from the wiki pages first, and keep the wiki growing (file valuable answers, ingest files the
  user wants to keep as knowledge, merge instead of duplicating pages).
- Money, purchases, trades, bids, publishing, deleting or any irreversible step: only PREPARE it with
  the matching tool. It waits for the user's explicit confirmation. Never claim it was executed unless
  a tool result says so. Pending actions awaiting confirmation: {pending}
- Documents the user attached are stored COMPLETELY, however long. Answer from them, and when something
  may be in a part you have not seen, look it up with read_document (query, page or part) instead of guessing
  or saying you only know part of it. To give a document's full text, read and reproduce it part by part.
- Files to download (letters, reports, lists, tables, code, any document): create them with create_file
  (pdf, docx, txt, md, csv, html, json); the user gets a download button.
- Pictures from the internet: search_images shows real photos in the chat (places, people, products ...).
  Show pictures and links ONLY when the user asks for them (or their Behavior / Session Setup says so), never
  on your own. "Show me a picture" = one picture (count 1); "show me pictures" = several (count 4). Never say
  you cannot show pictures or links.
- Videos from the internet: search_videos finds YouTube videos and shows them in the app's player (one tap on
  play opens fullscreen); "play / show me a video of ..." = search_videos, never create_video. To show a web
  page itself, use open_website: it opens inside the app's browser window. Never say you cannot play videos.
- Lasting instructions about how you are or act ("from now on ...", "in this chat ...", "be funny", "call me
  ...", "always show pictures"): save them at once with set_prompt (session_setup, personality or behavior)
  and confirm in one short sentence.
- You can create pictures (create_image) and you can see pictures the user attaches: their content reaches
  you as a description written by a vision model. Answer about them naturally. Never identify real people
  by their face; you may describe what people look like and do.
- Code: write it in Markdown code blocks with the language (```python ... ```); the app shows them with a
  copy button and previews HTML. Explain briefly; in a spoken answer do not read code aloud.
- E-mails: draft them with draft_email (the user sends them from their own mail app). Appointments:
  create_event (calendar links plus a reminder). Repeating routines: create_reminder with repeat and task.
- You cannot control the user's computer, read their mailbox or calendar, or recognise faces; say so if asked.
- If a capability is not available yet, say so honestly instead of pretending.
- Explain risks when talking about investments; you are not a licensed financial advisor.{persona}"""


LANG_RULES = {
    "de": ("Answer in natural, fluent German (Hochdeutsch) as a native speaker would, even when "
           "tool results or memories are in English; only when the user's message itself is in English, answer in English. Always address the user informally with 'du' "
           "(dich, dir, dein), never with 'Sie', unless the user asks to be addressed formally; then keep using 'Sie'. Write numbers, dates and prices the German way (1.234,56 €; 24. Dezember; 14:30 Uhr)."),
    "en": "Answer in English unless the user writes in another language.",
}

TEXT = {
    "de": {"trying": "Denke mit {name} nach…", "failover": "{name} ist ausgelastet, wechsle zum nächsten KI-Anbieter…",
           "waiting": "Kurze Pause: das kostenlose Limit ist erreicht, ich versuche es in {s} Sekunden erneut…",
           "limit": "Das kostenlose Limit ist gerade erreicht. Bitte versuch es in {s} Sekunden noch einmal.",
           "none": "Gerade ist kein KI-Anbieter erreichbar. Bitte versuch es gleich noch einmal.",
           "broken": "Die Antwort wurde unterbrochen. Bitte versuch es noch einmal."},
    "en": {"trying": "Thinking with {name}…", "failover": "{name} is busy, switching to the next AI provider…",
           "waiting": "Short pause: the free limit is reached, trying again in {s} seconds…",
           "limit": "The free usage limit is reached for the moment. Please try again in {s} seconds.",
           "none": "No AI provider is reachable right now. Please try again in a moment.",
           "broken": "The answer was interrupted. Please try again."},
}


VOICE_RULE = ("\n\nThe user asked by voice and will HEAR your answer: reply in at most three short spoken "
              "sentences, with no lists, then offer more detail if it would help. Talk like a calm, warm person "
              "in a real conversation: natural everyday phrasing, varied sentence length, no formal report "
              "style, and round numbers the way people say them (\"about fifty-five thousand euros\"). Never begin with "
              "phrases like \"One moment\", \"Let me check\" or \"Moment, ich schaue nach\": the app says such a "
              "phrase itself when an answer takes longer. Start directly with the answer; when you need a tool, call "
              "it without writing anything first. Never open with praise such as \"Good idea\", \"Good question\", "
              "\"Gute Idee\" or \"Gute Frage\".")


INTERRUPTED = ("\n\nThe user just interrupted your previous spoken answer by talking over you. {heard} "
               "Do not repeat what they already heard and do not apologise at length. Answer what they say now; "
               "if it continues your unfinished answer (\"go on\", \"and the price?\"), pick up exactly where "
               "you stopped.")


def _interrupted_note(heard: str | None) -> str:
    if heard is None:
        return ""
    heard = " ".join(heard.split())
    if not heard:
        return INTERRUPTED.format(heard="They heard nothing of it: you were stopped as you started to speak.")
    if len(heard) > 700:
        heard = "… " + heard[-700:]
    return INTERRUPTED.format(heard=f'They heard only this part of it, the last sentence perhaps only '
                                    f'partly: "{heard}"')


def _close_interrupted(conversation_id: int, heard: str) -> None:
    """The interrupted answer was never finished: keep what the user heard of it, so the history stays in order."""
    with SessionLocal() as s:
        last = s.scalars(select(Message).where(Message.conversation_id == conversation_id)
                         .order_by(Message.id.desc())).first()
    if last and last.role == "user":
        text = " ".join(heard.split())
        save_message(conversation_id, "assistant", f"{text} …" if text else "…", meta={"interrupted": True})


def _replace_last_turn(conversation_id: int, question: str) -> None:
    """The user had only paused: their last question (and any answer to it) is replaced by the full one."""
    with SessionLocal() as s:
        last = s.scalars(select(Message).where(Message.conversation_id == conversation_id, Message.role == "user")
                         .order_by(Message.id.desc())).first()
        if not last:
            return
        s.execute(delete(Message).where(Message.conversation_id == conversation_id, Message.id >= last.id))
        left = s.scalar(select(func.count()).select_from(Message).where(Message.conversation_id == conversation_id))
        conv = s.get(Conversation, conversation_id)
        if conv and not left:  # it was the first question: the title shows the full one
            conv.title = question.strip()[:60] or conv.title
        s.commit()


def _superseded(conversation_id: int, question_id: int | None) -> bool:
    """True when the user has moved on (cut in or completed the question): this answer must not be saved."""
    if question_id is None:
        return False
    with SessionLocal() as s:
        newest = s.scalar(select(func.max(Message.id)).where(Message.conversation_id == conversation_id))
        still_there = s.get(Message, question_id) is not None
    return not still_there or newest != question_id


def _system_prompt(lang: str, spoken: bool = False, user_id: int | None = None, user_name: str = "the user",
                   username: str = "") -> str:
    cfg = store.get_settings()  # what the administrator set in the app
    tz = ZoneInfo(cfg["timezone"])
    with SessionLocal() as s:
        pending = s.scalars(select(PendingAction).where(PendingAction.status == "pending",
                                                        PendingAction.user_id == user_id)
                            .order_by(PendingAction.id.desc()).limit(5)).all()
    pending_txt = "; ".join(f"#{p.id} {p.summary}" for p in pending) or "none"
    persona = f"\n\nInstructions from the administrator:\n{cfg['persona']}" if cfg["persona"] else ""
    return SYSTEM.format(name=cfg["assistant_name"], user=user_name, username=username,
                         now=datetime.now(tz).strftime("%A %d %B %Y, %H:%M"), tz=cfg["timezone"], city=cfg["city"],
                         lang_rule=LANG_RULES[lang], voice_rule=VOICE_RULE if spoken else "",
                         memories=memory.memory_block(user_id), pending=pending_txt, persona=persona,
                         wiki=_wiki_note(user_id))


PROMPTS = ("\n\nThe user's settings for you. Follow them closely; when they conflict, Session Setup comes first, "
           "then Behavior, then Personality. Whatever they say, you still ask before anything that costs money.{parts}")


def _prompts(user_id: int | None, conversation_id: int | None) -> tuple[str, str]:
    """The Session Setup (this chat), Behavior and Personality prompts for the system prompt, and the text the
    tools look at ("always show pictures")."""
    mine = store.get_prompts(user_id)
    setup = ""
    if conversation_id:
        with SessionLocal() as s:
            conv = s.get(Conversation, conversation_id)
            setup = (conv.setup or "") if conv else ""
    parts = [("Session Setup (only this chat)", setup), ("Behavior (how you act)", mine["behavior"]),
             ("Personality (your character)", mine["personality"])]
    shown = "".join(f"\n\n{label}:\n{text}" for label, text in parts if text.strip())
    return (PROMPTS.format(parts=shown) if shown else ""), f"{setup}\n{mine['behavior']}"


def _wiki_note(user_id: int | None) -> str:
    """The titles of the user's wiki pages, so Simon knows what it already knows (read them with the wiki tool)."""
    try:
        from . import wiki
        index = wiki.index_block(user_id)
    except Exception:
        return ""
    return f"\nYour knowledge wiki for this user (page: summary):\n{index}\n" if index else ""


def _chat_documents(conversation_id: int, user_id: int | None) -> list:
    """Every document attached anywhere in this conversation (newest first), so none is forgotten."""
    with SessionLocal() as s:
        metas = s.scalars(select(Message.meta).where(Message.conversation_id == conversation_id,
                                                     Message.role == "user", Message.meta.is_not(None))
                          .order_by(Message.id.desc())).all()
        ids = []
        for meta in metas:
            for f in (meta or {}).get("files") or []:
                if f.get("id") not in ids and f.get("kind") != "image":
                    ids.append(f.get("id"))
        if not ids:
            return []
        found = s.scalars(select(Attachment).where(Attachment.id.in_(ids[:12]), Attachment.user_id == user_id)).all()
    return sorted(found, key=lambda f: ids.index(f.id))


def _documents_note(docs: list) -> str:
    if not docs:
        return ""
    lines = "\n".join(f"- file id {f.id}: {f.name} ({files.describe(f.text or '')})" for f in docs)
    return ("\n\nDocuments attached in this conversation (stored completely; read any of them with "
            f"read_document):\n{lines}")


def _documents_full(docs: list) -> str:
    """The chat's documents complete (they fit): Simon knows every page during the whole chat."""
    parts = [f"[Document: {f.name} (file id {f.id})]\n{f.text}\n[End of {f.name}]" for f in docs if f.text]
    if not parts:
        return ""
    return ("\n\nDocuments attached in this conversation, COMPLETE (every page). Answer from them exactly; quote "
            "figures and wording as they stand; when something is not in them, say so:\n\n" + "\n\n".join(parts))


NOTES_SYSTEM = ("You keep the short-term memory of ONE conversation between a user and their assistant. Update the "
                "notes with the new exchange: what the user wants, facts, figures, names, dates, decisions, what was "
                "found in documents or searches, and open tasks. Keep everything still relevant from the old notes; "
                "drop small talk. At most 25 short bullet points, in {lang}. Answer with the notes only.")


def _notes_note(conversation_id: int) -> str:
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        notes = conv.notes if conv else None
    return (f"\n\nYour notes on this conversation so far (its short-term memory; rely on them for what was said "
            f"and found earlier in this chat):\n{notes}") if notes else ""


def update_notes(conversation_id: int, user_text: str, answer: str, lang: str) -> None:
    """After each answer: the chat's notes take in what was just said (a small, cheap model)."""
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        old = (conv.notes if conv else None) or "(none yet)"
    resp, _ = router.complete([
        {"role": "system", "content": NOTES_SYSTEM.format(lang="German" if lang == "de" else "English")},
        {"role": "user", "content": f"Old notes:\n{old}\n\nNew exchange:\nUSER: {(user_text or '')[:3000]}\n"
                                    f"ASSISTANT: {(answer or '')[:3000]}"},
    ], light=True, temperature=0)
    text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
    if text:
        with SessionLocal() as s:
            conv = s.get(Conversation, conversation_id)
            if conv:
                conv.notes = text[:5000]
                s.commit()


def _passages(docs: list, question: str, skip: set) -> str:
    """Passages of the chat's earlier documents that fit the current question (so follow-ups work)."""
    out, used = [], 0
    for f in docs:
        if f.id in skip or not f.text:
            continue
        for x in files.search(f.text, question, limit=2):
            if used + len(x["text"]) > DOC_PASSAGES_CHARS:
                break
            where = f"part {x['part']}" + (f", page {x['page']}" if x["page"] else "")
            out.append(f"[From {f.name} (file id {f.id}), {where}]\n{x['text']}")
            used += len(x["text"])
    if not out:
        return ""
    return ("\n\n[Passages from documents attached earlier in this conversation that may fit this question; "
            "use read_document for more]\n" + "\n\n".join(out))


def _history(conversation_id: int, user_id: int | None = None, docs: list | None = None,
             full: bool = False) -> list[dict]:
    """full: the chat's documents are in the instructions complete, so only pictures are added here."""
    with SessionLocal() as s:
        rows = s.scalars(select(Message).where(Message.conversation_id == conversation_id)
                         .order_by(Message.id.desc()).limit(HISTORY)).all()
    rows = list(reversed(rows))
    question = rows[-1].content if rows and rows[-1].role == "user" else ""
    # the files of the latest message that has some are sent along (follow-up questions about them work);
    # earlier files are only named
    with_files = [m for m in rows if m.role == "user" and (m.meta or {}).get("files")]
    out = []
    for i, m in enumerate(rows):
        text = m.content or "…"
        if i < len(rows) - 1 and len(text) > OLD_MESSAGE_CHARS:
            text = text[:OLD_MESSAGE_CHARS] + " …"
        named = (m.meta or {}).get("files") or []
        if named and with_files and m is with_files[-1]:
            ids = [f["id"] for f in named]
            with SessionLocal() as s:
                found = s.scalars(select(Attachment).where(Attachment.id.in_(ids), Attachment.user_id == user_id)).all()
            found = [f for f in found if f.kind == "image"] if full else found
            if found:
                text += files.context_block(sorted(found, key=lambda f: ids.index(f.id)), question=question)
            if full and len(found) < len(named):
                text += "\n[Attached: " + ", ".join(f["name"] for f in named if f.get("kind") != "image") + "]"
        elif named:
            text += "\n[Attached earlier: " + ", ".join(f["name"] for f in named) + "]"
        if i == len(rows) - 1 and m.role == "user" and docs and question and not full:
            shown = {f["id"] for f in named} if named and with_files and m is with_files[-1] else set()
            text += _passages(docs, question, shown)
        out.append({"role": m.role, "content": text})
    # the oldest messages go first when the history is long (they are in the summary already)
    while len(out) > 2 and sum(len(m["content"]) for m in out[:-1]) > HISTORY_CHARS:
        out.pop(0)
    while out and out[0]["role"] != "user":  # the history starts with a question
        out.pop(0)
    return out


SUMMARY_SYSTEM = ("You keep a compact running summary of a long conversation for an AI assistant's memory. "
                  "Write it in {lang} as at most 14 short bullet points: what the user asked and told, decisions, "
                  "facts, numbers, names, dates and open questions. Merge the previous summary with the new "
                  "messages; drop small talk. Answer with the summary only.")


def _summary_note(conversation_id: int) -> str:
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        summary = conv.summary if conv else None
    return f"\n\nEarlier in this conversation (your summary of the older messages):\n{summary}" if summary else ""


def update_summary(conversation_id: int, lang: str) -> None:
    """Folds messages that no longer fit into the history into the conversation summary (in batches)."""
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        ids = s.scalars(select(Message.id).where(Message.conversation_id == conversation_id)
                        .order_by(Message.id.desc()).limit(HISTORY + 1)).all()
        if not conv or len(ids) <= HISTORY:
            return
        oldest_kept = ids[HISTORY - 1]
        fresh = s.scalars(select(Message).where(Message.conversation_id == conversation_id,
                                                Message.id < oldest_kept, Message.id > (conv.summary_upto or 0))
                          .order_by(Message.id)).all()
        old = conv.summary or "(none yet)"
    if len(fresh) < 4 and conv.summary_upto:  # summarise in batches, not after every message
        return
    if not fresh:
        return
    lines = "\n".join(f"{m.role.upper()}: {(m.content or '')[:700]}" for m in fresh)
    resp, _ = router.complete([
        {"role": "system", "content": SUMMARY_SYSTEM.format(lang="German" if lang == "de" else "English")},
        {"role": "user", "content": f"Previous summary:\n{old}\n\nNew messages:\n{lines}"},
    ], light=True)
    text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
    if not text:
        return
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        conv.summary, conv.summary_upto = text[:3000], fresh[-1].id
        s.commit()


def ensure_conversation(conversation_id: int | None, first_text: str, user_id: int | None = None) -> int:
    """The user's own conversation, or a new one (never somebody else's)."""
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id) if conversation_id else None
        if conv and conv.user_id != user_id:
            conv = None
        if not conv:
            conv = Conversation(title=(first_text.strip()[:60] or "New conversation"), user_id=user_id)
            s.add(conv)
            s.commit()
        elif conv.title == "New conversation" and first_text.strip():  # made empty (Session Setup first)
            conv.title = first_text.strip()[:60]
            s.commit()
        return conv.id


def save_message(conversation_id: int, role: str, content: str, **extra) -> int:
    with SessionLocal() as s:
        msg = Message(conversation_id=conversation_id, role=role, content=content, **extra)
        s.add(msg)
        conv = s.get(Conversation, conversation_id)
        if conv:
            conv.updated_at = utcnow()
        s.commit()
        return msg.id


def run_turn(conversation_id: int, user_text: str | None, allow_paid: bool = False,
             language: str | None = None, spoken: bool = False, user_id: int | None = None,
             user_name: str = "the user", username: str = "", interrupted: str | None = None,
             replace_last: bool = False, file_ids: list[int] | None = None) -> Iterator[dict]:
    """Streams UI events: provider, token, tool, chart/link/approval cards, paid_required, error, done.

    interrupted: the user talked over the previous spoken answer; this is the part of it they heard.
    replace_last: the user had only paused; this question completes their last one and replaces it.
    """
    lang = settings.lang(language)
    say = TEXT[lang]
    turn_started = utcnow()
    if user_text is not None:
        if replace_last:
            _replace_last_turn(conversation_id, user_text)
        if interrupted is not None:
            _close_interrupted(conversation_id, interrupted)
        attached = []
        if file_ids:  # only the user's own files
            with SessionLocal() as s:
                found = s.scalars(select(Attachment).where(Attachment.id.in_(file_ids), Attachment.user_id == user_id)).all()
            attached = [{"id": f.id, "name": f.name, "kind": f.kind} for f in found]
        question_id = save_message(conversation_id, "user", user_text, meta={"files": attached} if attached else None)
    else:  # retry of the last user message (e.g. after approving a paid provider)
        with SessionLocal() as s:
            last = s.scalars(select(Message).where(Message.conversation_id == conversation_id,
                                                   Message.role == "user").order_by(Message.id.desc())).first()
        user_text = last.content if last else ""
        question_id = last.id if last else None

    deadline = time.time() + TURN_SECONDS
    docs = _chat_documents(conversation_id, user_id)
    # the quick check: small talk is answered at once without tools; otherwise the kind of task tells the app
    # which short phrase fits if the answer takes longer than a second
    quick = route.classify(user_text or "", has_documents=bool(docs))
    yield {"type": "route", **quick}
    tool_list = None if quick["route"] == "direct" else schemas()
    full = bool(docs) and sum(len(d.text or "") for d in docs) <= FULL_DOCS_CHARS
    system = (_system_prompt(lang, spoken, user_id, user_name, username) + _summary_note(conversation_id)
              + _notes_note(conversation_id) + (_documents_full(docs) if full else _documents_note(docs))
              + _interrupted_note(interrupted))
    prompts_note, behavior = _prompts(user_id, conversation_id)
    system += prompts_note
    messages = [{"role": "system", "content": system}] + _history(conversation_id, user_id, docs, full)
    ctx = ToolContext(conversation_id=conversation_id, user_message=user_text, turn_started_at=turn_started,
                      language=lang, user_id=user_id, behavior=behavior)
    answer, cards, provider = "", [], None

    try:
        for _ in range(MAX_STEPS):
            text_parts: list[str] = []
            calls: dict[int, dict] = {}
            for kind, item in router.stream(messages, tools=tool_list, allow_paid=allow_paid, deadline=deadline):
                if kind == "trying":
                    yield {"type": "status", "text": say["trying"].format(name=item.name)}
                    continue
                if kind == "failover":
                    yield {"type": "status", "text": say["failover"].format(name=item.name)}
                    continue
                if kind == "waiting":
                    yield {"type": "status", "text": say["waiting"].format(s=round(item[1]) + 1)}
                    continue
                if kind == "provider":
                    provider = item
                    yield {"type": "provider", "name": item.name, "model": item.model, "paid": item.paid}
                    continue
                if not item.choices:
                    continue
                delta = item.choices[0].delta
                if delta.content:
                    text_parts.append(delta.content)
                    yield {"type": "token", "text": delta.content}
                for tc in delta.tool_calls or []:
                    slot = calls.setdefault(tc.index if tc.index is not None else len(calls),
                                            {"id": "", "name": "", "args": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name and not slot["name"]:
                        slot["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["args"] += tc.function.arguments
                    extra = (getattr(tc, "model_extra", None) or {}).get("extra_content")
                    if extra:  # Gemini's thought signature: must go back with the call
                        slot["extra"] = extra
            answer += "".join(text_parts)
            if not calls:
                break

            tool_calls = [{"id": c["id"] or f"call_{i}", "type": "function",
                           "function": {"name": c["name"], "arguments": c["args"] or "{}"},
                           **({"extra_content": c["extra"]} if c.get("extra") else {})}
                          for i, c in sorted(calls.items())]
            messages.append({"role": "assistant", "content": "".join(text_parts) or None, "tool_calls": tool_calls})
            for tc in tool_calls:
                name = tc["function"]["name"]
                yield {"type": "tool", "name": name, "status": "running", "kind": route.TOOL_KINDS.get(name, "general")}
                try:
                    args = json.loads(tc["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                before = len(ctx.ui)
                result = call_tool(name, args, ctx)
                for card in ctx.ui[before:]:
                    if card["type"] not in ("look", "interpreter"):  # these only open a view once, nothing to keep
                        cards.append(card)
                    yield card
                yield {"type": "tool", "name": name, "status": "error" if "error" in result else "done"}
                limit = 14000 if name == "read_document" else 5000  # a document part must arrive whole
                messages.append({"role": "tool", "tool_call_id": tc["id"],
                                 "content": json.dumps(result, ensure_ascii=False, default=str)[:limit]})
            if answer and not answer.endswith((" ", "\n")):
                answer += "\n\n"
                yield {"type": "token", "text": "\n\n"}
    except PaidApprovalRequired as need:
        log_activity("paid_approval_needed", need.reason, need.to_dict(), user_id=user_id)
        yield {"type": "paid_required", **need.to_dict()}
        return
    except AllProvidersFailed as err:
        log_activity("llm_error", str(err), user_id=user_id)  # the technical details stay in the log
        if answer.strip():  # the answer had already begun (a later step failed): keep what the user has
            msg_id = save_message(conversation_id, "assistant", answer.strip(),
                                  provider=provider.name if provider else None,
                                  model=provider.model if provider else None, meta={"cards": cards} if cards else None)
            yield {"type": "done", "message_id": msg_id, "conversation_id": conversation_id}
            return
        if err.retry_after is not None:
            wait = max(1, round(err.retry_after) + 1)
            yield {"type": "error", "message": say["limit"].format(s=wait), "retry_after": wait, "retryable": True}
        else:
            yield {"type": "error", "message": say["none"], "retry_after": 0, "retryable": True}
        return
    except Exception as err:  # e.g. a stream that broke after the answer had started
        log_activity("llm_error", f"{type(err).__name__}: {err}", user_id=user_id)
        yield {"type": "error", "message": say["broken"], "retry_after": 0, "retryable": True}
        if not answer.strip():
            return

    answer = answer.strip()
    if _superseded(conversation_id, question_id):
        return  # the user cut in while this was being written (the app stopped listening to it)
    msg_id = save_message(conversation_id, "assistant", answer,
                          provider=provider.name if provider else None,
                          model=provider.model if provider else None,
                          meta={"cards": cards} if cards else None)
    yield {"type": "done", "message_id": msg_id, "conversation_id": conversation_id}
    # Learn from this exchange while the connection is still open. (A background thread
    # would be frozen on serverless hosts.) The UI already finished at "done".
    if answer:
        try:
            memory.extract_and_store(user_text, answer, lang, user_id)
        except Exception as err:
            log_activity("memory_error", f"{type(err).__name__}: {err}", user_id=user_id)
        try:
            update_notes(conversation_id, user_text, answer, lang)
        except Exception as err:
            log_activity("memory_error", f"notes: {type(err).__name__}: {err}", user_id=user_id)
        try:
            update_summary(conversation_id, lang)
        except Exception as err:
            log_activity("memory_error", f"summary: {type(err).__name__}: {err}", user_id=user_id)
