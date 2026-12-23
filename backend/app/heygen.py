"""HeyGen: talking-person videos in high quality. PAID, so it only runs after the user tapped the button that
shows the estimated price (see Talk.jsx), and never more often than HEYGEN_DAILY_LIMIT per day for the whole app.

The key is the server setting HEYGEN_API_KEY; it never reaches the browser. Without it only the free lip sync is offered.
Steps (https://developers.heygen.com/docs/image-to-video): upload the person's picture, start the video with the script
and a HeyGen voice, then the app asks for the state until it is ready (one to several minutes).

The video is one Picture row (My files). While it is being made the row has the mime type WORKING and its data is
"heygen:<video id>". A finished video is copied into the database when it is small enough for the hosting's limits;
a bigger one stays at HeyGen and /api/media/<key> forwards to a fresh link each time (their links expire).
"""
from __future__ import annotations

import hashlib
import hmac
import io
import secrets

import httpx

from .accounts import _secret
from .config import settings

BASE = "https://api.heygen.com"
WORKING = "application/x-heygen"
MARK = b"heygen:"
MAX_SCRIPT = 5000  # characters HeyGen accepts per video
KEEP_BYTES = 4_000_000  # Vercel sends at most 4.5 MB per answer
_voices: dict[tuple[str, str], str] = {}  # (language, gender) -> voice id


class HeyGenError(Exception):
    """code: credit | key | busy | failed (the app shows its own message for each)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def enabled() -> bool:
    return bool(settings.heygen_api_key)


def estimate(script: str) -> float:
    """About what the video costs in US dollars (about 2.4 spoken words per second)."""
    minutes = max(1.0, len(script.split()) / 2.4) / 60
    return round(max(0.01, minutes * settings.heygen_usd_per_minute), 2)


def row_key(user_id: int | None, card_id: str) -> str:
    """The same card always leads to the same video (no second charge); nobody else can guess the address."""
    return "hg-" + hmac.new(_secret().encode(), f"{user_id}:{card_id}".encode(), hashlib.sha256).hexdigest()[:36]


def _call(method: str, path: str, **kw) -> dict:
    headers = {"X-Api-Key": settings.heygen_api_key, **kw.pop("headers", {})}
    try:
        r = httpx.request(method, BASE + path, headers=headers, timeout=kw.pop("timeout", 20), **kw)
    except httpx.HTTPError as err:
        raise HeyGenError("busy", type(err).__name__) from err
    if r.status_code < 300:
        return r.json()
    try:
        error = r.json().get("error") or {}
        detail = f"{r.status_code} {error.get('code', '')}: {error.get('message', '')}"[:300]
    except Exception:
        detail = str(r.status_code)
    code = {401: "key", 402: "credit", 403: "key", 429: "busy"}.get(r.status_code, "busy" if r.status_code >= 500 else "failed")
    raise HeyGenError(code, detail)


def voice_for(lang: str, gender: str) -> str:
    chosen = settings.heygen_voice_male if gender == "male" else settings.heygen_voice_female
    if chosen:
        return chosen
    if (lang, gender) not in _voices:
        found = _call("GET", "/v3/models/audio/voices",
                      params={"type": "public", "language": lang, "gender": gender, "limit": 50}).get("data") or []
        found = [v for v in found if v.get("status") == "ACTIVE"]
        if not found:
            raise HeyGenError("failed", f"No HeyGen voice for {lang}/{gender}")
        native = {"de": "de-DE", "en": "en-US"}.get(lang)
        _voices[(lang, gender)] = next((v for v in found if v.get("locale") == native), found[0])["voice_id"]
    return _voices[(lang, gender)]


def start(picture: bytes, mime: str, script: str, lang: str, gender: str, title: str) -> str:
    """Starts the (paid) video and returns HeyGen's video id."""
    voice = voice_for(lang, gender)
    if mime not in ("image/jpeg", "image/png"):  # HeyGen reads JPEG and PNG only
        from PIL import Image
        out = io.BytesIO()
        Image.open(io.BytesIO(picture)).convert("RGB").save(out, "JPEG", quality=92)
        picture, mime = out.getvalue(), "image/jpeg"
    asset = _call("POST", "/v3/assets", files={"file": (f"person.{mime.split('/')[1]}", picture, mime)})["data"]["asset_id"]
    body = {"type": "image", "image": {"type": "asset_id", "asset_id": asset}, "script": script, "voice_id": voice,
            "resolution": settings.heygen_resolution, "aspect_ratio": "auto", "title": title[:80]}
    once = {"Idempotency-Key": secrets.token_hex(16)}  # a repeated request cannot start (and charge) a second video
    try:
        made = _call("POST", "/v3/videos", json=body, headers=once)
    except HeyGenError as err:
        if err.code != "busy":
            raise
        made = _call("POST", "/v3/videos", json=body, headers=once)
    return made["data"]["video_id"]


def video(video_id: str) -> dict:
    """{status: pending | processing | completed | failed, video_url, failure_message ...}"""
    return _call("GET", f"/v3/videos/{video_id}")["data"]


def download(url: str) -> bytes | None:
    """The finished video, or None when it is too big to keep in the database (or not reachable)."""
    try:
        data = bytearray()
        with httpx.stream("GET", url, timeout=25, follow_redirects=True) as r:
            if r.status_code != 200:
                return None
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data) > KEEP_BYTES:
                    return None
        return bytes(data) or None
    except httpx.HTTPError:
        return None
