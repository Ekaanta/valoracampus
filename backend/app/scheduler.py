"""Work that goes on while the app is closed (only on an own server: SIMON_SCHEDULER=1, never on Vercel).

Open devices pick up due reminders every 20 seconds. A routine with a task (for example "every morning at 7:
give me my briefing") that no device has picked up a minute after it was due is carried out here on the
server: Simon answers it in a new conversation, so the result is waiting when the app is opened again, and the
Activity page shows it.
"""
from __future__ import annotations

import os
import threading
import time
import traceback
from datetime import timedelta

from sqlalchemy import select

from .db import Reminder, SessionLocal, User, log_activity, utcnow

CHECK_SECONDS = 30
GRACE = timedelta(seconds=60)  # devices poll every 20 s: after a minute nobody has the app open

_started = False


def enabled() -> bool:
    return os.environ.get("SIMON_SCHEDULER", "").strip() in ("1", "true", "yes")


def _claim_due() -> list[dict]:
    """Takes the due routines nobody picked up, and moves them on at once (so no device runs them as well)."""
    from .tools import next_occurrence
    now = utcnow()
    out = []
    with SessionLocal() as s:
        rows = s.scalars(select(Reminder).where(Reminder.status == "scheduled", Reminder.task.is_not(None),
                                                Reminder.due_at <= now - GRACE)).all()
        for r in rows:
            out.append({"id": r.id, "task": r.task, "text": r.text, "user_id": r.user_id})
            if r.repeats:
                r.due_at = next_occurrence(r.due_at, r.repeats, now)
            else:
                r.status = "done"
        s.commit()
    return out


def _run(job: dict) -> None:
    from .agent import ensure_conversation, run_turn
    with SessionLocal() as s:
        user = s.get(User, job["user_id"]) if job["user_id"] else None
        name = (user.display_name or user.username) if user else "the user"
        username = user.username if user else ""
    conv_id = ensure_conversation(None, f"Routine: {job['task']}"[:60], job["user_id"])
    answer = ""
    for event in run_turn(conv_id, job["task"], user_id=job["user_id"], user_name=name, username=username):
        if event.get("type") == "token":
            answer += event.get("text", "")
    log_activity("routine", f"Routine carried out while the app was closed: {job['text'][:200]}",
                 {"conversation_id": conv_id, "answer": answer[:500]}, user_id=job["user_id"])


def _loop() -> None:
    time.sleep(10)  # let the server start first
    while True:
        try:
            for job in _claim_due():
                try:
                    _run(job)
                except Exception:
                    traceback.print_exc()
        except Exception:  # database briefly unreachable: try again next round
            traceback.print_exc()
        time.sleep(CHECK_SECONDS)


def start() -> None:
    global _started
    if _started or not enabled():
        return
    _started = True
    threading.Thread(target=_loop, name="simon-scheduler", daemon=True).start()
    print("[SIMON] background scheduler is running")
