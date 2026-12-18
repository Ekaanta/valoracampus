"""Database models. Everything SIMON knows lives here, so every device sees the same state."""
import os
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, LargeBinary, String, Text, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

from .config import settings

# Serverless functions (Vercel) are frozen between requests, so pooled connections go stale.
_pool = {"poolclass": NullPool} if os.environ.get("VERCEL") else {"pool_pre_ping": True}
engine = create_engine(settings.database_url, **_pool)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    """A person using Simon. Each user has their own conversations, memory and reminders."""
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(120), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="user")  # admin | user
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Setting(Base):
    """Settings the administrator changes in the app (keys starting with _ are internal)."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | float | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)  # owner (None = system)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # long conversations: a running summary of the messages older than the ones sent with each request
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_upto: Mapped[int | None] = mapped_column(nullable=True)  # last message id included in the summary
    # the chat's short-term memory: facts, figures, decisions and open tasks of this conversation (kept forever)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # the chat's Session Setup: how Simon works in this conversation (written by the user or by Simon)
    setup: Mapped[str | None] = mapped_column(Text, nullable=True)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # UI cards (charts, links, approvals)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Attachment(Base):
    """A file attached in the chat. Only its text is kept, so no file storage is needed."""
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))  # pdf | docx | text | image | other
    size: Mapped[int] = mapped_column(default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Picture(Base):
    """A picture Simon created. Served at /api/media/<key> (the key cannot be guessed)."""
    __tablename__ = "pictures"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    prompt: Mapped[str] = mapped_column(Text, default="")
    mime: Mapped[str] = mapped_column(String(120), default="image/jpeg")
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)  # a file Simon made (create_file): its name
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Memory(Base):
    """Long-term facts about the user. Viewable, editable and deletable from the UI."""
    __tablename__ = "memories"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)  # owner (None = system)
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(50), default="other")
    source: Mapped[str] = mapped_column(String(50), default="auto")  # auto | user | tool
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WikiPage(Base):
    """The user's knowledge wiki (LLM Wiki): interlinked Markdown pages Simon writes and keeps up to date.

    Sources (files, chats, web pages) stay unchanged; the pages hold what was learned from them;
    the schema (instructions) says how Simon organises the pages.
    """
    __tablename__ = "wiki_pages"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)
    slug: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(30), default="topic")  # topic | entity | concept | comparison | answer
    links: Mapped[list | None] = mapped_column(JSON, nullable=True)  # slugs of related pages
    sources: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [{"type": "file|chat|web", "id", "name"}]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ActivityLog(Base):
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)  # owner (None = system)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(50))
    summary: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class PendingAction(Base):
    """A sensitive action (money, publishing, deleting...) waiting for explicit confirmation."""
    __tablename__ = "pending_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)  # owner (None = system)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    conversation_id: Mapped[int | None] = mapped_column(nullable=True)
    tool: Mapped[str] = mapped_column(String(100))
    args: Mapped[dict] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|done|failed|rejected
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Reminder(Base):
    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(nullable=True, index=True)  # owner (None = system)
    text: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled|fired|done|cancelled
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # routines: a repeating reminder (daily | weekdays | weekly) and/or a request Simon carries out when it is due
    repeats: Mapped[str | None] = mapped_column(String(20), nullable=True)
    task: Mapped[str | None] = mapped_column(Text, nullable=True)


OWNED = ("conversations", "memories", "activity_log", "pending_actions", "reminders")


def init_db() -> None:
    Base.metadata.create_all(engine)
    _migrate()


def _migrate() -> None:
    """Adds columns that older databases do not have yet. Never deletes data."""
    existing = inspect(engine)
    with engine.begin() as conn:
        have = {c["name"] for c in existing.get_columns("conversations")}
        for column, kind in (("summary", "TEXT"), ("summary_upto", "INTEGER"), ("notes", "TEXT"), ("setup", "TEXT")):
            if column not in have:
                conn.execute(text(f"ALTER TABLE conversations ADD COLUMN {column} {kind}"))
        have = {c["name"] for c in existing.get_columns("reminders")}
        for column, kind in (("repeats", "VARCHAR(20)"), ("task", "TEXT")):
            if column not in have:
                conn.execute(text(f"ALTER TABLE reminders ADD COLUMN {column} {kind}"))
        have = {c["name"]: c for c in existing.get_columns("pictures")}
        if "name" not in have:  # files Simon makes (PDF, Word ...) are kept with the pictures
            conn.execute(text("ALTER TABLE pictures ADD COLUMN name VARCHAR(200)"))
        if engine.dialect.name == "postgresql" and getattr(have["mime"]["type"], "length", 120) < 120:
            conn.execute(text("ALTER TABLE pictures ALTER COLUMN mime TYPE VARCHAR(120)"))
        for table in OWNED:
            if "user_id" not in {c["name"] for c in existing.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER"))
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_user_id ON {table} (user_id)"))


def log_activity(kind: str, summary: str, detail: dict | None = None, user_id: int | None = None) -> None:
    with SessionLocal() as s:
        s.add(ActivityLog(kind=kind, summary=summary[:2000], detail=detail, user_id=user_id))
        s.commit()
