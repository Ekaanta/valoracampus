"""SIMON's tools.

Add a new capability = write one function and decorate it with @tool(...).
Mark it sensitive=True when it spends money, publishes, deletes or is otherwise
irreversible: SIMON will then only *prepare* it, and it runs after the user
confirms (Confirm button, or by saying "yes" in a following message).
"""
from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote_plus, urlparse
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from . import memory, store
from .config import settings
from .db import PendingAction, Reminder, SessionLocal, log_activity, utcnow

HTTP = httpx.Client(timeout=15, follow_redirects=True,
                    headers={"User-Agent": "Mozilla/5.0 (SIMON personal assistant)"})


@dataclass
class ToolContext:
    conversation_id: int | None = None
    user_message: str = ""
    turn_started_at: datetime = field(default_factory=utcnow)
    user_id: int | None = None  # whose conversation this is
    language: str = "de"  # interface language: German or English summaries
    ui: list[dict] = field(default_factory=list)  # cards for the UI: charts, links, approvals
    behavior: str = ""  # the user's Behavior prompt and this chat's Session Setup ("always show pictures" ...)


# Links and photos appear only when the user asks for them (or their Behavior / Session Setup prompt says so)
ASK_LINKS = re.compile(r"\b(links?|verlink\w*|quellen?|sources?|webseiten?|websites?|urls?|artikel|articles?)\b", re.I)
ASK_PHOTOS = re.compile(r"\b(bild\w*|fotos?|photos?|pictures?|images?|aufnahmen?|zeig\w*|show|aussieht|aussehen|look like|looks like)\b", re.I)
MANY_PHOTOS = re.compile(r"\b(bilder|fotos|photos|pictures|images|aufnahmen|mehrere|several|ein paar|einige|some|galerie|gallery)\b", re.I)
AUTO = re.compile(r"\b(immer|automatisch|von selbst|jedes mal|always|automatic\w*|every time|by (it|him)self)\b", re.I)


def wants_links(ctx: "ToolContext") -> bool:
    return bool(ASK_LINKS.search(ctx.user_message or "")
                or any(AUTO.search(line) and ASK_LINKS.search(line) for line in (ctx.behavior or "").splitlines()))


def wants_photos(ctx: "ToolContext") -> bool:
    return bool(ASK_PHOTOS.search(ctx.user_message or "")
                or any(AUTO.search(line) and ASK_PHOTOS.search(line) for line in (ctx.behavior or "").splitlines()))


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict, ToolContext], dict]
    sensitive: bool = False
    summarize: Callable[[dict], str] | None = None


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, properties: dict, required: list[str] | None = None,
         sensitive: bool = False, summarize: Callable[[dict], str] | None = None):
    params = {"type": "object", "properties": properties, "required": required or []}

    def deco(fn):
        REGISTRY[name] = Tool(name, description, params, fn, sensitive, summarize)
        return fn
    return deco


def schemas() -> list[dict]:
    """Tool definitions sent with each request (smart home only when Home Assistant is connected: fewer tokens)."""
    home = bool(settings.ha_url and settings.ha_token)
    return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                              "parameters": t.parameters}}
            for t in REGISTRY.values() if home or not t.name.startswith("smart_home")]


def call_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    t = REGISTRY.get(name)
    if not t:
        return {"error": f"Unknown tool '{name}'"}
    if t.sensitive:
        args = {**args, "_lang": ctx.language}  # summary and later result in the user's language
        summary = t.summarize(args) if t.summarize else f"{name}({args})"
        with SessionLocal() as s:
            action = PendingAction(conversation_id=ctx.conversation_id, tool=name, args=args, summary=summary,
                                   user_id=ctx.user_id)
            s.add(action)
            s.commit()
        log_activity("approval_requested", summary, {"action_id": action.id, "tool": name, "args": args},
                     user_id=ctx.user_id)
        ctx.ui.append({"type": "approval", "action": {"id": action.id, "summary": summary, "status": "pending"}})
        return {"status": "awaiting_confirmation", "action_id": action.id, "summary": summary,
                "note": "NOTHING has been executed. Tell the user what is prepared and ask for explicit confirmation."}
    try:
        result = t.run(args, ctx)
    except Exception as err:
        result = {"error": f"{type(err).__name__}: {err}"}
    log_activity("tool", name, {"args": args, "ok": "error" not in result}, user_id=ctx.user_id)
    return result


def execute_action(action_id: int, user_id: int | None = None) -> dict:
    """Runs a confirmed sensitive action. Called by the Confirm button or confirm_action (own actions only)."""
    with SessionLocal() as s:
        action = s.get(PendingAction, action_id)
        if not action or action.status != "pending" or action.user_id != user_id:
            return {"error": "There is no pending action with this id."}
        owner = action.user_id
        try:
            result = REGISTRY[action.tool].run(action.args, ToolContext(conversation_id=action.conversation_id,
                                                                        user_id=owner))
        except Exception as err:
            result = {"error": f"{type(err).__name__}: {err}"}
        action.status = "failed" if "error" in result or result.get("executed") is False else "done"
        action.result, action.decided_at = result, utcnow()
        s.commit()
        out = {"action_id": action.id, "status": action.status, "summary": action.summary, "result": result}
    log_activity("approval_executed", f"Confirmed: {out['summary']}", out, user_id=owner)
    return out


def reject_action(action_id: int, user_id: int | None = None) -> dict:
    with SessionLocal() as s:
        action = s.get(PendingAction, action_id)
        if not action or action.status != "pending" or action.user_id != user_id:
            return {"error": "There is no pending action with this id."}
        action.status, action.decided_at = "rejected", utcnow()
        s.commit()
        summary = action.summary
    log_activity("approval_rejected", f"Rejected: {summary}", user_id=user_id)
    return {"action_id": action_id, "status": "rejected", "summary": summary}


# ---------------------------------------------------------------- confirmations
AFFIRMATIVE = re.compile(r"\b(yes|yeah|yep|confirm(ed)?|execute|go ahead|do it|proceed|approve[d]?|ok(ay)?|"
                         r"ja|jawohl|bestätig\w*|ausführen|mach (es|das))\b", re.I)


@tool("confirm_action",
      "Execute a previously prepared sensitive action. Only call this when the user's latest message "
      "explicitly confirms that specific prepared action.",
      {"action_id": {"type": "integer"}}, ["action_id"])
def _confirm_action(args: dict, ctx: ToolContext) -> dict:
    action_id = int(args["action_id"])
    with SessionLocal() as s:
        action = s.get(PendingAction, action_id)
        if not action or action.status != "pending" or action.user_id != ctx.user_id:
            return {"error": "There is no pending action with this id."}
        created = action.created_at if action.created_at.tzinfo else action.created_at.replace(tzinfo=timezone.utc)
    # Safety: the action must come from an earlier turn and the user must have said yes now.
    if created >= ctx.turn_started_at or not AFFIRMATIVE.search(ctx.user_message):
        return {"error": "Not executed: the user has to confirm explicitly in a new message or with the Confirm button."}
    result = execute_action(action_id, ctx.user_id)
    ctx.ui.append({"type": "approval", "action": {"id": action_id, "summary": result.get("summary"),
                                                  "status": result.get("status")}})
    return result


@tool("cancel_action", "Cancel a prepared sensitive action the user does not want.",
      {"action_id": {"type": "integer"}}, ["action_id"])
def _cancel_action(args: dict, ctx: ToolContext) -> dict:
    return reject_action(int(args["action_id"]), ctx.user_id)


# ---------------------------------------------------------------------- memory
@tool("remember", "Store an important fact about the user in long-term memory (when they ask you to remember something).",
      {"content": {"type": "string"},
       "category": {"type": "string", "enum": ["profile", "preference", "project", "decision", "task", "other"]}},
      ["content"])
def _remember(args: dict, ctx: ToolContext) -> dict:
    m = memory.add_memory(args["content"], args.get("category", "other"), source="user", user_id=ctx.user_id)
    return {"saved": True, "id": m.id}


@tool("search_memory", "Search long-term memory and all past conversations (also weeks or months ago).",
      {"query": {"type": "string"}}, ["query"])
def _search_memory(args: dict, ctx: ToolContext) -> dict:
    return memory.search(args["query"], user_id=ctx.user_id)


@tool("wiki",
      "The user's knowledge wiki: interlinked Markdown pages you maintain. search = find pages on a subject "
      "(check before researching it again); read = one page in full; write = create or update a page (merge new "
      "knowledge into the existing page, link related pages with [[Title]]); ingest_file = turn an attached file "
      "(file id) into wiki pages; lint = check the wiki for problems. File valuable answers (research, "
      "comparisons, explanations worth keeping) with write.",
      {"action": {"type": "string", "enum": ["search", "read", "write", "ingest_file", "lint"]},
       "query": {"type": "string", "description": "search words, or the page title for read"},
       "title": {"type": "string"}, "summary": {"type": "string", "description": "one sentence"},
       "body": {"type": "string", "description": "Markdown"},
       "kind": {"type": "string", "enum": ["topic", "entity", "concept", "comparison", "answer"]},
       "file_id": {"type": "integer"}},
      ["action"])
def _wiki(args: dict, ctx: ToolContext) -> dict:
    from . import wiki
    action, uid = args.get("action"), ctx.user_id
    if action == "search":
        found = wiki.search(uid, args.get("query") or args.get("title") or "")
        return {"pages": found} if found else {"pages": [], "note": "Nothing in the wiki on this yet."}
    if action == "read":
        p = wiki.get(uid, args.get("title") or args.get("query") or "")
        if not p:
            return {"error": "No page with this title. Use search."}
        return {"title": p.title, "summary": p.summary, "body": p.body, "links": p.links, "sources": p.sources}
    if action == "write":
        if not (args.get("title") and args.get("body")):
            return {"error": "write needs title and body."}
        src = {"type": "chat", "id": ctx.conversation_id, "name": (ctx.user_message or "")[:80]}
        p = wiki.write(uid, args["title"], args["body"], args.get("summary", ""), args.get("kind", "topic"),
                       sources=[src])
        ctx.ui.append({"type": "wiki", "pages": [p.title]})
        return {"saved": True, "title": p.title}
    if action == "ingest_file":
        if not args.get("file_id"):
            return {"error": "ingest_file needs the file id."}
        out = wiki.ingest_file(uid, int(args["file_id"]), ctx.language)
        if out.get("pages"):
            ctx.ui.append({"type": "wiki", "pages": out["pages"]})
        return out
    if action == "lint":
        out = wiki.lint(uid, ctx.language)
        return {"issues": out["issues"][:15], "pages": out["pages"]}
    return {"error": "Unknown action."}


# --------------------------------------------------------------------- weather
WEATHER_CODES = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
                 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
                 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
                 75: "heavy snow", 77: "snow grains", 80: "rain showers", 81: "rain showers", 82: "violent showers",
                 85: "snow showers", 86: "snow showers", 95: "thunderstorm", 96: "thunderstorm with hail",
                 99: "thunderstorm with hail"}
WEATHER_DE = {"clear sky": "klar", "mainly clear": "überwiegend klar", "partly cloudy": "teils bewölkt", "overcast": "bedeckt",
              "fog": "Nebel", "light drizzle": "leichter Nieselregen", "drizzle": "Nieselregen", "heavy drizzle": "starker Nieselregen",
              "light rain": "leichter Regen", "rain": "Regen", "heavy rain": "starker Regen", "freezing rain": "gefrierender Regen",
              "light snow": "leichter Schnee", "snow": "Schnee", "heavy snow": "starker Schnee", "snow grains": "Schneegriesel",
              "rain showers": "Regenschauer", "violent showers": "heftige Schauer", "snow showers": "Schneeschauer",
              "thunderstorm": "Gewitter", "thunderstorm with hail": "Gewitter mit Hagel"}


@tool("get_weather", "Current weather and daily forecast for a city (default: the user's city).",
      {"city": {"type": "string"}, "days": {"type": "integer", "description": "1-7"}})
def _weather(args: dict, ctx: ToolContext) -> dict:
    city = args.get("city") or store.get_settings()["city"]
    geo = HTTP.get("https://geocoding-api.open-meteo.com/v1/search",
                   params={"name": city, "count": 1, "language": ctx.language}).json()
    if not geo.get("results"):
        return {"error": f"City '{city}' not found"}
    place = geo["results"][0]
    days = max(1, min(int(args.get("days") or 3), 7))
    data = HTTP.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
        "forecast_days": days,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
    }).json()
    cur, d = data["current"], data["daily"]
    # shown in the chat (and in voice mode in a window): today and the next days
    ctx.ui.append({"type": "weather", "place": place["name"], "temp": round(cur["temperature_2m"]),
                   "feels": round(cur["apparent_temperature"]), "code": cur["weather_code"],
                   "conditions": (lambda c: WEATHER_DE.get(c, c) if ctx.language == "de" else c)(WEATHER_CODES.get(cur["weather_code"], "")),
                   "wind": round(cur["wind_speed_10m"]),
                   "days": [{"date": d["time"][i], "min": round(d["temperature_2m_min"][i]),
                             "max": round(d["temperature_2m_max"][i]), "rain": d["precipitation_probability_max"][i],
                             "code": d["weather_code"][i]} for i in range(len(d["time"]))]})
    return {
        "place": f"{place['name']}, {place.get('country', '')}",
        "now": {"temp_c": cur["temperature_2m"], "feels_like_c": cur["apparent_temperature"],
                "conditions": WEATHER_CODES.get(cur["weather_code"], "unknown"), "wind_kmh": cur["wind_speed_10m"]},
        "forecast": [{"date": d["time"][i], "min_c": d["temperature_2m_min"][i], "max_c": d["temperature_2m_max"][i],
                      "rain_chance_pct": d["precipitation_probability_max"][i],
                      "conditions": WEATHER_CODES.get(d["weather_code"][i], "unknown")} for i in range(len(d["time"]))],
    }


# ---------------------------------------------------------------------- markets
COINS = {"btc": "bitcoin", "bitcoin": "bitcoin", "eth": "ethereum", "ethereum": "ethereum", "sol": "solana",
         "solana": "solana", "xrp": "ripple", "ada": "cardano", "doge": "dogecoin", "bnb": "binancecoin",
         "dot": "polkadot", "ltc": "litecoin", "usdt": "tether", "usdc": "usd-coin"}


def _rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) <= period:
        return None
    gains = losses = 0.0
    for a, b in zip(values[-period - 1:-1], values[-period:]):
        change = b - a
        gains += max(change, 0)
        losses += max(-change, 0)
    if losses == 0:
        return 100.0
    rs = (gains / period) / (losses / period)
    return round(100 - 100 / (1 + rs), 1)


def _analyse(prices: list[float]) -> dict:
    short = prices[-max(3, len(prices) // 6):]
    return {
        "last": round(prices[-1], 4), "change_pct": round((prices[-1] / prices[0] - 1) * 100, 2),
        "high": round(max(prices), 4), "low": round(min(prices), 4),
        "trend": "up" if sum(short) / len(short) > sum(prices) / len(prices) else "down",
        "rsi_14": _rsi(prices),
    }


def _downsample(points: list[list[float]], n: int = 90) -> list[list[float]]:
    step = max(1, len(points) // n)
    return points[::step] + ([points[-1]] if points and (len(points) - 1) % step else [])


@tool("get_crypto", "Live cryptocurrency price, chart and simple technical analysis (shows a chart to the user).",
      {"coin": {"type": "string", "description": "name or symbol, e.g. bitcoin or BTC"},
       "currency": {"type": "string", "description": "eur (default) or usd"},
       "days": {"type": "integer", "description": "chart range in days, default 7"}}, ["coin"])
def _crypto(args: dict, ctx: ToolContext) -> dict:
    coin = args["coin"].strip().lower()
    coin_id = COINS.get(coin)
    if not coin_id:
        found = HTTP.get("https://api.coingecko.com/api/v3/search", params={"query": coin}).json().get("coins", [])
        if not found:
            return {"error": f"Unknown coin '{coin}'"}
        coin_id = found[0]["id"]
    cur = (args.get("currency") or "eur").lower()
    days = max(1, min(int(args.get("days") or 7), 365))
    chart = HTTP.get(f"https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart",
                     params={"vs_currency": cur, "days": days}).json()
    if "prices" not in chart:
        return {"error": f"Market data unavailable: {chart}"}
    points = chart["prices"]
    ctx.ui.append({"type": "chart", "title": f"{coin_id.title()} · {cur.upper()} · {days}d",
                   "currency": cur.upper(), "points": _downsample(points)})
    return {"coin": coin_id, "currency": cur.upper(), "range_days": days, **_analyse([p[1] for p in points]),
            "source": "CoinGecko", "note": "Not financial advice."}


@tool("get_stock", "Stock / ETF / index price with chart and simple analysis (shows a chart to the user).",
      {"symbol": {"type": "string", "description": "ticker, e.g. AAPL, TSLA, SAP.DE, ^GDAXI"},
       "range": {"type": "string", "enum": ["5d", "1mo", "3mo", "6mo", "1y"]}}, ["symbol"])
def _stock(args: dict, ctx: ToolContext) -> dict:
    symbol = args["symbol"].upper().strip()
    rng = args.get("range") or "1mo"
    data = HTTP.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_plus(symbol)}",
                    params={"range": rng, "interval": "1d" if rng not in ("5d",) else "1h"}).json()
    result = (data.get("chart") or {}).get("result")
    if not result:
        return {"error": f"No data for '{symbol}'"}
    r = result[0]
    pts = [[t * 1000, c] for t, c in zip(r.get("timestamp", []), r["indicators"]["quote"][0]["close"]) if c is not None]
    if not pts:
        return {"error": f"No prices for '{symbol}'"}
    currency = r["meta"].get("currency", "")
    ctx.ui.append({"type": "chart", "title": f"{symbol} · {currency} · {rng}", "currency": currency,
                   "points": _downsample(pts)})
    return {"symbol": symbol, "name": r["meta"].get("longName") or r["meta"].get("shortName"),
            "currency": currency, "range": rng, **_analyse([p[1] for p in pts]),
            "source": "Yahoo Finance (unofficial endpoint)", "note": "Not financial advice."}


def _trade_summary(a: dict) -> str:
    coin, amount = str(a.get("coin", "?")).upper(), a.get("amount_eur")
    if a.get("_lang") == "en":
        return f"{a.get('side', 'buy').upper()} {coin} for €{amount} (plus exchange fees)"
    side = "VERKAUF" if a.get("side") == "sell" else "KAUF"
    if isinstance(amount, (int, float)):  # German number format: 1.250,50
        amount = f"{amount:,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return f"{side} {coin} für {amount} € (zzgl. Börsengebühren)"


@tool("prepare_crypto_trade",
      "Prepare a crypto buy/sell order. It is NOT executed until the user confirms.",
      {"coin": {"type": "string"}, "side": {"type": "string", "enum": ["buy", "sell"]},
       "amount_eur": {"type": "number"}}, ["coin", "side", "amount_eur"],
      sensitive=True, summarize=_trade_summary)
def _trade(args: dict, ctx: ToolContext) -> dict:
    # Exchange execution is a later phase. Until an exchange API is connected this
    # honestly reports that nothing was bought or sold.
    if args.get("_lang") == "en":
        reason = ("No exchange account is connected yet, so no order was placed. "
                  "Connecting an exchange API (e.g. Kraken or Binance) is planned for a later phase.")
    else:
        reason = ("Es ist noch kein Börsenkonto verbunden, daher wurde keine Order ausgeführt. "
                  "Die Anbindung einer Börse (z. B. Kraken oder Binance) ist für eine spätere Phase geplant.")
    return {"executed": False, "reason": reason}


# ---------------------------------------------------------------------- web
def _is_public(url: str) -> bool:
    host = urlparse(url).hostname
    if not host or urlparse(url).scheme not in ("http", "https"):
        return False
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except socket.gaierror:
        return False
    return True


@tool("web_search", "Search the web for current information, products, news.",
      {"query": {"type": "string"}, "max_results": {"type": "integer"}}, ["query"])
def _web_search(args: dict, ctx: ToolContext) -> dict:
    from ddgs import DDGS
    limit = max(1, min(int(args.get("max_results") or 6), 10))
    hits, last_error = [], None
    for backend in ("auto", "bing", "google", "yahoo"):  # free search engines, tried in turn
        try:
            # only results with a real address (some engines give short "/go/..." redirects that cannot be opened)
            hits = [h for h in DDGS().text(args["query"], max_results=limit, backend=backend)
                    if (h.get("href") or "").startswith("http")]
            if hits:
                break
        except Exception as err:
            last_error = err
    if not hits:
        return {"error": f"Web search returned nothing ({last_error})"}
    links = [{"title": (h.get("title") or h.get("href") or "")[:140], "url": h.get("href"),
              "source": urlparse(h.get("href") or "").netloc.removeprefix("www.")}
             for h in hits if (h.get("href") or "").startswith("http")][:5]
    shown = bool(links) and wants_links(ctx)
    if shown:  # the sources appear in the chat as links the user can open (only when the user asked for links)
        ctx.ui.append({"type": "links", "items": links})
    return {"results": [{"title": h.get("title"), "url": h.get("href"), "snippet": h.get("body")} for h in hits],
            "note": ("The user sees the result links in the chat. " if shown else
                     "No links are shown (the user did not ask for them); never read out or list addresses. ")
                    + "Answer from the results; mention the source briefly."}


PROMPT_KINDS = {"session_setup": "setup", "personality": "personality", "behavior": "behavior"}


@tool("set_prompt",
      "Save a lasting instruction about how you should be or act, so it is kept. Use it on your own whenever the "
      "user gives such an instruction, then confirm in one short sentence. session_setup: how to work in THIS chat "
      "(\"do it this way from now on\", a game, a lesson, a role for this conversation). personality: your "
      "character and how you talk to the user (\"from today on you are funny\", \"call me boss\"). behavior: how "
      "you act (\"always show pictures automatically\", \"open the Bitcoin chart only when I ask\"). mode add "
      "keeps what is there and adds the new instruction; replace writes the whole prompt anew; clear deletes it.",
      {"which": {"type": "string", "enum": ["session_setup", "personality", "behavior"]},
       "text": {"type": "string", "description": "the instruction, written as a clear rule for yourself, in the "
                                                 "user's language"},
       "mode": {"type": "string", "enum": ["add", "replace", "clear"]}},
      ["which", "mode"])
def _set_prompt(args: dict, ctx: ToolContext) -> dict:
    from . import store
    from .db import Conversation, SessionLocal
    kind = PROMPT_KINDS.get(str(args.get("which") or ""))
    mode = str(args.get("mode") or "add")
    text = " ".join(str(args.get("text") or "").split())
    if not kind:
        return {"error": "which must be session_setup, personality or behavior"}
    if mode != "clear" and not text:
        return {"error": "Give the instruction as text."}
    if kind == "setup":
        with SessionLocal() as s:
            conv = s.get(Conversation, ctx.conversation_id) if ctx.conversation_id else None
            if not conv:
                return {"error": "No chat to set up."}
            old = conv.setup or ""
            new = "" if mode == "clear" else f"{old}\n{text}".strip() if mode == "add" and old else text
            conv.setup = new[:store.PROMPT_CHARS] or None
            s.commit()
    else:
        old = store.get_prompts(ctx.user_id)[kind]
        new = "" if mode == "clear" else f"{old}\n{text}".strip() if mode == "add" and old else text
        new = store.save_prompt(ctx.user_id, kind, new)[kind]
    ctx.ui.append({"type": "prompt", "kind": kind, "text": new})
    return {"saved": kind, "prompt_now": new, "note": "Saved. Confirm in one short sentence and follow it from now on."}


@tool("search_images",
      "Find pictures on the internet and show them in the chat (photos of places, people in the news, products, "
      "animals, artworks, anything the user wants to SEE). Write the query in English, short and concrete. "
      "Use create_image only when the user wants a NEW picture made.",
      {"query": {"type": "string", "description": "short English search words, e.g. 'Eiffel Tower at night'"},
       "count": {"type": "integer", "description": "how many pictures: 1 when the user asks for 'a picture', "
                                                   "4 when they ask for 'pictures' (at most 8)"}},
      ["query"])
def _search_images(args: dict, ctx: ToolContext) -> dict:
    from ddgs import DDGS
    query = str(args.get("query") or "").strip()
    if not query:
        return {"error": "Give query."}
    # "show me a picture": one picture, shown large; "show me pictures": several
    many = bool(MANY_PHOTOS.search(ctx.user_message or ""))
    count = max(2, min(int(args.get("count") or 4), 8)) if many else 1
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 3]
    best, last_error = [], None
    for backend in ("bing", "auto"):  # free image search; results that do not mention the query are dropped
        try:
            hits = DDGS().images(query, max_results=count * 3, backend=backend)
        except Exception as err:
            last_error = err
            continue
        fitting = [h for h in hits if not words
                   or any(w in f"{h.get('title', '')} {h.get('url', '')} {h.get('image', '')}".lower() for w in words)]
        if len(fitting) > len(best):
            best = fitting
        if len(best) >= min(count, 3):
            break
    def sized(url: str, size: str) -> str:  # Bing's preview images come in any size asked for
        return f"{url}&{size}" if "th?id=" in (url or "") else url
    pics = [{"thumb": sized(h.get("thumbnail") or h.get("image"), "w=360&h=360&c=7"),
             "large": sized(h.get("thumbnail") or h.get("image"), "w=1200"),
             "image": h.get("image"), "title": (h.get("title") or "")[:120],
             "page": h.get("url"), "source": h.get("source") or urlparse(h.get("url") or "").netloc}
            for h in best if (h.get("thumbnail") or h.get("image") or "").startswith("http")][:count]
    if not pics:
        return {"error": f"No pictures found right now ({last_error or 'no matching results'}). Try other words."}
    ctx.ui.append({"type": "gallery", "query": query, "items": pics})
    return {"shown_to_user": len(pics), "titles": [p["title"] for p in pics],
            "note": "The pictures are visible to the user in the chat. Say briefly what they show; do not list links."}


# ------------------------------------------------------------- videos and the app's own browser window
YT_ID = re.compile(r"(?:youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/|v/)|youtu\.be/)([\w-]{11})")
VIMEO_ID = re.compile(r"vimeo\.com/(?:video/)?(\d{6,})")
ONE_VIDEO = re.compile(r"\b(videos|clips|mehrere|several|ein paar|einige|some|liste|list|auswahl|choice)\b", re.I)


def embed_url(url: str) -> str | None:
    """The player address of a YouTube or Vimeo video (shown inside the app), else None.
    playsinline=0: on the iPhone a tap on play opens the video in fullscreen."""
    m = YT_ID.search(url or "")
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}?playsinline=0&rel=0&modestbranding=1&autoplay=1"
    m = VIMEO_ID.search(url or "")
    if m:
        return f"https://player.vimeo.com/video/{m.group(1)}?playsinline=0&autoplay=1"
    return None


def frame_check(url: str) -> dict:
    """Whether a web page may be shown inside the app's browser window. Many sites forbid it
    (X-Frame-Options or Content-Security-Policy frame-ancestors); those open in Safari instead."""
    embed = embed_url(url)
    if embed:
        return {"url": url, "embed": embed, "frameable": True, "video": True}
    if not _is_public(url):
        return {"url": url, "frameable": False, "reason": "not a public web page"}
    try:
        with HTTP.stream("GET", url, headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                                                              "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"}) as r:
            final = str(r.url)
            xfo = (r.headers.get("x-frame-options") or "").lower()
            csp = (r.headers.get("content-security-policy") or "").lower()
            title = ""
            if "html" in (r.headers.get("content-type") or ""):
                head = b""
                for chunk in r.iter_bytes():
                    head += chunk
                    if len(head) > 60000 or b"</title>" in head.lower():
                        break
                m = re.search(rb"(?is)<title[^>]*>(.*?)</title>", head)
                if m:
                    import html as _html
                    title = " ".join(_html.unescape(m.group(1).decode("utf-8", "replace")).split())[:140]
    except Exception as err:
        return {"url": url, "frameable": False, "reason": f"not reachable ({type(err).__name__})"}
    ancestors = re.search(r"frame-ancestors([^;]*)", csp)
    blocked = ("deny" in xfo or "sameorigin" in xfo
               or (ancestors is not None and "*" not in ancestors.group(1).split())
               or not final.startswith("https://"))  # an http page cannot be shown inside the https app
    return {"url": final, "frameable": not blocked, "title": title,
            **({"reason": "the site does not allow being shown inside other apps"} if blocked else {})}


def _yt_search(query: str, limit: int) -> list[dict]:
    """YouTube's own result page (free, no key): video ids, titles, lengths, channels."""
    import json as _json
    r = HTTP.get("https://www.youtube.com/results", params={"search_query": query, "hl": "de"},
                 headers={"Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
                          "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"},
                 cookies={"CONSENT": "YES+1"})
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", r.text, re.S)
    if not m:
        return []
    out = []

    def walk(node):
        if len(out) >= limit:
            return
        if isinstance(node, dict):
            v = node.get("videoRenderer")
            if isinstance(v, dict) and v.get("videoId"):
                text = lambda x: "".join(p.get("text", "") for p in (x or {}).get("runs", [])) or (x or {}).get("simpleText", "")
                out.append({"id": v["videoId"], "title": text(v.get("title"))[:140],
                            "duration": text(v.get("lengthText")), "publisher": text(v.get("ownerText"))})
                return
            for x in node.values():
                walk(x)
        elif isinstance(node, list):
            for x in node:
                walk(x)
    walk(_json.loads(m.group(1)))
    return out


@tool("search_videos",
      "Find EXISTING videos on the internet (YouTube) and show them in the app's player, where the user taps play "
      "and the video opens in fullscreen: music, trailers, tutorials, news clips, documentaries, \"play me ...\", "
      "\"show me a video of ...\". Use create_video only when the user wants a NEW video made.",
      {"query": {"type": "string", "description": "search words as the user would type them on YouTube"},
       "count": {"type": "integer", "description": "1 when the user wants to watch a video (the default), "
                                                   "up to 6 when they want several to choose from"}},
      ["query"])
def _search_videos(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"error": "Give query."}
    many = bool(ONE_VIDEO.search(ctx.user_message or "")) or int(args.get("count") or 1) > 1
    count = max(2, min(int(args.get("count") or 4), 6)) if many else 1
    found, last_error = [], None
    try:  # YouTube's own search first: real YouTube results with ids
        found = _yt_search(query, count + 2)
    except Exception as err:
        last_error = err
    if not found:  # the free search engine's video search as a backup
        try:
            from ddgs import DDGS
            for h in DDGS().videos(query, max_results=count * 3):
                m = YT_ID.search(h.get("content") or h.get("embed_url") or "")
                if m:
                    found.append({"id": m.group(1), "title": (h.get("title") or "")[:140],
                                  "duration": h.get("duration") or "", "publisher": h.get("uploader") or h.get("publisher") or ""})
        except Exception as err:
            last_error = err
    seen, items = set(), []
    for v in found:
        if v["id"] in seen:
            continue
        seen.add(v["id"])
        url = f"https://www.youtube.com/watch?v={v['id']}"
        items.append({**v, "url": url, "embed": embed_url(url), "thumb": f"https://i.ytimg.com/vi/{v['id']}/hqdefault.jpg"})
    items = items[:count]
    if not items:
        return {"error": f"No videos found right now ({last_error or 'no results'}). Try other words."}
    ctx.ui.append({"type": "videos", "query": query, "items": items})
    return {"shown_to_user": len(items), "videos": [{"title": v["title"], "duration": v["duration"], "channel": v["publisher"]} for v in items],
            "note": "The video player is visible in the app; one tap on play opens the video in fullscreen. Say in "
                    "one short sentence what you found. Do not read out links."}


@tool("open_website",
      "Show a web page inside the app's own browser window (the user can scroll, tap links and play videos in it). "
      "Use it when the user wants to SEE or open a website (\"open Spiegel.de\", \"zeig mir die Seite\"). A YouTube "
      "or Vimeo link opens in the video player.",
      {"url": {"type": "string", "description": "full address with https://"},
       "title": {"type": "string", "description": "short name of the page"}},
      ["url"])
def _open_website(args: dict, ctx: ToolContext) -> dict:
    url = str(args.get("url") or "").strip()
    if url and not re.match(r"https?://", url):
        url = "https://" + url
    check = frame_check(url)
    title = str(args.get("title") or "").strip()[:120] or check.get("title") or urlparse(check["url"]).netloc
    ctx.ui.append({"type": "web", "url": check["url"], "embed": check.get("embed"), "title": title,
                   "frameable": check["frameable"]})
    if check["frameable"]:
        return {"shown_to_user": True, "note": "The page is open in the app's browser window. Confirm in one short sentence."}
    return {"shown_to_user": True, "frameable": False,
            "note": "This site does not allow being shown inside the app; the user sees a button that opens it in "
                    "Safari. Tell them that in one short sentence."}


@tool("read_webpage", "Open a web page and read its text content.",
      {"url": {"type": "string"}}, ["url"])
def _read_webpage(args: dict, ctx: ToolContext) -> dict:
    url = args["url"]
    if not _is_public(url):
        return {"error": "Only public http(s) pages can be opened."}
    html = HTTP.get(url).text
    html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", html)).strip()
    return {"url": url, "text": text[:4000], "truncated": len(text) > 4000}


@tool("show_route", "Show a route / directions on Google Maps.",
      {"destination": {"type": "string"}, "origin": {"type": "string", "description": "empty = current location"},
       "mode": {"type": "string", "enum": ["driving", "walking", "bicycling", "transit"]}}, ["destination"])
def _route(args: dict, ctx: ToolContext) -> dict:
    url = ("https://www.google.com/maps/dir/?api=1&destination=" + quote_plus(args["destination"])
           + (f"&origin={quote_plus(args['origin'])}" if args.get("origin") else "")
           + f"&travelmode={args.get('mode') or 'driving'}")
    ctx.ui.append({"type": "link", "title": f"Route to {args['destination']}", "url": url})
    return {"shown_to_user": True, "url": url}


# --------------------------------------------------------------------- pictures
@tool("create_image",
      "Create (generate) a picture and show it to the user: photos, illustrations, logos, drawings, posters, "
      "wallpapers. Use it whenever the user asks you to draw, paint, design, generate or create an image. "
      "Write the prompt in English and in detail: subject, style, lighting, colours, mood, composition. "
      "Free service; it takes a few seconds.",
      {"prompt": {"type": "string", "description": "detailed English description of the picture"},
       "shape": {"type": "string", "enum": ["square", "landscape", "portrait"], "description": "default square"}},
      ["prompt"])
def _create_image(args: dict, ctx: ToolContext) -> dict:
    import secrets

    from . import media
    from .db import Picture
    made = media.generate_image(args["prompt"], args.get("shape") or "square")
    if not made:
        return {"error": "No free image service is reachable right now. Ask the user to try again in a minute."}
    data, mime, service = made
    key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=key, user_id=ctx.user_id, prompt=args["prompt"][:2000], mime=mime, data=data))
        s.commit()
    ctx.ui.append({"type": "image", "url": f"/api/media/{key}", "prompt": args["prompt"][:300], "service": service})
    log_activity("image_created", f"Picture created ({service})", {"prompt": args["prompt"][:300]}, user_id=ctx.user_id)
    return {"shown_to_user": True, "service": service,
            "note": "The picture is already visible to the user. Briefly say what you made; do not describe a link."}


@tool("read_document",
      "Read a document the user attached, of any length: its WHOLE text is stored, also of long PDFs. "
      "query = find the passages about something (names, numbers, a topic, a question); page = read pages of a "
      "PDF; part = read the document in order, part 1, 2, 3 ... (to give the complete text or to go through all "
      "of it). Use it whenever the answer may be in a part of the document you have not seen yet.",
      {"file_id": {"type": "integer", "description": "the file id from [Attached document: ... (file id N)]"},
       "query": {"type": "string", "description": "what to look for"},
       "page": {"type": "integer", "description": "first page to read (PDF)"},
       "pages": {"type": "integer", "description": "how many pages from there, 1 to 4 (default 2)"},
       "part": {"type": "integer", "description": "part number to read in order (1 = beginning)"}},
      ["file_id"])
def _read_document(args: dict, ctx: ToolContext) -> dict:
    from . import files
    from .db import Attachment
    try:
        fid = int(args.get("file_id") or 0)
    except (TypeError, ValueError):
        fid = 0
    with SessionLocal() as s:
        f = s.get(Attachment, fid) if fid else None
        if not f or f.user_id != ctx.user_id:
            recent = s.scalars(select(Attachment).where(Attachment.user_id == ctx.user_id)
                               .order_by(Attachment.id.desc()).limit(12)).all()
            return {"error": "No such document of this user.",
                    "documents": [{"file_id": a.id, "name": a.name} for a in recent]}
        name, text = f.name, f.text or ""
    if not text:
        return {"error": f"The text of {name} could not be read."}
    info = {"name": name, "file_id": fid, "size": files.describe(text),
            "parts": files.part_count(text), "pages": files.pages(text) or None}
    if args.get("page"):
        count = max(1, min(4, int(args.get("pages") or 2)))
        got = files.page(text, int(args["page"]), count)
        if got:
            return {**info, "page": int(args["page"]), "text": got[:12000]}
    if args.get("query"):
        found = files.search(text, str(args["query"]), limit=4)
        if found:
            return {**info, "query": args["query"], "passages": found,
                    "note": "These are the best matching passages; read more with page or part if needed."}
        return {**info, "query": args["query"], "passages": [],
                "note": "No passage contains these words. Try other words (synonyms, the other language) or read "
                        "the document part by part."}
    n = int(args.get("part") or 1)
    return {**info, "part": max(1, min(n, info["parts"])), "text": files.part(text, n),
            "note": f"Part {max(1, min(n, info['parts']))} of {info['parts']}. When giving the complete text, "
                    f"reproduce it exactly and continue with the next part."}


@tool("create_file",
      "Create a file the user can download and keep: a document, letter, report, list, table, notes, code or "
      "web page. Formats: pdf, docx (Word), txt, md, csv (tables for Excel), html, json. Write the COMPLETE "
      "content yourself. For pdf and docx use simple Markdown: # heading, ## subheading, - bullet, 1. numbered, "
      "**bold**, a blank line between paragraphs. The file appears in the chat with a download button and is kept "
      "in My files.",
      {"name": {"type": "string", "description": "file name without extension, in the user's language"},
       "format": {"type": "string", "enum": ["pdf", "docx", "txt", "md", "csv", "html", "json"]},
       "content": {"type": "string", "description": "the complete content of the file"}},
      ["name", "format", "content"])
def _create_file(args: dict, ctx: ToolContext) -> dict:
    import secrets

    from . import makefiles
    from .db import Picture
    fmt = str(args.get("format") or "txt").lower().lstrip(".")
    fmt = fmt if fmt in makefiles.FORMATS else "txt"
    content = str(args.get("content") or "").strip()
    if not content:
        return {"error": "Write the content of the file in content."}
    name = makefiles.safe_name(str(args.get("name") or ""), fmt)
    data, mime = makefiles.render(content, fmt, name.rsplit(".", 1)[0])
    key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=key, user_id=ctx.user_id, prompt=content[:2000], mime=mime, name=name, data=data))
        s.commit()
    ctx.ui.append({"type": "file", "url": f"/api/media/{key}", "name": name, "format": fmt, "size": len(data)})
    log_activity("file_created", f"File created: {name}", {"size": len(data)}, user_id=ctx.user_id)
    return {"shown_to_user": True, "name": name,
            "note": "The file is ready: the user sees it with a download button. Say so in one short sentence; "
                    "do not repeat its content."}


@tool("create_talking_video",
      "Make a video of a PERSON WHO SPEAKS a text, with lip-synced mouth movement (free): e.g. 'a woman on the beach "
      "who says the following'. Use it whenever someone in the video should talk. Write the person and the place "
      "in English for the picture, and the script in the language the user wants spoken (exactly the words to be "
      "said; for 'three minutes' about 400 words). The app makes the picture, the voice and the lip sync.",
      {"person": {"type": "string", "description": "English: who speaks, e.g. 'a young woman with long brown hair, summer dress'"},
       "setting": {"type": "string", "description": "English: where, e.g. 'on a sunny beach, sea behind her'"},
       "script": {"type": "string", "description": "the exact words the person says"},
       "gender": {"type": "string", "enum": ["female", "male"]},
       "language": {"type": "string", "description": "language of the script: de or en (default: the user's)"},
       "title": {"type": "string", "description": "short title"}},
      ["person", "script"])
def _create_talking_video(args: dict, ctx: ToolContext) -> dict:
    import secrets

    from . import heygen, media
    from .db import Picture
    script = " ".join(str(args.get("script") or "").split())[:6000]
    if len(script) < 3:
        return {"error": "Write the script: the exact words the person says."}
    person = str(args.get("person") or "a person").strip()[:300]
    setting = str(args.get("setting") or "").strip()[:300]
    # a clear, frontal face is what the lip sync needs
    prompt = (f"Photorealistic portrait photo of {person}, {setting}, looking straight into the camera, face fully visible "
              f"and well lit, mouth closed, head and shoulders, natural light, sharp focus, 4k")
    made = media.generate_image(prompt, "portrait")
    if not made:
        return {"error": "The free picture services are busy or used up for today, so the person's picture could not be "
                         "made. Tell the user honestly and suggest trying again later."}
    data, mime, service = made
    key = secrets.token_urlsafe(18)
    with SessionLocal() as s:
        s.add(Picture(key=key, user_id=ctx.user_id, prompt=prompt[:2000], mime=mime, data=data))
        s.commit()
    picture = f"/api/media/{key}"
    lang = str(args.get("language") or ctx.language or "de")[:2].lower()
    female = str(args.get("gender") or "female").lower() != "male"
    voice = {("de", True): "de-DE-KatjaNeural", ("de", False): "de-DE-ConradNeural",
             ("en", True): "en-US-JennyNeural", ("en", False): "en-US-GuyNeural"}.get((lang, female), "de-DE-KatjaNeural")
    card = {"type": "talk", "id": secrets.token_hex(6), "title": str(args.get("title") or "Video")[:80],
            "picture": picture, "prompt": prompt, "script": script, "lang": lang, "voice": voice}
    paid = heygen.enabled() and len(script) <= heygen.MAX_SCRIPT
    if paid:  # the card then asks: HeyGen (paid, with the price) or the free service
        card.update(gender="female" if female else "male", heygen_usd=heygen.estimate(script))
    ctx.ui.append(card)
    log_activity("talking_video_planned", f"Talking video: {args.get('title') or person}", user_id=ctx.user_id)
    seconds = round(len(script.split()) / 2.4)
    if paid:
        return {"shown_to_user": True, "about_seconds": seconds,
                "note": "NOT started yet: the card asks the user to choose between HeyGen (paid, best quality, the "
                        "estimated price is on the button) and the free version. Ask them briefly to tap one of the "
                        "two buttons. You cannot choose for them. Do not repeat the script."}
    return {"shown_to_user": True, "about_seconds": seconds,
            "note": "The app now records the voice and makes the lip-synced video from the picture (free service; "
                    "roughly one to two minutes per 30 seconds of video; long videos come in parts). Tell the user "
                    "that briefly. Do not repeat the script."}


@tool("create_video",
      "Produce a short AI video with a spoken voice-over and subtitles (nobody speaks on screen: for a person who "
      "talks into the camera use create_talking_video) (a reel, clip, advertisement, story or "
      "explainer). The app makes one AI picture per scene, turns each picture into a real AI video clip (moving "
      "scene), records the voice and renders the video file; it takes one to three minutes. Write the scenes "
      "yourself: for a short clip (about 10 to 15 seconds, the default) 2 or 3 scenes, for a longer explainer up to "
      "8; each with the narration that is spoken (in the user's language, one or two short sentences) and an "
      "English picture prompt (detailed, cinematic, describe the motion too, the same visual style and the same "
      "main character or product in every scene).",
      {"title": {"type": "string", "description": "short title"},
       "format": {"type": "string", "enum": ["reel", "landscape", "square"], "description": "reel = 9:16 (Instagram, TikTok)"},
       "scenes": {"type": "array", "items": {"type": "object", "properties": {
           "narration": {"type": "string"}, "image_prompt": {"type": "string"}}, "required": ["narration", "image_prompt"]}}},
      ["title", "scenes"])
def _create_video(args: dict, ctx: ToolContext) -> dict:
    import secrets
    scenes = [{"narration": str(s.get("narration", "")).strip()[:400], "image_prompt": str(s.get("image_prompt", "")).strip()[:600]}
              for s in (args.get("scenes") or []) if isinstance(s, dict)]
    scenes = [s for s in scenes if s["narration"] and s["image_prompt"]][:10]
    if len(scenes) < 2:
        return {"error": "Write at least two scenes, each with narration and image_prompt."}
    fmt = args.get("format") if args.get("format") in ("reel", "landscape", "square") else "reel"
    ctx.ui.append({"type": "video", "id": secrets.token_hex(6), "title": str(args.get("title") or "Video")[:80],
                   "format": fmt, "lang": ctx.language, "scenes": scenes})
    log_activity("video_planned", f"Video planned: {args.get('title')} ({len(scenes)} scenes)", user_id=ctx.user_id)
    return {"shown_to_user": True, "scenes": len(scenes),
            "note": "The app is now producing the video (AI pictures and clips, voice-over, subtitles); it takes one to three minutes. "
                    "Tell the user that briefly. Do not repeat the script."}


# --------------------------------------------------------------------- knowledge (free, no key)
@tool("get_news", "Current news headlines (Google News), on a topic or the top stories.",
      {"topic": {"type": "string", "description": "empty = top stories"}})
def _news(args: dict, ctx: ToolContext) -> dict:
    import xml.etree.ElementTree as ET
    lang = "de" if ctx.language == "de" else "en"
    region = {"de": ("de", "DE", "DE:de"), "en": ("en-US", "US", "US:en")}[lang]
    params = {"hl": region[0], "gl": region[1], "ceid": region[2]}
    url = "https://news.google.com/rss"
    if args.get("topic"):
        url += "/search"
        params["q"] = args["topic"]
    r = HTTP.get(url, params=params)
    if r.status_code != 200:
        return {"error": f"News not reachable ({r.status_code})"}
    items = []
    for it in ET.fromstring(r.content).findall(".//item")[:10]:
        items.append({"title": it.findtext("title"), "source": it.findtext("source"), "published": it.findtext("pubDate"),
                      "link": it.findtext("link")})
    shown = bool(items) and wants_links(ctx)
    if shown:  # the headlines as links to open (only when the user asked for links)
        ctx.ui.append({"type": "links", "items": [{"title": (x["title"] or "")[:140], "url": x["link"], "source": x["source"] or ""}
                                                  for x in items[:6] if (x["link"] or "").startswith("http")]})
    return {"topic": args.get("topic") or "top stories", "headlines": items,
            "note": ("The headlines are shown to the user as links. " if shown else "No links are shown; never read out addresses. ")
                    + "Summarise the most important ones briefly."}


@tool("wikipedia", "Look up a topic in Wikipedia (facts about people, places, history, science).",
      {"query": {"type": "string"}}, ["query"])
def _wikipedia(args: dict, ctx: ToolContext) -> dict:
    lang = "de" if ctx.language == "de" else "en"
    base = f"https://{lang}.wikipedia.org"
    hits = HTTP.get(f"{base}/w/api.php", params={"action": "query", "list": "search", "srsearch": args["query"],
                                                 "format": "json", "srlimit": 3}).json().get("query", {}).get("search", [])
    if not hits:
        return {"error": "Nothing found in Wikipedia"}
    title = hits[0]["title"]
    page = HTTP.get(f"{base}/api/rest_v1/page/summary/{quote_plus(title.replace(' ', '_'))}").json()
    url = page.get("content_urls", {}).get("desktop", {}).get("page")
    picture = (page.get("originalimage") or page.get("thumbnail") or {}).get("source")
    if picture and wants_photos(ctx):  # the article's picture, only when the user wants to see something
        ctx.ui.append({"type": "gallery", "query": title, "items": [{"thumb": (page.get("thumbnail") or {}).get("source") or picture,
                       "large": picture, "title": title, "page": url, "source": "Wikipedia"}]})
    if url and wants_links(ctx):
        ctx.ui.append({"type": "links", "items": [{"title": title, "url": url, "source": f"{lang}.wikipedia.org"}]})
    return {"title": title, "summary": page.get("extract", "")[:2500], "url": page.get("content_urls", {}).get("desktop", {}).get("page"),
            "other_matches": [h["title"] for h in hits[1:]]}


@tool("convert_currency", "Convert an amount between currencies with today's exchange rates (EUR, USD, BDT, ...).",
      {"amount": {"type": "number"}, "from": {"type": "string", "description": "ISO code, e.g. EUR"},
       "to": {"type": "string", "description": "ISO code(s), comma separated"}}, ["amount", "from", "to"])
def _currency(args: dict, ctx: ToolContext) -> dict:
    base = str(args["from"]).upper().strip()
    targets = [c.strip().upper() for c in str(args["to"]).split(",") if c.strip()]
    r = HTTP.get(f"https://open.er-api.com/v6/latest/{base}")
    data = r.json() if r.status_code == 200 else {}
    if data.get("result") != "success":
        return {"error": f"No exchange rates for {base}"}
    rates = data.get("rates", {})
    amount = float(args["amount"])
    return {"amount": amount, "from": base, "date": data.get("time_last_update_utc"),
            "results": {c: round(amount * rates[c], 4) for c in targets if c in rates},
            "unknown": [c for c in targets if c not in rates], "source": "open.er-api.com"}


# --------------------------------------------------------------------- the app's special views
@tool("open_camera",
      "Open the camera (or screen sharing) in the app so you can see what the user shows you. Use it when the user "
      "asks you to look at something ('look at this', 'what is this?', 'what do you see?') and no picture is "
      "attached. While the camera window is open, every question of the user automatically comes with the current "
      "picture.",
      {})
def _open_camera(args: dict, ctx: ToolContext) -> dict:
    ctx.ui.append({"type": "look"})
    return {"opened": True, "note": "The camera window is open now. Briefly ask the user to show you the thing and "
                                    "to ask again (or tap 'Ask Simon'); you will then see the picture."}


INTERPRETER_LANGS = ["de", "en", "bn", "fr", "es", "it", "pt", "nl", "pl", "tr", "ru", "uk", "ar", "hi", "ur", "zh", "ja"]


@tool("start_interpreter",
      "Open the live interpreter in the app: two people speak different languages, the app translates each "
      "sentence and speaks it aloud in the other language. Use it when the user asks you to interpret or "
      "translate a conversation live.",
      {"source": {"type": "string", "enum": INTERPRETER_LANGS, "description": "the user's language"},
       "target": {"type": "string", "enum": INTERPRETER_LANGS, "description": "the other person's language"}})
def _start_interpreter(args: dict, ctx: ToolContext) -> dict:
    source = args.get("source") if args.get("source") in INTERPRETER_LANGS else ctx.language
    target = args.get("target") if args.get("target") in INTERPRETER_LANGS else None
    ctx.ui.append({"type": "interpreter", "source": source, "target": target})
    return {"opened": True, "note": "The interpreter is open. In one short sentence tell the user to tap the "
                                    "microphone of the person who speaks."}


# --------------------------------------------------------------------- morning briefing
@tool("morning_briefing",
      "The user's daily briefing in one step: date, weather and forecast for today, today's and tomorrow's "
      "reminders and appointments, the top news headlines and the crypto markets (Bitcoin, Ethereum). Use it when "
      "the user says good morning, asks for their briefing, a daily update or 'what's new today'. Then present it "
      "like a personal assistant: a short greeting, then weather, appointments, 3 to 5 headlines in one sentence "
      "each, markets; spoken naturally, no lists of links.",
      {"city": {"type": "string", "description": "empty = the user's city"},
       "news_topic": {"type": "string", "description": "optional topic for the headlines"}})
def _morning_briefing(args: dict, ctx: ToolContext) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    tz = ZoneInfo(store.get_settings()["timezone"])
    now = datetime.now(tz)

    def safe(fn):
        try:
            return fn()
        except Exception as err:
            return {"error": f"{type(err).__name__}: {err}"[:200]}

    def markets():
        data = HTTP.get("https://api.coingecko.com/api/v3/simple/price",
                        params={"ids": "bitcoin,ethereum", "vs_currencies": "eur,usd", "include_24hr_change": "true"}).json()
        return {coin: {"eur": v.get("eur"), "usd": v.get("usd"), "change_24h_pct": round(v.get("eur_24h_change") or 0, 2)}
                for coin, v in data.items()}

    def reminders():
        end = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
        with SessionLocal() as s:
            rows = s.scalars(select(Reminder).where(Reminder.status == "scheduled", Reminder.user_id == ctx.user_id,
                                                    Reminder.due_at < end).order_by(Reminder.due_at)).all()
        return [{"text": r.text, "due_local": r.due_at.astimezone(tz).strftime("%a %d.%m. %H:%M")} for r in rows]

    with ThreadPoolExecutor(max_workers=4) as pool:  # all sources at the same time: a briefing in a few seconds
        weather = pool.submit(safe, lambda: _weather({"city": args.get("city"), "days": 2}, ctx))
        news = pool.submit(safe, lambda: _news({"topic": args.get("news_topic")}, ctx))
        crypto = pool.submit(safe, markets)
        todo = pool.submit(safe, reminders)
        headlines = news.result()
        if isinstance(headlines, dict) and headlines.get("headlines"):
            headlines = [{"title": h["title"], "source": h["source"]} for h in headlines["headlines"][:6]]
        return {"local_time": now.strftime("%A, %d %B %Y, %H:%M"), "weather": weather.result(),
                "reminders_today_and_tomorrow": todo.result(), "headlines": headlines,
                "crypto": crypto.result(), "note": "Markets: information only, not financial advice."}


# --------------------------------------------------------------------- reminders
def _parse_local(when: str) -> datetime:
    dt = datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(store.get_settings()["timezone"]))
    return dt.astimezone(timezone.utc)


REPEATS = ("daily", "weekdays", "weekly")


def next_occurrence(due: datetime, repeats: str, after: datetime) -> datetime:
    """The next time a repeating reminder is due after `after` (same local time of day)."""
    tz = ZoneInfo(store.get_settings()["timezone"])
    if due.tzinfo is None:  # stored as UTC; some databases hand it back without the zone
        due = due.replace(tzinfo=timezone.utc)
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    local = due.astimezone(tz)
    step = timedelta(days=7 if repeats == "weekly" else 1)
    while local.astimezone(timezone.utc) <= after or (repeats == "weekdays" and local.weekday() >= 5):
        local = (local.replace(tzinfo=None) + step).replace(tzinfo=tz)  # keeps the local time across DST
    return local.astimezone(timezone.utc)


@tool("create_reminder",
      "Schedule a reminder / appointment notification, or a repeating routine. A routine repeats (daily, weekdays "
      "or weekly) and can carry a task: a request you carry out yourself when it is due, e.g. repeat=weekdays, "
      "task='Give me my morning briefing' at 07:30. Routines run while the app is open on one of the user's devices.",
      {"text": {"type": "string", "description": "what the reminder says"},
       "due": {"type": "string", "description": "local date-time ISO format, e.g. 2026-11-22T14:30 (first time)"},
       "repeat": {"type": "string", "enum": list(REPEATS), "description": "empty = once"},
       "task": {"type": "string", "description": "optional request for you to carry out when it is due"}},
      ["text", "due"])
def _create_reminder(args: dict, ctx: ToolContext) -> dict:
    due = _parse_local(args["due"])
    repeats = args.get("repeat") if args.get("repeat") in REPEATS else None
    if repeats:
        due = next_occurrence(due, repeats, utcnow() - timedelta(seconds=60))
    task = str(args.get("task") or "").strip()[:500] or None
    with SessionLocal() as s:
        r = Reminder(text=args["text"], due_at=due, user_id=ctx.user_id, repeats=repeats, task=task)
        s.add(r)
        s.commit()
    tz = ZoneInfo(store.get_settings()["timezone"])
    return {"scheduled": True, "id": r.id, "due_local": due.astimezone(tz).isoformat(), "repeat": repeats, "task": task}


@tool("list_reminders", "List upcoming reminders, appointments and routines.", {})
def _list_reminders(args: dict, ctx: ToolContext) -> dict:
    tz = ZoneInfo(store.get_settings()["timezone"])
    with SessionLocal() as s:
        rows = s.scalars(select(Reminder).where(Reminder.status == "scheduled", Reminder.user_id == ctx.user_id)
                         .order_by(Reminder.due_at)).all()
    return {"reminders": [{"id": r.id, "text": r.text, "due_local": r.due_at.astimezone(tz).isoformat(),
                           **({"repeat": r.repeats} if r.repeats else {}), **({"task": r.task} if r.task else {})}
                          for r in rows]}


# --------------------------------------------------------------------- e-mail and calendar (free: links, no account)
@tool("draft_email",
      "Write an e-mail for the user and show it as a draft card. The user sends it with one tap from their own mail "
      "app (Gmail, Outlook or the device's mail app); you cannot send or read e-mails yourself.",
      {"to": {"type": "string", "description": "recipient address(es), comma separated; may be empty"},
       "subject": {"type": "string"}, "body": {"type": "string", "description": "the full text, with greeting and closing"}},
      ["subject", "body"])
def _draft_email(args: dict, ctx: ToolContext) -> dict:
    to = ", ".join(a.strip() for a in str(args.get("to") or "").replace(";", ",").split(",") if "@" in a)[:500]
    ctx.ui.append({"type": "email", "to": to, "subject": str(args.get("subject", ""))[:300],
                   "body": str(args.get("body", ""))[:6000]})
    return {"shown_to_user": True, "note": "The draft is visible with buttons to send it from the user's mail app. "
                                           "Do not repeat the whole text; one short sentence is enough."}


@tool("create_event",
      "Create a calendar appointment: shows it with buttons to add it to Google Calendar, Outlook or the phone's "
      "calendar (.ics), and sets a reminder in Simon before it starts.",
      {"title": {"type": "string"},
       "start": {"type": "string", "description": "local date-time ISO, e.g. 2026-12-24T18:00"},
       "end": {"type": "string", "description": "local date-time ISO; empty = one hour"},
       "location": {"type": "string"}, "details": {"type": "string"},
       "remind_minutes": {"type": "integer", "description": "reminder this many minutes before; default 15, 0 = none"}},
      ["title", "start"])
def _create_event(args: dict, ctx: ToolContext) -> dict:
    start = _parse_local(args["start"])
    end = _parse_local(args["end"]) if args.get("end") else start + timedelta(hours=1)
    if end <= start:
        end = start + timedelta(hours=1)
    title = str(args["title"])[:200]
    minutes = args.get("remind_minutes")
    minutes = 15 if minutes is None else max(0, min(int(minutes), 7 * 24 * 60))
    reminder_id = None
    if minutes and start - timedelta(minutes=minutes) > utcnow():
        with SessionLocal() as s:
            r = Reminder(text=title, due_at=start - timedelta(minutes=minutes), user_id=ctx.user_id)
            s.add(r)
            s.commit()
            reminder_id = r.id
    tz = ZoneInfo(store.get_settings()["timezone"])
    ctx.ui.append({"type": "event", "title": title, "start": start.isoformat(), "end": end.isoformat(),
                   "location": str(args.get("location") or "")[:300], "details": str(args.get("details") or "")[:2000],
                   "timezone": str(tz)})
    return {"shown_to_user": True, "start_local": start.astimezone(tz).isoformat(), "end_local": end.astimezone(tz).isoformat(),
            "simon_reminder": f"{minutes} min before" if reminder_id else None,
            "note": "The appointment card with the calendar buttons is visible. Confirm it in one short sentence."}


# --------------------------------------------------------------------- smart home (Home Assistant)
HA_DOMAINS = ("light", "switch", "fan", "climate", "cover", "media_player", "scene", "script", "vacuum", "sensor",
              "binary_sensor")
HA_BLOCKED = ("lock", "alarm_control_panel")  # doors and alarms: only in the Home Assistant app itself


def _ha(method: str, path: str, body: dict | None = None):
    if not (settings.ha_url and settings.ha_token):
        raise RuntimeError("Smart home is not connected. The administrator adds HA_URL and HA_TOKEN "
                           "(Home Assistant: Profile, Long-lived access token) in the environment variables.")
    r = HTTP.request(method, settings.ha_url.rstrip("/") + "/api/" + path, json=body, timeout=10,
                     headers={"Authorization": f"Bearer {settings.ha_token}"})
    if r.status_code >= 400:
        raise RuntimeError(f"Home Assistant answered {r.status_code}: {r.text[:200]}")
    return r.json() if r.content else {}


@tool("smart_home_devices",
      "List the user's smart home devices (Home Assistant) with their current state: lights, switches, heating, "
      "blinds, media players, sensors (temperature ...). Use it before controlling a device to find its entity_id.",
      {"search": {"type": "string", "description": "optional word to filter by, e.g. kitchen or temperature"}})
def _smart_home_devices(args: dict, ctx: ToolContext) -> dict:
    try:
        states = _ha("GET", "states")
    except RuntimeError as err:
        return {"error": str(err)}
    word = str(args.get("search") or "").lower()
    out = []
    for st in states:
        domain = st["entity_id"].split(".")[0]
        name = st.get("attributes", {}).get("friendly_name") or st["entity_id"]
        if domain not in HA_DOMAINS or (word and word not in f"{st['entity_id']} {name}".lower()):
            continue
        attrs = st.get("attributes", {})
        item = {"entity_id": st["entity_id"], "name": name, "state": st["state"]}
        for key in ("unit_of_measurement", "brightness", "current_temperature", "temperature", "current_position"):
            if attrs.get(key) is not None:
                item[key] = attrs[key]
        out.append(item)
    return {"devices": out[:80], "more": max(0, len(out) - 80)}


@tool("smart_home_control",
      "Control a smart home device (Home Assistant): switch lights, plugs and fans on/off, dim lights, set the "
      "heating temperature, open/close blinds, run a scene or script, play/pause media. Not for door locks or alarms.",
      {"entity_id": {"type": "string", "description": "from smart_home_devices, e.g. light.kitchen"},
       "action": {"type": "string", "enum": ["turn_on", "turn_off", "toggle", "set_temperature", "open", "close",
                                              "play", "pause"]},
       "brightness_pct": {"type": "integer", "description": "lights: 1-100"},
       "temperature": {"type": "number", "description": "climate: target temperature"}},
      ["entity_id", "action"])
def _smart_home_control(args: dict, ctx: ToolContext) -> dict:
    entity = str(args["entity_id"]).strip()
    domain = entity.split(".")[0]
    if domain in HA_BLOCKED:
        return {"error": "For safety, door locks and alarm systems are only controlled in the Home Assistant app."}
    if domain not in HA_DOMAINS:
        return {"error": f"Unknown device type '{domain}'"}
    action = args["action"]
    service_domain, service, data = domain, action, {"entity_id": entity}
    if action == "set_temperature":
        service_domain, data["temperature"] = "climate", args.get("temperature")
    elif action in ("open", "close"):
        service_domain, service = "cover", f"{action}_cover"
    elif action in ("play", "pause"):
        service_domain, service = "media_player", f"media_{action}"
    elif domain in ("sensor", "binary_sensor"):
        return {"error": "Sensors can only be read, not switched."}
    elif domain in ("scene", "script"):
        service = "turn_on"
    if action == "turn_on" and domain == "light" and args.get("brightness_pct"):
        data["brightness_pct"] = max(1, min(int(args["brightness_pct"]), 100))
    try:
        _ha("POST", f"services/{service_domain}/{service}", data)
        state = _ha("GET", f"states/{entity}")
    except RuntimeError as err:
        return {"error": str(err)}
    log_activity("smart_home", f"{entity}: {service}", user_id=ctx.user_id)
    return {"done": True, "entity_id": entity, "state_now": state.get("state")}


@tool("cancel_reminder", "Cancel a scheduled reminder.", {"id": {"type": "integer"}}, ["id"])
def _cancel_reminder(args: dict, ctx: ToolContext) -> dict:
    with SessionLocal() as s:
        r = s.get(Reminder, int(args["id"]))
        if not r or r.user_id != ctx.user_id:
            return {"error": "Reminder not found"}
        r.status = "cancelled"
        s.commit()
    return {"cancelled": True}
