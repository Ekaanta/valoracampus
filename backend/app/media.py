"""Pictures: reading images the user attaches, and creating images. Free services only.

Reading: a vision model describes the picture and copies every visible text. The description is kept with the
file, so any AI model (also the text-only free ones) can answer questions about it, also follow-up questions.
Order: Groq (Qwen 3.8, with the Groq key) -> models the administrator added and marked "reads pictures"
-> Google Gemini (with GEMINI_API_KEY) -> OVHcloud Qwen2.5-VL (EU, works without any key, but a low limit).

Creating: Cloudflare FLUX (with the Cloudflare keys) -> Pollinations with its free key (POLLINATIONS_KEY)
-> Pollinations without a key (a few pictures, then a pause) -> OVHcloud Stable Diffusion XL (EU, no key,
about one picture per minute). The picture is kept in the database and shown in the chat.
"""
from __future__ import annotations

import base64
import random
import re
import time
from urllib.parse import quote

import httpx

from .config import settings
from .db import log_activity
from .llm import Provider, router

VISION_PROMPT = {
    "de": ("Beschreibe dieses Bild ausführlich für jemanden, der es nicht sehen kann. Sag zuerst, was für ein Bild "
           "es ist (Foto, Screenshot, Dokument, Diagramm, Zeichnung ...). Beschreibe dann den Inhalt: Gegenstände, "
           "Personen (erkenne keine echten Personen namentlich), Umgebung, Farben, Aufbau. Schreib ALLEN sichtbaren "
           "Text wörtlich ab, mit exakten Zahlen und Einheiten; bei Tabellen oder Diagrammen nenne die Werte. Bleib "
           "sachlich und erfinde nichts. Antworte auf Deutsch."),
    "en": ("Describe this image in detail for someone who cannot see it. First say what kind of image it is (photo, "
           "screenshot, document, chart, drawing ...). Then describe the content: objects, people (do not identify "
           "real people by name), setting, colours, layout. Copy ALL visible text exactly, with exact numbers and "
           "units; for tables or charts give the values. Be factual and invent nothing. Answer in English."),
}


def _vision_providers() -> list[Provider]:
    out = []
    if settings.groq_api_key and settings.vision_model_groq:
        out.append(Provider("Groq vision", "https://api.groq.com/openai/v1", settings.groq_api_key,
                            settings.vision_model_groq, timeout=40))
    out += [p for p in router.everything() if p.vision and router.is_on(p)]  # added by the administrator
    if settings.gemini_api_key and settings.gemini_model:
        out.append(Provider("Gemini vision", "https://generativelanguage.googleapis.com/v1beta/openai/",
                            settings.gemini_api_key, settings.gemini_model, timeout=40))
    if settings.ovh_url and settings.vision_model_ovh:  # last: no key needed, but only a few requests per minute
        out.append(Provider("OVHcloud vision", settings.ovh_url, "", settings.vision_model_ovh, timeout=50, keyless=True))
    return out


def describe_image(data: bytes, mime: str, lang: str = "de") -> tuple[str, str]:
    """(description, service) or ("", "") when no vision model could read it."""
    url = f"data:{mime or 'image/jpeg'};base64,{base64.b64encode(data).decode()}"
    prompt = VISION_PROMPT.get(lang, VISION_PROMPT["en"])
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}]}]
    for p in _vision_providers():
        for attempt in (1, 2):
            try:
                resp = p.client().chat.completions.create(model=p.model, max_tokens=2500, messages=messages)
                text = (resp.choices[0].message.content or "") if resp.choices else ""
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # thinking models
                if text:
                    return text, p.name
                break
            except Exception as err:
                if attempt == 1 and getattr(err, "status_code", None) == 429 and p.keyless:
                    time.sleep(8)  # the free tier without a key allows only a few requests per minute
                    continue
                log_activity("vision_fallback", f"{p.name} could not read the image", {"error": f"{type(err).__name__}: {err}"[:300]})
                break
    return "", ""


SHAPES = {"square": (1024, 1024, "1024x1024"), "landscape": (1344, 768, "1536x1024"), "portrait": (768, 1344, "1024x1536")}


def _mime(raw: bytes) -> str:
    return "image/png" if raw[:4] == b"\x89PNG" else "image/webp" if raw[8:12] == b"WEBP" else "image/jpeg"


def generate_image(prompt: str, shape: str = "square") -> tuple[bytes, str, str] | None:
    """(image bytes, mime type, service) or None when no free service delivered a picture."""
    w, h, size = SHAPES.get(shape, SHAPES["square"])
    prompt = " ".join(prompt.split())[:900]
    if settings.cloudflare_account_id and settings.cloudflare_api_token and settings.cloudflare_image_model:
        try:  # Cloudflare Workers AI: free daily quota, reliable
            r = httpx.post(f"https://api.cloudflare.com/client/v4/accounts/{settings.cloudflare_account_id}/ai/run/"
                           f"{settings.cloudflare_image_model}", timeout=30,
                           headers={"Authorization": f"Bearer {settings.cloudflare_api_token}"},
                           json={"prompt": prompt, "steps": 6, "width": min(w, 1024), "height": min(h, 1024)})
            image = (r.json().get("result") or {}).get("image") if r.status_code == 200 else None
            if image:
                raw = base64.b64decode(image)
                return raw, _mime(raw), "Cloudflare (FLUX)"
            log_activity("image_fallback", f"Cloudflare answered {r.status_code}")
        except Exception as err:
            log_activity("image_fallback", f"Cloudflare not reachable ({type(err).__name__})")
    if settings.pollinations_key:
        try:  # Pollinations with a (free) key
            r = httpx.get(f"https://gen.pollinations.ai/image/{quote(prompt)}", timeout=40, follow_redirects=True,
                          params={"model": "flux", "width": w, "height": h, "nologo": "true", "private": "true",
                                  "seed": random.randint(1, 10**9)},
                          headers={"Authorization": f"Bearer {settings.pollinations_key}"})
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) > 4000:
                return r.content, _mime(r.content), "Pollinations (FLUX)"
            log_activity("image_fallback", f"Pollinations (key) answered {r.status_code}")
        except Exception as err:
            log_activity("image_fallback", f"Pollinations (key) not reachable ({type(err).__name__})")
    try:  # Pollinations: free, no key
        url = (f"https://image.pollinations.ai/prompt/{quote(prompt)}?width={w}&height={h}&nologo=true&private=true"
               f"&safe=true&seed={random.randint(1, 10**9)}")
        started = time.time()
        r = httpx.get(url, timeout=25, follow_redirects=True)
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) > 4000:
            return r.content, _mime(r.content), "Pollinations (FLUX)"
        log_activity("image_fallback", f"Pollinations answered {r.status_code} after {time.time() - started:.0f} s")
    except Exception as err:
        log_activity("image_fallback", f"Pollinations not reachable ({type(err).__name__})")
    if settings.ovh_url and settings.image_model_ovh:  # OVHcloud Stable Diffusion XL: free without a key, slower
        try:
            r = httpx.post(f"{settings.ovh_url.rstrip('/')}/images/generations", timeout=30,
                           json={"model": settings.image_model_ovh, "prompt": prompt, "n": 1, "size": size})
            if r.status_code == 200:
                item = (r.json().get("data") or [{}])[0]
                if item.get("b64_json"):
                    raw = base64.b64decode(item["b64_json"])
                    return raw, _mime(raw), "OVHcloud (Stable Diffusion XL)"
            log_activity("image_fallback", f"OVHcloud image model answered {r.status_code}")
        except Exception as err:
            log_activity("image_fallback", f"OVHcloud image model not reachable ({type(err).__name__})")
    return None
