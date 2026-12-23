"""SIMON HTTP API. Run locally with:  uvicorn app.main:app --reload --port 8000"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import edge_tts
import jwt
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError

from . import files, heygen, media, store, tools, wiki
from . import voice as fish
from .accounts import (admin_user, check_password, claim_existing_data, create_user, current_user, hash_password,
                       issue_token, public, users_exist, valid_password)
from .agent import ensure_conversation, run_turn, save_message
from .config import settings
from .db import (ActivityLog, Attachment, Conversation, Memory, Message, PendingAction, Picture, Reminder, SessionLocal, User, WikiPage,
                 init_db, log_activity, utcnow)
from .llm import router, test_model

app = FastAPI(title="SIMON")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                   allow_methods=["*"], allow_headers=["*"])

@app.exception_handler(OperationalError)
async def _database_down(request, exc):
    return JSONResponse(status_code=503, content={
        "detail": "The database is not reachable. Connect a Postgres database to the project and redeploy."})


# Create tables on import: serverless platforms do not always run startup events.
try:
    init_db()
except Exception as err:  # the API still starts; /api/health reports the problem
    print(f"[SIMON] database not ready: {err}")


@app.on_event("startup")
def _start_background_work():
    """On an own server (SIMON_SCHEDULER=1): routines are carried out even while the app is closed."""
    from . import scheduler
    scheduler.start()


# ------------------------------------------------------------------ accounts
class LoginIn(BaseModel):
    username: str
    password: str


class SetupIn(BaseModel):
    username: str
    password: str
    display_name: str = ""


class PasswordIn(BaseModel):
    current: str
    new: str


@app.get("/api/config")
def public_config():
    """Tells the web app what to show first: the setup page (no account yet) or the login page."""
    return {"require_login": True, "setup_needed": not users_exist(),
            "allow_signup": bool(store.get_settings()["allow_signup"])}


@app.post("/api/auth/signup")
def signup(body: SetupIn):
    """Self sign-up from the login page: a normal user account (if the administrator allows it)."""
    if not users_exist():
        raise HTTPException(409, "Please set up the administrator first")
    if not store.get_settings()["allow_signup"]:
        raise HTTPException(403, "Sign-up is switched off. Please ask the administrator for an account.")
    user = create_user(body.username, body.password, body.display_name, role="user")
    with SessionLocal() as s:
        s.get(User, user.id).last_login_at = utcnow()
        s.commit()
    return {"token": issue_token(user), "user": public(user)}


@app.post("/api/auth/setup")
def setup(body: SetupIn):
    """Creates the first administrator. Only possible while no account exists."""
    if users_exist():
        raise HTTPException(409, "Simon is already set up. Please sign in.")
    user = create_user(body.username, body.password, body.display_name, role="admin")
    claim_existing_data(user.id)
    with SessionLocal() as s:
        s.get(User, user.id).last_login_at = utcnow()
        s.commit()
    return {"token": issue_token(user), "user": public(user)}


@app.post("/api/auth/login")
def login(body: LoginIn):
    with SessionLocal() as s:
        user = s.scalar(select(User).where(User.username == body.username.strip().lower()))
        if not user or not user.active or not check_password(body.password, user.password_hash):
            time.sleep(1)  # slows down password guessing
            raise HTTPException(401, "Wrong username or password")
        user.last_login_at = utcnow()
        s.commit()
    return {"token": issue_token(user), "user": public(user)}


@app.get("/api/auth/me")
def whoami(user: User = Depends(current_user)):
    return public(user)


@app.post("/api/auth/password")
def change_password(body: PasswordIn, user: User = Depends(current_user)):
    if not check_password(body.current, user.password_hash):
        raise HTTPException(400, "The current password is not correct")
    valid_password(body.new)
    with SessionLocal() as s:
        s.get(User, user.id).password_hash = hash_password(body.new)
        s.commit()
    return {"ok": True}


@app.get("/api/health")
def health():
    """Public setup check. Never returns secrets, only what is missing."""
    problems = []
    try:
        with SessionLocal() as s:
            s.execute(select(1))
        db = "ok"
    except Exception as err:
        db = f"error: {type(err).__name__}"
        if os.environ.get("VERCEL") and "@localhost" in settings.database_url:
            problems.append("No database connected. In Vercel open Storage, create a Neon Postgres database, "
                            "connect it to this project and redeploy.")
        else:
            problems.append("The database cannot be reached. Check DATABASE_URL.")
    providers = [p["name"] for p in router.status()]
    from .config import DATABASE_URL_SOURCE  # name of the variable only, never the value
    if not providers:
        problems.append("No AI provider configured. Add GROQ_API_KEY (and optionally GEMINI_API_KEY) "
                        "in Settings → Environment Variables and redeploy.")
    return {"ok": not problems, "database": db, "database_variable": DATABASE_URL_SOURCE,
            "ai_providers": providers, "problems": problems}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    cfg = store.get_settings()
    return {**public(user), "assistant_name": cfg["assistant_name"], "language": cfg["language"]}


class MePatch(BaseModel):
    display_name: str = Field(..., max_length=120)


@app.patch("/api/me")
def update_me(body: MePatch, user: User = Depends(current_user)):
    """Every user (and the administrator) can change their own name; Simon addresses them with it."""
    name = " ".join(body.display_name.split())
    if not name:
        raise HTTPException(400, "The name cannot be empty")
    with SessionLocal() as s:
        u = s.get(User, user.id)
        u.display_name = name[:120]
        s.commit()
        cfg = store.get_settings()
        return {**public(u), "assistant_name": cfg["assistant_name"], "language": cfg["language"]}


# ------------------------------------------------------------------ chat
class ChatIn(BaseModel):
    message: str | None = None
    conversation_id: int | None = None
    allow_paid: bool = False  # True only after the user approved the paid provider in the UI
    language: str | None = None  # "de" | "en": interface language of the device
    spoken: bool = False  # the answer will be read aloud: keep it short
    # The user talked over Simon's previous spoken answer: the part they heard before that ("" = nothing)
    interrupted: str | None = Field(None, max_length=8000)
    replace_last: bool = False  # the user had only paused: this question completes (replaces) their last one
    files: list[int] = Field(default_factory=list, max_length=6)  # attachments uploaded with /api/files


def _sse(events):
    for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


class TurnJob:
    """One answer, worked out in its own thread. The phone only watches it: if the app is closed or the phone
    locks in the middle, the answer is still finished and saved (on an own server; on Vercel as long as the
    function keeps running). The app cancels it on purpose when the user cuts in."""

    def __init__(self):
        self.events: list[dict] = []
        self.done = False
        self.cancel = threading.Event()
        self.cond = threading.Condition()

    def put(self, event: dict) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def finish(self) -> None:
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def watch(self):
        at = 0
        while True:
            with self.cond:
                while at >= len(self.events) and not self.done:
                    self.cond.wait(timeout=20)
                batch, at, over = self.events[at:], len(self.events), self.done
            yield from batch
            if over and at >= len(self.events):
                return


_jobs: dict[int, TurnJob] = {}  # conversation id -> the answer being worked out for it
_jobs_lock = threading.Lock()


def _start_job(conv_id: int, body: ChatIn, user: User) -> TurnJob:
    job = TurnJob()
    with _jobs_lock:
        old = _jobs.get(conv_id)
        if old and not old.done:
            old.cancel.set()  # the user moved on: the old answer stops
        _jobs[conv_id] = job

    def work():
        try:
            job.put({"type": "conversation", "id": conv_id})
            turn = run_turn(conv_id, body.message, allow_paid=body.allow_paid, language=body.language,
                            spoken=body.spoken, user_id=user.id, user_name=user.display_name or user.username,
                            username=user.username, interrupted=body.interrupted,
                            replace_last=body.replace_last, file_ids=body.files)
            for event in turn:
                if job.cancel.is_set():
                    turn.close()
                    break
                job.put(event)
        except Exception as err:  # never leave the phone waiting
            job.put({"type": "error", "message": f"The answer failed: {err}", "retryable": True})
        finally:
            job.finish()
            def forget():
                time.sleep(60)
                with _jobs_lock:
                    if _jobs.get(conv_id) is job:
                        del _jobs[conv_id]
            threading.Thread(target=forget, daemon=True).start()

    threading.Thread(target=work, name=f"turn-{conv_id}", daemon=True).start()
    return job


@app.post("/api/chat")
def chat(body: ChatIn, user: User = Depends(current_user)):
    conv_id = ensure_conversation(body.conversation_id, body.message or "", user.id)
    running = _jobs.get(conv_id)
    if body.message is None and running and not running.done and not running.cancel.is_set():
        job = running  # asked again (e.g. the connection broke): follow the answer that is already being made
    else:
        job = _start_job(conv_id, body, user)
    return StreamingResponse(_sse(job.watch()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/chat/cancel")
def chat_cancel(conversation_id: int, user: User = Depends(current_user)):
    """The user cut in: the answer being worked out for this chat stops (it is not saved)."""
    with SessionLocal() as s:
        conv = s.get(Conversation, conversation_id)
        if not conv or conv.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
    job = _jobs.get(conversation_id)
    if job and not job.done:
        job.cancel.set()
    return {"ok": True}


@app.get("/api/conversations")
def conversations(q: str | None = None, user: User = Depends(current_user)):
    """The user's conversations; with q only those whose title or messages contain the words."""
    with SessionLocal() as s:
        query = select(Conversation).where(Conversation.user_id == user.id)
        for word in (q or "").split()[:6]:
            like = f"%{word}%"
            inside = select(Message.conversation_id).where(Message.content.ilike(like))
            query = query.where(or_(Conversation.title.ilike(like), Conversation.id.in_(inside)))
        rows = s.scalars(query.order_by(Conversation.updated_at.desc()).limit(100 if not q else 60)).all()
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at} for c in rows]


class ConversationPatch(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)


@app.patch("/api/conversations/{conv_id}")
def rename_conversation(conv_id: int, body: ConversationPatch, user: User = Depends(current_user)):
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(400, "The name cannot be empty")
    with SessionLocal() as s:
        conv = s.get(Conversation, conv_id)
        if not conv or conv.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
        conv.title = title[:200]
        s.commit()
        return {"id": conv.id, "title": conv.title, "updated_at": conv.updated_at}


@app.get("/api/conversations/{conv_id}")
def conversation(conv_id: int, user: User = Depends(current_user)):
    with SessionLocal() as s:
        conv = s.get(Conversation, conv_id)
        if not conv or conv.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
    with SessionLocal() as s:
        rows = s.scalars(select(Message).where(Message.conversation_id == conv_id).order_by(Message.id)).all()
    return [{"id": m.id, "role": m.role, "content": m.content, "provider": m.provider, "model": m.model,
             "cards": (m.meta or {}).get("cards", []), "interrupted": bool((m.meta or {}).get("interrupted")),
             "files": (m.meta or {}).get("files", []),
             "created_at": m.created_at} for m in rows]


@app.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: int, user: User = Depends(current_user)):
    with SessionLocal() as s:
        conv = s.get(Conversation, conv_id)
        if not conv or conv.user_id != user.id:
            raise HTTPException(404, "Conversation not found")
    with SessionLocal() as s:
        s.execute(delete(Message).where(Message.conversation_id == conv_id))
        s.execute(delete(Conversation).where(Conversation.id == conv_id))
        s.commit()
    return {"deleted": True}


# ------------------------------------------------------------------ memory
class MemoryIn(BaseModel):
    content: str
    category: str = "other"


@app.get("/api/memories")
def memories(q: str = "", user: User = Depends(current_user)):
    with SessionLocal() as s:
        stmt = select(Memory).where(Memory.user_id == user.id).order_by(Memory.updated_at.desc())
        if q:
            stmt = stmt.where(Memory.content.ilike(f"%{q}%"))
        rows = s.scalars(stmt).all()
    return [{"id": m.id, "content": m.content, "category": m.category, "source": m.source,
             "updated_at": m.updated_at} for m in rows]


@app.post("/api/memories")
def add_memory(body: MemoryIn, user: User = Depends(current_user)):
    with SessionLocal() as s:
        m = Memory(content=body.content, category=body.category, source="user", user_id=user.id)
        s.add(m)
        s.commit()
        return {"id": m.id}


@app.put("/api/memories/{mem_id}")
def update_memory(mem_id: int, body: MemoryIn, user: User = Depends(current_user)):
    with SessionLocal() as s:
        m = s.get(Memory, mem_id)
        if not m or m.user_id != user.id:
            raise HTTPException(404)
        m.content, m.category, m.updated_at = body.content, body.category, utcnow()
        s.commit()
    return {"ok": True}


@app.delete("/api/memories/{mem_id}")
def delete_memory(mem_id: int, user: User = Depends(current_user)):
    with SessionLocal() as s:
        s.execute(delete(Memory).where(Memory.id == mem_id, Memory.user_id == user.id))
        s.commit()
    return {"deleted": True}


# ------------------------------------------------------------------ knowledge wiki (LLM Wiki)
class WikiIn(BaseModel):
    title: str = Field(..., max_length=200)
    body: str = Field("", max_length=wiki.MAX_BODY)
    summary: str = Field("", max_length=400)
    kind: str = "topic"


class WikiIngestIn(BaseModel):
    file_id: int
    language: str | None = None


class WikiAnswerIn(BaseModel):
    message_id: int
    language: str | None = None


class WikiSchemaIn(BaseModel):
    text: str = Field("", max_length=6000)


class WikiLintIn(BaseModel):
    language: str | None = None


@app.get("/api/wiki")
def wiki_overview(user: User = Depends(current_user)):
    """The three layers: sources (counts), pages (without their text) and the schema."""
    return {"pages": [wiki.public(p) for p in wiki.pages(user.id)], "stats": wiki.stats(user.id),
            "schema": wiki.get_schema(user.id), "default_schema": wiki.DEFAULT_SCHEMA}


@app.get("/api/wiki/{page_id}")
def wiki_page(page_id: int, user: User = Depends(current_user)):
    p = wiki.get(user.id, page_id)
    if not p:
        raise HTTPException(404)
    linked_from = [{"id": o.id, "title": o.title} for o in wiki.pages(user.id) if p.slug in (o.links or [])]
    return {**wiki.public(p, full=True), "linked_from": linked_from}


def _check_title(user_id: int, title: str, page_id: int | None = None) -> None:
    other = wiki.get(user_id, wiki.slugify(title))
    if not title.strip():
        raise HTTPException(400, "The title cannot be empty")
    if other and other.id != page_id:
        raise HTTPException(409, "A page with this title exists already")


@app.post("/api/wiki")
def wiki_create(body: WikiIn, user: User = Depends(current_user)):
    _check_title(user.id, body.title)
    p = wiki.write(user.id, body.title, body.body, body.summary, body.kind, sources=[{"type": "user", "name": "manual"}])
    return wiki.public(p, full=True)


@app.put("/api/wiki/{page_id}")
def wiki_update(page_id: int, body: WikiIn, user: User = Depends(current_user)):
    if not wiki.get(user.id, page_id):
        raise HTTPException(404)
    _check_title(user.id, body.title, page_id)
    p = wiki.write(user.id, body.title, body.body, body.summary, body.kind, page_id=page_id)
    return wiki.public(p, full=True)


@app.delete("/api/wiki/{page_id}")
def wiki_delete(page_id: int, user: User = Depends(current_user)):
    if not wiki.remove(user.id, page_id):
        raise HTTPException(404)
    return {"deleted": True}


@app.post("/api/wiki/ingest")
async def wiki_ingest(body: WikiIngestIn, user: User = Depends(current_user)):
    """Ingest: Simon reads a file and writes or updates wiki pages from it."""
    try:
        out = await asyncio.to_thread(wiki.ingest_file, user.id, body.file_id, settings.lang(body.language))
    except Exception as err:  # every AI provider busy
        raise HTTPException(503, f"The AI is busy right now, please try again ({type(err).__name__})")
    if out.get("error"):
        raise HTTPException(400, out["error"])
    return out


@app.post("/api/wiki/answer")
async def wiki_file_answer(body: WikiAnswerIn, user: User = Depends(current_user)):
    """Files a valuable answer from a chat (with its question) into the wiki."""
    with SessionLocal() as s:
        answer = s.get(Message, body.message_id)
        conv = s.get(Conversation, answer.conversation_id) if answer else None
        if not answer or answer.role != "assistant" or not conv or conv.user_id != user.id:
            raise HTTPException(404)
        question = s.scalars(select(Message).where(Message.conversation_id == conv.id, Message.role == "user",
                                                   Message.id < answer.id).order_by(Message.id.desc())).first()
        q_text, a_text, conv_id = (question.content if question else ""), answer.content, conv.id
    try:
        return await asyncio.to_thread(wiki.file_answer, user.id, q_text, a_text, conv_id, settings.lang(body.language))
    except Exception as err:
        raise HTTPException(503, f"The AI is busy right now, please try again ({type(err).__name__})")


@app.post("/api/wiki/lint")
async def wiki_lint(body: WikiLintIn, user: User = Depends(current_user)):
    return await asyncio.to_thread(wiki.lint, user.id, settings.lang(body.language))


@app.put("/api/wiki-schema")
def wiki_schema(body: WikiSchemaIn, user: User = Depends(current_user)):
    return {"schema": wiki.set_schema(user.id, body.text)}


# ------------------------------------------------------------------ approvals
@app.get("/api/actions")
def actions(status: str = "pending", user: User = Depends(current_user)):
    with SessionLocal() as s:
        rows = s.scalars(select(PendingAction).where(PendingAction.status == status, PendingAction.user_id == user.id)
                         .order_by(PendingAction.id.desc()).limit(50)).all()
    return [{"id": a.id, "summary": a.summary, "tool": a.tool, "args": a.args, "status": a.status,
             "created_at": a.created_at} for a in rows]


def _record_decision(result: dict) -> dict:
    with SessionLocal() as s:
        action = s.get(PendingAction, result.get("action_id"))
        conv_id = action.conversation_id if action else None
    if conv_id:  # keep the chat history truthful for the model
        save_message(conv_id, "assistant", f"[Action #{result['action_id']} {result['status']}: {result['summary']}] "
                                           f"Result: {json.dumps(result.get('result', {}), default=str)[:500]}")
    return result


@app.post("/api/actions/{action_id}/approve")
def approve(action_id: int, user: User = Depends(current_user)):
    result = tools.execute_action(action_id, user.id)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return _record_decision(result)


@app.post("/api/actions/{action_id}/reject")
def reject(action_id: int, user: User = Depends(current_user)):
    result = tools.reject_action(action_id, user.id)
    if "error" in result:
        raise HTTPException(400, result["error"])
    return _record_decision(result)


# ------------------------------------------------------------------ activity / providers
@app.get("/api/activity")
def activity(limit: int = 100, user: User = Depends(current_user)):
    """The user's own steps plus system events (provider switches, voice fallbacks)."""
    with SessionLocal() as s:
        rows = s.scalars(select(ActivityLog).where(or_(ActivityLog.user_id == user.id, ActivityLog.user_id.is_(None)))
                         .order_by(ActivityLog.id.desc()).limit(min(limit, 500))).all()
    return [{"id": a.id, "at": a.created_at, "kind": a.kind, "summary": a.summary, "detail": a.detail} for a in rows]


@app.get("/api/providers")
def providers(user: User = Depends(current_user)):
    return router.status()


@app.get("/api/stats")
def stats(user: User = Depends(current_user)):
    """Numbers for the dashboard (telemetry gauges and status pills) for this user."""
    uid = user.id
    with SessionLocal() as s:
        def count(model, *where):
            return s.scalar(select(func.count(model.id)).where(*where)) or 0

        mine = select(Conversation.id).where(Conversation.user_id == uid)
        kinds = dict(s.execute(select(ActivityLog.kind, func.count(ActivityLog.id))
                               .where(or_(ActivityLog.user_id == uid, ActivityLog.user_id.is_(None)))
                               .group_by(ActivityLog.kind)).all())
        by_provider = dict(s.execute(
            select(Message.provider, func.count(Message.id))
            .where(Message.role == "assistant", Message.provider.is_not(None), Message.conversation_id.in_(mine))
            .group_by(Message.provider)).all())
        last = s.scalars(select(Message).where(Message.role == "assistant", Message.provider.is_not(None),
                                               Message.conversation_id.in_(mine))
                         .order_by(Message.id.desc()).limit(1)).first()
        out = {
            "conversations": count(Conversation, Conversation.user_id == uid),
            "questions": count(Message, Message.role == "user", Message.conversation_id.in_(mine)),
            "memories": count(Memory, Memory.user_id == uid),
            "reminders": count(Reminder, Reminder.status == "scheduled", Reminder.user_id == uid),
            "pending_actions": count(PendingAction, PendingAction.status == "pending", PendingAction.user_id == uid),
            "last_provider": last.provider if last else None,
            "last_model": last.model if last else None,
        }
    paid_names = {p["name"] for p in router.status() if p["paid"]}
    answers = sum(by_provider.values())
    errors = kinds.get("llm_error", 0)
    out.update({
        "answers": answers,
        "paid_answers": sum(v for k, v in by_provider.items() if k in paid_names),
        "by_provider": by_provider,
        "tools_run": kinds.get("tool", 0),
        "switches": kinds.get("llm_failover", 0),
        "errors": errors,
        "approvals": kinds.get("approval_requested", 0),
        "reliability": round(100 * answers / (answers + errors)) if answers + errors else 100,
    })
    return out


# ------------------------------------------------------------------ reminders
@app.get("/api/reminders")
def reminders(user: User = Depends(current_user)):
    with SessionLocal() as s:
        rows = s.scalars(select(Reminder).where(Reminder.status == "scheduled", Reminder.user_id == user.id)
                         .order_by(Reminder.due_at)).all()
    return [{"id": r.id, "text": r.text, "due_at": r.due_at} for r in rows]


@app.get("/api/notifications")
def notifications(user: User = Depends(current_user)):
    """Polled by every open device of this user; returns their reminders that are due. A routine (repeating
    reminder) is handed out once and moves on to its next time; its task is carried out by the device that got it."""
    now = utcnow()
    out = []
    with SessionLocal() as s:
        rows = s.scalars(select(Reminder).where(Reminder.status.in_(["scheduled", "fired"]), Reminder.user_id == user.id,
                                                Reminder.due_at <= now)).all()
        for r in rows:
            out.append({"id": r.id, "text": r.text, "due_at": r.due_at, "task": r.task, "repeat": r.repeats})
            if r.repeats:
                r.due_at = tools.next_occurrence(r.due_at, r.repeats, now)
            else:
                r.status = "fired"
        s.commit()
    return out


@app.post("/api/reminders/{rem_id}/done")
def reminder_done(rem_id: int, user: User = Depends(current_user)):
    with SessionLocal() as s:
        r = s.get(Reminder, rem_id)
        if r and r.user_id == user.id and not r.repeats:  # a routine keeps running (cancel it by asking Simon)
            r.status = "done"
            s.commit()
    return {"ok": True}


# ------------------------------------------------------------------ voice
class TTSIn(BaseModel):
    text: str
    voice: str | None = None  # an edge-tts voice name (overrides everything)
    lang: str | None = None  # picks a native voice: German text needs a German voice (no English accent)
    voice_key: str | None = None  # the voice chosen in the app, e.g. "jens" or "standard"
    speed: float | None = None  # 0.82 calm, 0.9 normal, 1.0 brisk


@app.get("/api/voices")
def voices(user: User = Depends(current_user)):
    cfg = store.get_settings()
    return {**fish.catalogue(), "default_de": cfg["voice_de"], "default_en": cfg["voice_en"],
            "default_speed": cfg["speed"]}


# The live interpreter speaks more languages than German and English: a native standard voice each (edge-tts).
LANGUAGES = {"de": "German", "en": "English", "bn": "Bengali", "fr": "French", "es": "Spanish", "it": "Italian",
             "pt": "Portuguese", "nl": "Dutch", "pl": "Polish", "tr": "Turkish", "ru": "Russian", "uk": "Ukrainian",
             "ar": "Arabic", "hi": "Hindi", "ur": "Urdu", "zh": "Chinese (Mandarin, simplified)", "ja": "Japanese"}
OTHER_VOICES = {"bn": "bn-BD-PradeepNeural", "fr": "fr-FR-YvesNeural", "es": "es-ES-AlvaroNeural",
                "it": "it-IT-DiegoNeural", "pt": "pt-BR-AntonioNeural", "nl": "nl-NL-MaartenNeural",
                "pl": "pl-PL-MarekNeural", "tr": "tr-TR-AhmetNeural", "ru": "ru-RU-DmitryNeural",
                "uk": "uk-UA-OstapNeural", "ar": "ar-SA-HamedNeural", "hi": "hi-IN-MadhurNeural",
                "ur": "ur-PK-AsadNeural", "zh": "zh-CN-YunxiNeural", "ja": "ja-JP-KeitaNeural"}


@app.post("/api/tts")
async def tts(body: TTSIn, user: User = Depends(current_user)):
    """German and English: Fish Audio (free model), streamed as raw PCM so playback starts at once.
    Whenever Fish is not usable: the standard voice (edge-tts) as one MP3. Other languages (the interpreter):
    their native standard voice."""
    if not body.voice and body.lang in OTHER_VOICES:
        body.voice = OTHER_VOICES[body.lang]
    lang = settings.lang(body.lang)
    text = body.text[:4000] if body.voice else fish.pronounce(body.text[:4000], lang)
    cfg = store.get_settings()  # the administrator's defaults when the device has not chosen
    choice = fish.pick(lang, body.voice_key or cfg[f"voice_{lang}"])
    speed = fish.speed_of(body.speed or cfg["speed"])
    if not body.voice and choice["fish"] and fish.fish_enabled(lang):
        opened = await fish.fish_stream(text, lang, choice["fish"], speed)
        if opened:
            client, resp = opened

            async def pcm():
                try:
                    async for chunk in resp.aiter_bytes():
                        yield chunk
                finally:
                    await resp.aclose()
                    await client.aclose()

            return StreamingResponse(pcm(), media_type="audio/pcm", headers={
                "X-Sample-Rate": str(fish.SAMPLE_RATE), "X-TTS-Engine": "fish", "Cache-Control": "no-store"})
    audio = bytearray()
    rate = f"{round((speed - 1) * 100):+d}%"  # the same pace for the standard voice
    async for chunk in edge_tts.Communicate(text, body.voice or settings.voice_for(lang), rate=rate).stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
    return Response(bytes(audio), media_type="audio/mpeg", headers={"X-TTS-Engine": "edge"})


@app.post("/api/files")
async def upload_file(file: UploadFile = File(...), language: str | None = Form(None), user: User = Depends(current_user)):
    """A file attached in the chat: its text is read and kept for the conversation (no file storage)."""
    data = await file.read()
    if len(data) > files.MAX_BYTES:
        raise HTTPException(413, "The file is too big (at most 4 MB)")
    name = (file.filename or "file")[:200]
    try:
        kind, text = await asyncio.to_thread(files.extract, name, data, file.content_type or "")
    except Exception:
        raise HTTPException(400, "This file could not be read")
    service = ""
    if kind == "image":  # a vision model describes it once; any AI model can then answer about it
        text, service = await asyncio.to_thread(media.describe_image, data, file.content_type or "image/jpeg",
                                                settings.lang(language))
    text = text.strip()[:files.MAX_CHARS]
    with SessionLocal() as s:
        a = Attachment(user_id=user.id, name=name, kind=kind, size=len(data), text=text)
        s.add(a)
        s.commit()
    return {"id": a.id, "name": name, "kind": kind, "chars": len(text), "readable": bool(text) or kind == "image",
            "seen_by": service}


@app.get("/api/library")
def library(user: User = Depends(current_user)):
    """My files: the pictures and video clips Simon made for this user, and the files they attached."""
    with SessionLocal() as s:
        media_rows = s.execute(select(Picture.key, Picture.mime, Picture.prompt, Picture.created_at,
                                      func.length(Picture.data), Picture.name)
                               .where(Picture.user_id == user.id, Picture.mime != heygen.WORKING).order_by(Picture.id.desc()).limit(300)).all()
        files_rows = s.scalars(select(Attachment).where(Attachment.user_id == user.id)
                               .order_by(Attachment.id.desc()).limit(300)).all()
    shown = ("image/", "video/")
    return {
        "media": [{"key": k, "url": f"/api/media/{k}", "mime": m, "prompt": (p or "")[:300], "created_at": c, "size": n or 0}
                  for k, m, p, c, n, _ in media_rows if m.startswith(shown)],
        # files Simon made (PDF, Word, tables ...)
        "made": [{"key": k, "url": f"/api/media/{k}", "mime": m, "name": name or "Simon", "preview": (p or "")[:240],
                  "created_at": c, "size": n or 0} for k, m, p, c, n, name in media_rows if not m.startswith(shown)],
        "files": [{"id": a.id, "name": a.name, "kind": a.kind, "size": a.size, "created_at": a.created_at,
                   "preview": (a.text or "")[:240], "chars": len(a.text or "")} for a in files_rows],
    }


@app.delete("/api/library/media/{key}")
def delete_media(key: str, user: User = Depends(current_user)):
    with SessionLocal() as s:
        n = s.execute(delete(Picture).where(Picture.key == key, Picture.user_id == user.id)).rowcount
        s.commit()
    if not n:
        raise HTTPException(404, "Not found")
    return {"ok": True}


@app.get("/api/library/files/{file_id}/text")
def attachment_text(file_id: int, user: User = Depends(current_user)):
    """The full text Simon read from an attached file, to download as a .txt file."""
    with SessionLocal() as s:
        a = s.get(Attachment, file_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404, "Not found")
    base = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", a.name) or "file"
    return Response(content=(a.text or "").encode("utf-8"), media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(base + '.txt')}"})


@app.delete("/api/library/files/{file_id}")
def delete_attachment(file_id: int, user: User = Depends(current_user)):
    with SessionLocal() as s:
        n = s.execute(delete(Attachment).where(Attachment.id == file_id, Attachment.user_id == user.id)).rowcount
        s.commit()
    if not n:
        raise HTTPException(404, "Not found")
    return {"ok": True}


class SceneIn(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=900)
    shape: str = "portrait"


@app.get("/api/web/check")
async def web_check(url: str, user: User = Depends(current_user)):
    """Before the app's browser window opens a link: may the page be shown inside the app (and the player
    address of a YouTube or Vimeo video)? Pages that forbid it open in Safari instead."""
    if not re.match(r"https?://", url or "") or len(url) > 2000:
        raise HTTPException(400, "Give a web address")
    return await asyncio.to_thread(tools.frame_check, url)


@app.post("/api/video/picture")
async def video_picture(body: SceneIn, user: User = Depends(current_user)):
    """One picture for a scene of a video the app is producing (kept like every picture Simon makes)."""
    made = await asyncio.to_thread(media.generate_image, body.prompt, body.shape if body.shape in media.SHAPES else "portrait")
    if not made:
        raise HTTPException(503, "No free picture service is reachable right now")
    data, mime, service = made
    key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=key, user_id=user.id, prompt=body.prompt[:2000], mime=mime, data=data))
        s.commit()
    return {"url": f"/api/media/{key}", "service": service}


class ClipIn(BaseModel):
    picture: str = Field(..., max_length=300)  # the scene's picture: /api/media/<key> from /api/video/picture
    prompt: str = Field(..., min_length=3, max_length=900)
    seconds: float = 5
    shape: str = "portrait"


@app.post("/api/video/clip")
async def video_clip(body: ClipIn, user: User = Depends(current_user)):
    """Brings a scene's picture to life: a short AI video clip (free LTX-Video, see media.generate_clip).
    503 when no free video service delivered one in time; the app then keeps the moving picture."""
    key = body.picture.rstrip("/").split("/")[-1]
    with SessionLocal() as s:
        pic = s.scalars(select(Picture).where(Picture.key == key, Picture.user_id == user.id)).first()
        if not pic or not pic.mime.startswith("image/"):
            raise HTTPException(404, "Picture not found")
        data, mime = pic.data, pic.mime
    shape = body.shape if body.shape in media.CLIP_SIZES else "portrait"
    made = await asyncio.to_thread(media.generate_clip, data, mime, body.prompt, body.seconds, shape)
    if not made:
        raise HTTPException(503, "No free video service is available right now")
    clip, service = made
    new_key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=new_key, user_id=user.id, prompt=body.prompt[:2000], mime="video/mp4", data=clip))
        s.commit()
    log_activity("video_clip", f"Video clip created ({service})", user_id=user.id)
    return {"url": f"/api/media/{new_key}", "service": service}


class HeyGenIn(BaseModel):
    card_id: str = Field(..., min_length=6, max_length=40)
    picture: str = Field(..., max_length=300)  # /api/media/<key>: the person Simon made
    script: str = Field(..., min_length=3, max_length=heygen.MAX_SCRIPT)
    lang: str = Field("de", min_length=2, max_length=5)
    gender: str = "female"
    title: str = "Video"


def _heygen_state(key: str) -> dict:
    """{state: none | working | done | failed, url}. A finished video is stored in My files here."""
    with SessionLocal() as s:
        row = s.scalars(select(Picture).where(Picture.key == key)).first()
        if not row:
            return {"state": "none"}
        if row.mime != heygen.WORKING:
            return {"state": "done", "url": f"/api/media/{key}"}
        video_id = row.data[len(heygen.MARK):].decode()
        if not video_id:  # being started right now, or the server stopped in the middle of it
            made = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=utcnow().tzinfo)
            if utcnow() - made < timedelta(minutes=3):
                return {"state": "working"}
            s.delete(row)
            s.commit()
            return {"state": "none"}
        try:
            info = heygen.video(video_id)
        except heygen.HeyGenError as err:
            if err.code == "busy":
                return {"state": "working"}  # asked again in a few seconds
            log_activity("heygen_error", f"HeyGen: {err}", user_id=row.user_id)
            return {"state": "failed", "error": err.code}
        if info.get("status") == "failed":
            log_activity("heygen_error", f"HeyGen: {info.get('failure_message') or info.get('failure_code')}"[:300], user_id=row.user_id)
            s.delete(row)  # the button can be tapped again
            s.commit()
            return {"state": "failed", "error": "failed"}
        if info.get("status") != "completed" or not info.get("video_url"):
            return {"state": "working"}
        data = heygen.download(info["video_url"])
        if data:
            row.data = data
        row.mime = "video/mp4"
        s.commit()
    return {"state": "done", "url": f"/api/media/{key}"}


@app.post("/api/talk/heygen")
def heygen_start(body: HeyGenIn, user: User = Depends(current_user)):
    """The user tapped the paid button: HeyGen makes the talking video. One video per card, also on a second tap."""
    if not heygen.enabled():
        raise HTTPException(503, "key")
    key = heygen.row_key(user.id, body.card_id)
    state = _heygen_state(key)
    if state["state"] in ("working", "done"):
        return state
    with SessionLocal() as s:
        pic = s.scalars(select(Picture).where(Picture.key == body.picture.rstrip("/").split("/")[-1],
                                              Picture.user_id == user.id)).first()
        if not pic or not pic.mime.startswith("image/"):
            raise HTTPException(404, "Picture not found")
        image, mime = pic.data, pic.mime
        used = s.scalar(select(func.count(ActivityLog.id)).where(
            ActivityLog.kind == "heygen_started", ActivityLog.created_at > utcnow() - timedelta(days=1)))
        if used >= settings.heygen_daily_limit:
            raise HTTPException(429, "limit")
        s.add(Picture(key=key, user_id=user.id, prompt=(body.title or "Video")[:2000], mime=heygen.WORKING, data=heygen.MARK))
        try:
            s.commit()  # claimed first: two taps at the same moment start one video
        except IntegrityError:
            return {"state": "working"}
    try:
        video_id = heygen.start(image, mime, body.script, body.lang[:2].lower(),
                                "male" if body.gender == "male" else "female", body.title)
    except Exception as err:
        with SessionLocal() as s:
            s.execute(delete(Picture).where(Picture.key == key))
            s.commit()
        log_activity("heygen_error", f"HeyGen: {type(err).__name__}: {err}"[:300], user_id=user.id)
        raise HTTPException(502, err.code if isinstance(err, heygen.HeyGenError) else "failed")
    with SessionLocal() as s:
        row = s.scalars(select(Picture).where(Picture.key == key)).first()
        row.data = heygen.MARK + video_id.encode()
        s.commit()
    log_activity("heygen_started", f"HeyGen video started (about ${heygen.estimate(body.script):.2f})",
                 {"video_id": video_id}, user_id=user.id)
    return {"state": "working"}


@app.get("/api/talk/heygen/{card_id}")
def heygen_state(card_id: str, user: User = Depends(current_user)):
    return _heygen_state(heygen.row_key(user.id, card_id)) if heygen.enabled() else {"state": "none"}


@app.post("/api/media/upload")
async def media_upload(file: UploadFile = File(...), name: str = Form(""), user: User = Depends(current_user)):
    """A video the app made (talking video): kept in My files like Simon's pictures."""
    data = await file.read()
    if len(data) > files.MAX_BYTES:
        raise HTTPException(413, "The video is too big (at most 4 MB per part)")
    mime = (file.content_type or "video/mp4").split(";")[0]
    if not mime.startswith(("video/", "image/")):
        raise HTTPException(400, "Only videos and pictures")
    key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=key, user_id=user.id, prompt=(name or "Video")[:2000], mime=mime, data=data))
        s.commit()
    return {"url": f"/api/media/{key}", "key": key}


@app.get("/api/media/{key}")
def media_file(key: str):
    """A picture Simon created (public by its unguessable key, so it also works in <img> and downloads)."""
    with SessionLocal() as s:
        pic = s.scalars(select(Picture).where(Picture.key == key)).first()
    if not pic:
        raise HTTPException(404, "Not found")
    if pic.data.startswith(heygen.MARK):  # a big HeyGen video stays there; its links expire, so always a fresh one
        try:
            url = heygen.video(pic.data[len(heygen.MARK):].decode()).get("video_url")
        except heygen.HeyGenError:
            url = None
        if not url:
            raise HTTPException(404, "Not ready")
        return RedirectResponse(url, 307, headers={"Cache-Control": "no-store"})
    if pic.name:  # a file Simon made: downloaded under its own name
        disposition = f"attachment; filename*=UTF-8''{quote(pic.name)}"
    else:
        disposition = f'inline; filename="simon-{pic.id}.{pic.mime.split("/")[-1]}"'
    return Response(content=pic.data, media_type=pic.mime, headers={
        "Cache-Control": "private, max-age=31536000, immutable", "Content-Disposition": disposition})


# Speech-to-text: free limits run out quickly in a conversation (every sentence is one request), so there are
# several ways in turn: Groq Whisper turbo and Whisper large (each with its own free limit), then Gemini.
# A way that answered "too many requests" is skipped for a minute.
_stt_resting: dict[str, float] = {}


def _stt_ways() -> list[tuple[str, object, str]]:
    from openai import OpenAI
    ways = []
    if settings.freellmapi_key:
        ways.append(("freellmapi", OpenAI(base_url=settings.freellmapi_url, api_key=settings.freellmapi_key, timeout=30), settings.stt_model))
    if settings.groq_api_key:
        groq = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=settings.groq_api_key, timeout=30, max_retries=0)
        for model in dict.fromkeys(["whisper-large-v3-turbo", settings.stt_model, "whisper-large-v3"]):
            ways.append((f"groq:{model}", groq, model))
    if settings.gemini_api_key:
        gem = OpenAI(base_url="https://generativelanguage.googleapis.com/v1beta/openai/", api_key=settings.gemini_api_key,
                     timeout=30, max_retries=0)
        ways.append(("gemini", gem, settings.gemini_model))
    return ways


def _whisper(client, model: str, name: str, data: bytes, lang: str) -> dict:
    if lang in ("de", "en"):
        # the user may speak German or English whatever the app's language: Whisper finds out which one; only
        # when it guesses a third language (short or unclear speech) is it asked again in the app's language
        result = client.audio.transcriptions.create(model=model, file=(name, data), response_format="verbose_json")
        heard = str(getattr(result, "language", "") or "").lower()
        if heard in ("german", "english", "de", "en"):
            return {"text": result.text, "language": "de" if heard.startswith(("de", "ge")) else "en"}
    result = client.audio.transcriptions.create(model=model, file=(name, data), language=lang)
    return {"text": result.text, "language": lang}


def _gemini_stt(client, model: str, name: str, data: bytes, lang: str) -> dict:
    import base64
    fmt = "wav" if name.endswith(".wav") or data[:4] == b"RIFF" else "mp3"
    answer = client.chat.completions.create(model=model, temperature=0, messages=[{"role": "user", "content": [
        {"type": "text", "text": f"Write down exactly what is said in this recording, word for word, in the language "
                                 f"it is spoken in (usually {LANGUAGES.get(lang, 'German')} or English). Output only "
                                 f"the words, nothing else. If nobody speaks, output nothing."},
        {"type": "input_audio", "input_audio": {"data": base64.b64encode(data).decode(), "format": fmt}}]}])
    text = (answer.choices[0].message.content or "").strip().strip('"')
    if text.lower() in ("nothing", "nichts", "(nothing)", "[no speech]", "..."):
        text = ""
    return {"text": text, "language": lang}


@app.post("/api/stt")
async def stt(file: UploadFile = File(...), language: str | None = Form(None), user: User = Depends(current_user)):
    """Speech-to-text for the conversation (and for browsers without built-in recognition)."""
    ways = _stt_ways()
    if not ways:
        raise HTTPException(503, "Speech-to-text needs a Groq or Gemini key")
    data = await file.read()
    lang = language if language in LANGUAGES else settings.lang(language)
    name = file.filename or "audio.webm"
    now = time.time()
    ready = [w for w in ways if _stt_resting.get(w[0], 0) <= now] or ways  # all resting: try them anyway
    problems = []
    for key, client, model in ready:
        try:
            if key == "gemini":
                return await asyncio.to_thread(_gemini_stt, client, model, name, data, lang)
            return await asyncio.to_thread(_whisper, client, model, name, data, lang)
        except Exception as err:  # limit reached or service down: the next way
            text = str(err)
            busy = "429" in text or "rate" in text.lower() or "quota" in text.lower()
            _stt_resting[key] = time.time() + (60 if busy else 20)
            problems.append(f"{key}: {text[:160]}")
    log_activity("error", "Speech-to-text failed: " + " | ".join(problems)[:1500], user_id=user.id)
    raise HTTPException(502, "Speech-to-text is not reachable right now")


class TranslateIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    source: str
    target: str


@app.post("/api/translate")
async def translate(body: TranslateIn, user: User = Depends(current_user)):
    """The live interpreter: one spoken sentence from one language into the other (free AI models)."""
    if body.source not in LANGUAGES or body.target not in LANGUAGES:
        raise HTTPException(400, "Language not supported")
    messages = [
        {"role": "system", "content": (
            f"You are a professional live interpreter. Translate what the user says from {LANGUAGES[body.source]} "
            f"into {LANGUAGES[body.target]}. It is spoken language: keep the meaning, tone and politeness, use "
            f"natural everyday {LANGUAGES[body.target]}, and fix obvious speech-recognition errors. Reply with the "
            "translation only: no quotes, no notes, no explanation. Never answer the content yourself.")},
        {"role": "user", "content": body.text},
    ]
    try:
        resp, provider = await asyncio.to_thread(router.complete, messages, light=True, max_tokens=1200)
    except Exception:
        raise HTTPException(503, "No free AI model is available right now. Please try again in a moment.")
    text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().strip('"„“').strip()
    if not text:
        raise HTTPException(503, "The translation came back empty. Please try again.")
    return {"text": text, "provider": provider.name}


# ------------------------------------------------------------------ administration
class UserIn(BaseModel):
    username: str
    password: str
    display_name: str = ""
    role: str = "user"


class UserPatch(BaseModel):
    display_name: str | None = None
    role: str | None = None
    active: bool | None = None
    password: str | None = None


def _admins_left(s, without: int) -> int:
    return s.scalar(select(func.count(User.id)).where(User.role == "admin", User.active.is_(True), User.id != without)) or 0


@app.get("/api/admin/users")
def admin_list_users(admin: User = Depends(admin_user)):
    with SessionLocal() as s:
        users = s.scalars(select(User).order_by(User.created_at)).all()
        convs = dict(s.execute(select(Conversation.user_id, func.count(Conversation.id)).group_by(Conversation.user_id)).all())
        mems = dict(s.execute(select(Memory.user_id, func.count(Memory.id)).group_by(Memory.user_id)).all())
    return [{**public(u), "conversations": convs.get(u.id, 0), "memories": mems.get(u.id, 0)} for u in users]


@app.post("/api/admin/users")
def admin_create_user(body: UserIn, admin: User = Depends(admin_user)):
    return public(create_user(body.username, body.password, body.display_name, body.role))


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, body: UserPatch, admin: User = Depends(admin_user)):
    with SessionLocal() as s:
        u = s.get(User, user_id)
        if not u:
            raise HTTPException(404, "User not found")
        losing_admin = (body.role == "user" and u.role == "admin") or (body.active is False and u.role == "admin")
        if losing_admin and _admins_left(s, u.id) == 0:
            raise HTTPException(400, "At least one active administrator must remain")
        if body.display_name is not None:
            u.display_name = body.display_name.strip()[:120] or u.username
        if body.role in ("admin", "user"):
            u.role = body.role
        if body.active is not None:
            u.active = body.active
        if body.password:
            u.password_hash = hash_password(valid_password(body.password))
        s.commit()
        return public(u)


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, admin: User = Depends(admin_user)):
    """Deletes the account and everything that belongs to it (conversations, memory, reminders)."""
    if user_id == admin.id:
        raise HTTPException(400, "You cannot delete your own account")
    with SessionLocal() as s:
        u = s.get(User, user_id)
        if not u:
            raise HTTPException(404, "User not found")
        if u.role == "admin" and _admins_left(s, u.id) == 0:
            raise HTTPException(400, "At least one active administrator must remain")
        conv_ids = select(Conversation.id).where(Conversation.user_id == user_id)
        s.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))
        for model in (Conversation, Memory, Reminder, PendingAction, ActivityLog, WikiPage, Attachment):
            s.execute(delete(model).where(model.user_id == user_id))
        s.delete(u)
        s.commit()
    return {"deleted": True}


@app.get("/api/admin/settings")
def admin_get_settings(admin: User = Depends(admin_user)):
    return {"settings": store.get_settings(), "voices": fish.catalogue()}


@app.put("/api/admin/settings")
def admin_save_settings(body: dict, admin: User = Depends(admin_user)):
    try:
        return {"settings": store.save_settings(body), "voices": fish.catalogue()}
    except ValueError as err:
        raise HTTPException(400, str(err))


# ------------------------------------------------------------------ administration: AI models
# Ready-made entries for the "add model" form (any OpenAI-compatible service works; the key comes from its website).
MODEL_PRESETS = [
    {"id": "nvidia", "name": "NVIDIA Build", "base_url": "https://integrate.api.nvidia.com/v1",
     "model": "openai/gpt-oss-120b", "key_url": "https://build.nvidia.com", "free": True},
    {"id": "freellmapi", "name": "FreeLLMAPI (own server)", "base_url": "http://127.0.0.1:3001/v1",
     "model": "auto", "key_url": "https://github.com/tashfeenahmed/freellmapi", "free": True,
     "hint": "the key starts with freellmapi-"},
    {"id": "openrouter", "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
     "model": "", "key_url": "https://openrouter.ai/keys", "free": True, "hint": "free models end in :free"},
    {"id": "groq", "name": "Groq", "base_url": "https://api.groq.com/openai/v1",
     "model": "openai/gpt-oss-120b", "key_url": "https://console.groq.com/keys", "free": True},
    {"id": "cerebras", "name": "Cerebras", "base_url": "https://api.cerebras.ai/v1",
     "model": "gpt-oss-120b", "key_url": "https://cloud.cerebras.ai", "free": True},
    {"id": "gemini", "name": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
     "model": "gemini-flash-lite-latest", "key_url": "https://aistudio.google.com/apikey", "free": True},
    {"id": "mistral", "name": "Mistral", "base_url": "https://api.mistral.ai/v1",
     "model": "mistral-small-latest", "key_url": "https://console.mistral.ai/api-keys", "free": True},
    {"id": "openai", "name": "OpenAI (paid)", "base_url": "https://api.openai.com/v1",
     "model": "", "key_url": "https://platform.openai.com/api-keys", "free": False, "hint": "a model name from platform.openai.com"},
    {"id": "anthropic", "name": "Anthropic Claude (paid)", "base_url": "https://api.anthropic.com/v1/",
     "model": "claude-sonnet-5-5", "key_url": "https://console.anthropic.com/settings/keys", "free": False},
    {"id": "ollama", "name": "Ollama (own server)", "base_url": "http://127.0.0.1:11434/v1",
     "model": "", "key_url": "", "free": True, "hint": "a model installed with ollama pull"},
    {"id": "lmstudio", "name": "LM Studio (own server)", "base_url": "http://127.0.0.1:1234/v1",
     "model": "", "key_url": "", "free": True, "hint": "the model loaded in LM Studio, e.g. Spark-X2.5-4B"},
    {"id": "custom", "name": "", "base_url": "", "model": "", "key_url": "", "free": True},
]


class ModelIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    base_url: str = Field(..., min_length=8, max_length=300)
    api_key: str = Field("", max_length=500)
    model: str = Field(..., min_length=1, max_length=160)
    paid: bool = False  # paid models are only used after the user approved it in the app
    first: bool = False  # try before the built-in models
    vision: bool = False  # can read pictures: also used to describe attached images
    cost_note: str = Field("", max_length=120)


class ModelPatch(BaseModel):
    enabled: bool | None = None
    first: bool | None = None


class ModelTest(BaseModel):
    key: str | None = None  # an existing model ...
    base_url: str | None = None  # ... or one that is about to be added
    api_key: str = ""
    model: str | None = None


def _model_rows() -> list[dict]:
    rows = []
    for p in router.everything():
        rows.append({"key": p.key, "name": p.name, "model": p.model, "base_url": p.base_url, "paid": p.paid,
                     "custom": p.custom, "first": p.first, "vision": p.vision, "enabled": router.is_on(p),
                     "key_hint": f"…{p.api_key[-4:]}" if p.custom and len(p.api_key) >= 8 else "",
                     "ok_count": p.ok_count, "fail_count": p.fail_count, "last_error": p.last_error,
                     "cooling_down": p.cooldown_until > time.time()})
    return rows


def _clean_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", url):
        raise HTTPException(400, "The address must start with http:// or https://")
    return url


@app.get("/api/admin/models")
def admin_models(admin: User = Depends(admin_user)):
    router.refresh(force=True)
    return {"models": _model_rows(), "presets": MODEL_PRESETS, "paid_auto": store.get_models()["paid_auto"]}


class ModelOptions(BaseModel):
    paid_auto: bool  # paid models may be used without asking each time (a subscription or credit is active)


@app.put("/api/admin/models/options")
def admin_model_options(body: ModelOptions, admin: User = Depends(admin_user)):
    cfg = store.get_models()
    cfg["paid_auto"] = body.paid_auto
    store.save_models(cfg)
    router.refresh(force=True)
    log_activity("admin", f"Paid models without asking: {'on' if body.paid_auto else 'off'}", user_id=admin.id)
    return {"paid_auto": body.paid_auto}


@app.post("/api/admin/models")
def admin_add_model(body: ModelIn, admin: User = Depends(admin_user)):
    router.refresh(force=True)
    name = body.name.strip()
    if any(p.name.lower() == name.lower() for p in router.everything()):
        raise HTTPException(409, "A model with this name exists already")
    cfg = store.get_models()
    cfg["custom"].append({"id": secrets.token_hex(4), "name": name, "base_url": _clean_url(body.base_url),
                          "api_key": body.api_key.strip(), "model": body.model.strip(), "paid": body.paid,
                          "first": body.first, "vision": body.vision, "cost_note": body.cost_note.strip()})
    store.save_models(cfg)
    router.refresh(force=True)
    log_activity("admin", f"AI model added: {name} ({body.model.strip()})", user_id=admin.id)
    return {"models": _model_rows()}


@app.patch("/api/admin/models/{key}")
def admin_change_model(key: str, body: ModelPatch, admin: User = Depends(admin_user)):
    router.refresh(force=True)
    every = router.everything()
    if key not in {p.key for p in every}:
        raise HTTPException(404, "Unknown model")
    cfg = store.get_models()
    if body.enabled is not None:
        off = set(cfg["off"])
        if body.enabled:
            off.discard(key)
        else:
            off.add(key)
            if not any(p.key not in off and not p.paid for p in every):
                raise HTTPException(400, "At least one free model must stay switched on")
        cfg["off"] = sorted(off)
    if body.first is not None:
        for c in cfg["custom"]:
            if f"c:{c['id']}" == key:
                c["first"] = body.first
    store.save_models(cfg)
    router.refresh(force=True)
    return {"models": _model_rows()}


@app.delete("/api/admin/models/{key}")
def admin_delete_model(key: str, admin: User = Depends(admin_user)):
    if not key.startswith("c:"):
        raise HTTPException(400, "Models from the server configuration can only be switched off")
    cfg = store.get_models()
    left = [c for c in cfg["custom"] if f"c:{c['id']}" != key]
    if len(left) == len(cfg["custom"]):
        raise HTTPException(404, "Unknown model")
    gone = next(c for c in cfg["custom"] if f"c:{c['id']}" == key)
    store.save_models({"custom": left, "off": [k for k in cfg["off"] if k != key]})
    router.refresh(force=True)
    log_activity("admin", f"AI model removed: {gone['name']}", user_id=admin.id)
    return {"models": _model_rows()}


@app.get("/api/admin/models/available")
def models_available(admin: User = Depends(admin_user)):
    """Which models each configured provider offers this account right now (to replace retired ones)."""
    out = {}
    seen = set()
    for p in router.everything():
        if p.custom or p.base_url in seen:
            continue
        seen.add(p.base_url)
        try:
            ids = sorted(m.id for m in p.client().models.list())
            out[p.name] = {"ok": True, "models": ids[:200]}
        except Exception as err:
            out[p.name] = {"ok": False, "error": f"{type(err).__name__}: {err}"[:300]}
    return out


@app.post("/api/admin/models/test")
async def admin_test_model(body: ModelTest, admin: User = Depends(admin_user)):
    if body.key:
        p = next((p for p in router.everything() if p.key == body.key), None)
        if not p:
            raise HTTPException(404, "Unknown model")
        return await asyncio.to_thread(test_model, p.base_url, p.api_key, p.model, p.client())
    if not body.base_url or not body.model:
        raise HTTPException(400, "Address and model are needed")
    return await asyncio.to_thread(test_model, _clean_url(body.base_url), body.api_key.strip(), body.model.strip())


# ------------------------------------------------------------------ administration: voices
class VoiceIn(BaseModel):
    lang: str
    name: str = Field(..., min_length=1, max_length=30)
    fish: str = Field(..., min_length=32, max_length=300)  # the Fish Audio voice id, or its page address


def _builtin_voices() -> list:
    """Every built-in voice (not the standard fallback voice), and whether the administrator deleted it."""
    hidden = set(store.get_hidden_voices())
    return [{"lang": lang, "key": v["key"], "name": v["name"], "hidden": f"{lang}:{v['key']}" in hidden}
            for lang, voices in fish.VOICES.items() for v in voices if v["key"] != "standard"]


def _voices_answer() -> dict:
    fish.forget_added_voices()
    return {"added": store.get_custom_voices(), "builtin": _builtin_voices(), "voices": fish.catalogue()}


@app.get("/api/admin/voices")
def admin_voices(admin: User = Depends(admin_user)):
    return {"added": store.get_custom_voices(), "builtin": _builtin_voices()}


@app.post("/api/admin/voices/{lang}/{key}/restore")
def admin_restore_voice(lang: str, key: str, admin: User = Depends(admin_user)):
    store.save_hidden_voices([h for h in store.get_hidden_voices() if h != f"{lang}:{key}"])
    return _voices_answer()


@app.post("/api/admin/voices")
async def admin_add_voice(body: VoiceIn, admin: User = Depends(admin_user)):
    if body.lang not in ("de", "en"):
        raise HTTPException(400, "Language must be de or en")
    m = re.search(r"[0-9a-f]{32}", body.fish.lower())
    if not m:
        raise HTTPException(400, "Please paste the Fish Audio voice id or the address of its page")
    voice_id = m.group(0)
    if settings.fish_audio_key:  # check that the voice exists (reading the voice list costs nothing)
        import httpx
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(f"https://api.fish.audio/model/{voice_id}",
                                 headers={"Authorization": f"Bearer {settings.fish_audio_key}"})
        if r.status_code == 404:
            raise HTTPException(400, "Fish Audio does not know this voice id")
    added = store.get_custom_voices()
    if any(v["fish"] == voice_id and v["lang"] == body.lang for v in added) or any(
            v["fish"] == voice_id for v in fish.VOICES[body.lang]):
        raise HTTPException(409, "This voice is in the list already")
    added.append({"lang": body.lang, "key": f"v{voice_id[:10]}", "name": body.name.strip(), "fish": voice_id})
    store.save_custom_voices(added)
    fish.forget_added_voices()
    log_activity("admin", f"Voice added: {body.name.strip()} ({body.lang})", user_id=admin.id)
    return {"added": added, "voices": fish.catalogue()}


@app.delete("/api/admin/voices/{key}")
def admin_delete_voice(key: str, lang: str | None = None, admin: User = Depends(admin_user)):
    """Deletes a voice from the list: an added one for good; a built-in one is hidden (it can be restored)."""
    added = store.get_custom_voices()
    left = [v for v in added if v["key"] != key]
    if len(left) != len(added):
        store.save_custom_voices(left)
    else:
        found = [(lg, v) for lg, voices in fish.VOICES.items() for v in voices
                 if v["key"] == key and key != "standard" and (not lang or lg == lang)]
        if not found:
            raise HTTPException(404, "Unknown voice")
        store.save_hidden_voices(store.get_hidden_voices() + [f"{lg}:{key}" for lg, _ in found])
    fish.forget_added_voices()
    cfg = store.get_settings()  # a removed default voice: the first voice left becomes the default
    reset = {}
    for setting, lg in (("voice_de", "de"), ("voice_en", "en")):
        if cfg[setting] == key:
            fish.forget_added_voices()
            reset[setting] = fish.all_voices()[lg][0]["key"]
    if reset:
        store.save_settings(reset)
    return _voices_answer()


# ------------------------------------------------------------------ Simon's prompts
class PromptIn(BaseModel):
    kind: str  # setup (this chat) | personality | behavior (this user)
    text: str = Field("", max_length=store.PROMPT_CHARS)
    conversation_id: int | None = None


@app.get("/api/prompts")
def get_prompts(conversation_id: int | None = None, user: User = Depends(current_user)):
    setup = ""
    if conversation_id:
        with SessionLocal() as s:
            conv = s.get(Conversation, conversation_id)
            if conv and conv.user_id == user.id:
                setup = conv.setup or ""
    return {**store.get_prompts(user.id), "setup": setup}


@app.put("/api/prompts")
def put_prompt(body: PromptIn, user: User = Depends(current_user)):
    """Session Setup belongs to one chat (a new chat is started when there is none yet); Personality and
    Behavior to the user."""
    if body.kind not in ("setup", "personality", "behavior"):
        raise HTTPException(400, "kind must be setup, personality or behavior")
    conv_id = body.conversation_id
    if body.kind == "setup":
        from .agent import ensure_conversation
        conv_id = ensure_conversation(conv_id, "", user.id)
        with SessionLocal() as s:
            conv = s.get(Conversation, conv_id)
            conv.setup = body.text.strip() or None
            s.commit()
    else:
        store.save_prompt(user.id, body.kind, body.text)
    return {**get_prompts(conv_id, user), "conversation_id": conv_id}


# ------------------------------------------------------------------ frontend
_dist = Path(__file__).resolve().parent.parent / settings.frontend_dist
if _dist.is_dir():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        file = (_dist / path).resolve()
        if path and file.is_file() and _dist.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(_dist / "index.html")
