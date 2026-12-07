"""Free-first LLM router.

Order: FreeLLMAPI (which itself rotates across many free cloud providers)
-> Ollama (local model on the server) -> paid provider ONLY after the user approved it.

A provider that fails is put on a short cooldown and the next one is tried.
Every failover is written to the activity log.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

import httpx
from openai import OpenAI, RateLimitError

from .config import settings
from .db import log_activity

COOLDOWN_SECONDS = 60
GONE_SECONDS = 6 * 3600  # a model the provider does not offer (404 / decommissioned) is skipped for hours
MAX_WAIT = 20  # a rate limit that resets within this many seconds is waited out once instead of failing


@dataclass
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str
    paid: bool = False
    cost_note: str = ""
    timeout: float = 90  # seconds to wait for the first byte before failing over
    keyless: bool = False  # the provider rejects any Authorization header (OVH anonymous tier)
    light: bool = False  # a small model: used first for background work such as memory extraction
    key: str = ""  # stable id: the name for built-in providers, "c:<id>" for models the administrator added
    custom: bool = False
    first: bool = False  # an added model the administrator wants tried before the built-in ones
    vision: bool = False  # an added model that can read pictures (used to describe attached images)
    sig: tuple = ()
    ok_count: int = 0
    fail_count: int = 0
    last_error: str = ""
    last_ok_at: float = 0.0
    cooldown_until: float = 0.0
    _client: OpenAI | None = field(default=None, repr=False)

    def client(self) -> OpenAI:
        if self._client is None:
            extra = {}
            if self.keyless:  # send no key at all: a dummy key is refused with 403
                extra["http_client"] = httpx.Client(timeout=self.timeout, event_hooks={
                    "request": [lambda request: request.headers.pop("Authorization", None)]})
            self._client = OpenAI(base_url=self.base_url, api_key=self.api_key or "none",
                                  timeout=self.timeout, max_retries=0, **extra)
        return self._client

    def status(self) -> dict:
        now = time.time()
        return {
            "key": self.key or self.name, "custom": self.custom,
            "name": self.name, "model": self.model, "paid": self.paid, "base_url": self.base_url,
            "ok_count": self.ok_count, "fail_count": self.fail_count, "last_error": self.last_error,
            "last_ok_at": self.last_ok_at or None,
            "cooling_down": self.cooldown_until > now,
            "cost_note": self.cost_note,
        }


class PaidApprovalRequired(Exception):
    def __init__(self, provider: Provider, reason: str):
        super().__init__(reason)
        self.provider = provider
        self.reason = reason

    def to_dict(self) -> dict:
        return {"provider": self.provider.name, "model": self.provider.model,
                "reason": self.reason, "cost_note": self.provider.cost_note or "unknown"}


class AllProvidersFailed(Exception):
    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after  # set when every provider was only rate-limited


def _retry_after(err: Exception) -> float | None:
    """Seconds until a rate limit resets (from the header or "try again in 8.36s"); None if not a rate limit."""
    if not (isinstance(err, RateLimitError) or getattr(err, "status_code", None) == 429):
        return None
    try:
        header = err.response.headers.get("retry-after")
        if header:
            return float(header)
    except Exception:
        pass
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", str(err))
    if m:
        return int(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
    return 30.0


def _gone(err: Exception) -> bool:
    """The model does not exist (any more) at this provider."""
    text = str(err).lower()
    return getattr(err, "status_code", None) == 404 or "decommissioned" in text or "model_not_found" in text


def _short(err: Exception) -> str:
    return f"{type(err).__name__}: {err}"[:300]


class LLMRouter:
    def __init__(self) -> None:
        self._custom: dict[str, Provider] = {}  # models the administrator added in the app
        self._order: list[str] = []
        self._off: set[str] = set()  # switched off by the administrator
        self._paid_auto = False  # the administrator allows paid models without asking (subscription / credit)
        self._synced = 0.0
        self.builtin: list[Provider] = []  # providers from the server configuration (.env / Vercel)
        if settings.freellmapi_key:
            # FreeLLMAPI does its own failover across free providers within ~45 s;
            # if it still has nothing by then, SIMON moves on to the local model.
            self.builtin.append(Provider("FreeLLMAPI", settings.freellmapi_url,
                                      settings.freellmapi_key, settings.freellmapi_model, timeout=50))
        cf_url = f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/v1"
        direct = [  # genuinely free tiers only (see docs/AI_PROVIDERS.md)
            ("Groq", "https://api.groq.com/openai/v1", settings.groq_api_key, settings.groq_model),
            ("Groq backup", "https://api.groq.com/openai/v1", settings.groq_api_key,
             settings.groq_backup_model if settings.groq_backup_model != settings.groq_model else ""),
            ("Cloudflare", cf_url, settings.cloudflare_api_token if settings.cloudflare_account_id else "",
             settings.cloudflare_model),
            ("Z.ai", "https://api.z.ai/api/paas/v4", settings.zai_api_key, settings.zai_model),
            ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
             settings.gemini_api_key, settings.gemini_model),
            ("OpenRouter", "https://openrouter.ai/api/v1", settings.openrouter_api_key, settings.openrouter_model),
        ]
        extra = [m.strip() for m in settings.groq_extra_models.split(",")
                 if m.strip() and m.strip() not in (settings.groq_model, settings.groq_backup_model)]
        for i, model in enumerate(extra):  # same key, separate free limits per model
            direct.append((f"Groq {i + 3}", "https://api.groq.com/openai/v1", settings.groq_api_key, model))
        for name, url, key, model in direct:
            if key and model:
                self.builtin.append(Provider(name, url, key, model, timeout=45, light=name == "Groq backup"))
        ovh_models = [m.strip() for m in settings.ovh_model.split(",") if m.strip()] if settings.ovh_url else []
        for i, model in enumerate(ovh_models):  # keyless: works without any account
            self.builtin.append(Provider("OVHcloud (EU)" + (f" {i + 1}" if i else ""), settings.ovh_url, "", model,
                                      timeout=45, keyless=True, light=model.endswith("-20b")))
        if settings.ollama_model:
            self.builtin.append(Provider("Ollama (local)", settings.ollama_url, "ollama", settings.ollama_model,
                                      timeout=240))
        self.builtin_paid: Provider | None = None
        if settings.paid_url and settings.paid_key and settings.paid_model:
            self.builtin_paid = Provider(settings.paid_name or "Paid provider", settings.paid_url,
                                         settings.paid_key, settings.paid_model, paid=True,
                                         cost_note=settings.paid_cost_note)
        for p in self.builtin + ([self.builtin_paid] if self.builtin_paid else []):
            p.key = p.name

    # -- the administrator's models (stored in the database, read at most every 15 s) ---------------
    def refresh(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._synced < 15:
            return
        self._synced = now
        try:
            from . import store
            cfg = store.get_models()
        except Exception:  # database not reachable: keep the last known list
            return
        fresh: dict[str, Provider] = {}
        for c in cfg["custom"]:
            sig = (c["name"], c["base_url"], c.get("api_key", ""), c["model"], bool(c.get("paid")), c.get("cost_note", ""))
            p = self._custom.get(c["id"])
            if p is None or p.sig != sig:  # new or changed: a fresh client (statistics start again)
                p = Provider(c["name"], c["base_url"], c.get("api_key", ""), c["model"], paid=bool(c.get("paid")),
                             cost_note=c.get("cost_note", ""), timeout=60, key="c:" + c["id"], custom=True, sig=sig)
            p.first = bool(c.get("first"))
            p.vision = bool(c.get("vision"))
            fresh[c["id"]] = p
        self._custom = fresh
        self._order = [c["id"] for c in cfg["custom"]]
        self._off = set(cfg["off"])
        self._paid_auto = cfg.get("paid_auto", False)

    def _added(self) -> list[Provider]:
        return [self._custom[i] for i in self._order if i in self._custom]

    @property
    def free(self) -> list[Provider]:
        """Free providers in the order they are tried (without the ones the administrator switched off)."""
        self.refresh()
        added = [p for p in self._added() if not p.paid]
        order = [p for p in added if p.first] + self.builtin + [p for p in added if not p.first]
        return [p for p in order if p.key not in self._off]

    @property
    def paid_list(self) -> list[Provider]:
        """Paid providers: only ever used after the user approved it in the app."""
        self.refresh()
        order = ([self.builtin_paid] if self.builtin_paid else []) + [p for p in self._added() if p.paid]
        return [p for p in order if p.key not in self._off]

    @property
    def paid(self) -> Provider | None:
        paid = self.paid_list
        return paid[0] if paid else None

    def everything(self) -> list[Provider]:
        """All providers, also the switched-off ones (for the administration)."""
        self.refresh()
        added = self._added()
        return ([p for p in added if p.first and not p.paid] + self.builtin + [p for p in added if not p.first and not p.paid]
                + ([self.builtin_paid] if self.builtin_paid else []) + [p for p in added if p.paid])

    def is_on(self, p: Provider) -> bool:
        return p.key not in self._off

    # -- helpers -------------------------------------------------------------
    def _candidates(self, allow_paid: bool, light: bool = False) -> list[Provider]:
        now = time.time()
        free = sorted(self.free, key=lambda p: not p.light) if light else self.free
        ready = [p for p in free if p.cooldown_until <= now]
        cooling = [p for p in free if p.cooldown_until > now]
        order = ready + cooling  # cooling providers are still tried as a last free resort
        if allow_paid or self._paid_auto:
            paid = self.paid_list
            first = [] if light else [p for p in paid if p.first]  # background work never starts on a paid model
            order = first + order + [p for p in paid if p not in first]
        return order

    def _ok(self, p: Provider) -> None:
        p.ok_count += 1
        p.last_ok_at = time.time()
        p.cooldown_until = 0

    def _fail(self, p: Provider, err: Exception, wait: float | None = None) -> None:
        p.fail_count += 1
        p.last_error = _short(err)
        # a rate-limited provider is ready again as soon as its limit resets
        p.cooldown_until = time.time() + (wait if wait is not None else GONE_SECONDS if _gone(err) else COOLDOWN_SECONDS)
        log_activity("llm_failover", f"{p.name} failed, switching provider", {"error": p.last_error})

    def _exhausted(self, errors: list[str], allow_paid: bool, limited: list | None = None):
        paid = self.paid
        if paid and not (allow_paid or self._paid_auto):
            raise PaidApprovalRequired(paid, "All free AI providers are unavailable right now: "
                                       + " | ".join(errors))
        only_limits = bool(limited) and len(limited) == len(errors)
        raise AllProvidersFailed(" | ".join(errors) or "No AI provider is configured",
                                 retry_after=min(w for w, _ in limited) if only_limits else None)

    def _args(self, p: Provider, messages: list[dict], tools: list | None, **kw: Any) -> dict:
        args = {"model": p.model, "messages": messages, **kw}
        if tools:
            args["tools"] = tools
        return args

    # -- public API ----------------------------------------------------------
    def complete(self, messages: list[dict], tools: list | None = None, allow_paid: bool = False,
                 light: bool = False, **kw: Any):
        """light=True: small models first (background work), so the main model keeps its free quota."""
        errors: list[str] = []
        limited: list[tuple[float, Provider]] = []
        for p in self._candidates(allow_paid, light):
            try:
                resp = p.client().chat.completions.create(**self._args(p, messages, tools, **kw))
                self._ok(p)
                return resp, p
            except Exception as err:  # network error, 429, 5xx, unsupported tools ...
                wait = _retry_after(err)
                self._fail(p, err, wait)
                errors.append(f"{p.name}: {_short(err)}")
                if wait is not None:
                    limited.append((wait, p))
        self._exhausted(errors, allow_paid, limited)

    def stream(self, messages: list[dict], tools: list | None = None, allow_paid: bool = False) -> Iterator[tuple[str, Any]]:
        """Yields ("trying", Provider) and ("failover", Provider) progress items,
        ("provider", Provider) once a provider answers, then ("chunk", chunk) items.

        Failover happens only before the first chunk arrives; after that the
        answer is already reaching the user.
        """
        errors: list[str] = []
        limited: list[tuple[float, Provider]] = []
        for p in self._candidates(allow_paid):
            yield "trying", p
            if (yield from self._stream_one(p, messages, tools, errors, limited)):
                return
        # Every provider failed. If the only problem was a short rate limit, wait it out once.
        if limited and len(limited) == len(errors):
            wait, p = min(limited, key=lambda x: x[0])
            if wait <= MAX_WAIT:
                yield "waiting", (p, wait)
                time.sleep(wait + 0.5)
                if (yield from self._stream_one(p, messages, tools, errors, limited)):
                    return
        self._exhausted(errors, allow_paid, limited)

    def _stream_one(self, p: Provider, messages, tools, errors: list, limited: list):
        """Streams one provider; returns True when it answered, False after recording the failure."""
        try:
            stream = p.client().chat.completions.create(**self._args(p, messages, tools, stream=True))
            iterator = iter(stream)
            first = next(iterator)
        except StopIteration:
            self._fail(p, RuntimeError("empty response"))
            errors.append(f"{p.name}: empty response")
            yield "failover", p
            return False
        except Exception as err:
            wait = _retry_after(err)
            self._fail(p, err, wait)
            errors.append(f"{p.name}: {_short(err)}")
            if wait is not None:
                limited.append((wait, p))
            yield "failover", p
            return False
        self._ok(p)
        yield "provider", p
        yield "chunk", first
        for chunk in iterator:
            yield "chunk", chunk
        return True

    def stt_client(self) -> OpenAI | None:
        """Speech-to-text goes through FreeLLMAPI if present, otherwise straight to Groq Whisper."""
        if settings.freellmapi_key:
            return OpenAI(base_url=settings.freellmapi_url, api_key=settings.freellmapi_key, timeout=60)
        if settings.groq_api_key:
            return OpenAI(base_url="https://api.groq.com/openai/v1", api_key=settings.groq_api_key, timeout=60)
        return None

    def status(self) -> list[dict]:
        return [p.status() for p in self.free + self.paid_list]


def test_model(base_url: str, api_key: str, model: str, client: OpenAI | None = None) -> dict:
    """One tiny request, so the administrator sees at once whether a model answers."""
    started = time.time()
    try:
        client = client or OpenAI(base_url=base_url, api_key=api_key or "none", timeout=25, max_retries=0)
        resp = client.chat.completions.create(model=model, max_tokens=20,
                                              messages=[{"role": "user", "content": "Reply with the single word: ready"}])
        text = (resp.choices[0].message.content or "").strip() if resp.choices else ""
        return {"ok": True, "reply": text[:80], "seconds": round(time.time() - started, 1)}
    except Exception as err:
        return {"ok": False, "error": _short(err)}


router = LLMRouter()
