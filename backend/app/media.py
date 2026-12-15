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
import io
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
    # No key: FLUX on its free Hugging Face Space (about 6 s). Pollinations without a key is NOT used: it stamps
    # "pollinations.ai" on every picture, and pictures from Simon never carry a watermark.
    headers = {"Authorization": f"Bearer {settings.hf_token}"} if settings.hf_token else {}
    for space in [s.strip().rstrip("/") for s in settings.image_spaces.split(",") if s.strip()]:
        base = (space if space.startswith("http") else f"https://{space.replace('/', '-').replace('.', '-').lower()}.hf.space") + "/gradio_api"
        try:
            with httpx.Client(timeout=20, follow_redirects=True, headers=headers) as c:
                start = c.post(f"{base}/call/infer", json={"data": [prompt, 0, True, min(w, 1024), min(h, 1024), 4]})
                event = start.json().get("event_id") if start.status_code == 200 else None
                if not event:
                    log_activity("image_fallback", f"{space}: start answered {start.status_code}")
                    continue
                text = c.get(f"{base}/call/infer/{event}", timeout=35).text  # server-sent events
                found = re.search(r'"url":\s*"([^"]+)"', text)
                if not found:
                    log_activity("image_fallback", f"{space}: no picture ({text.strip()[-160:]})")
                    continue
                pic = c.get(found.group(1), timeout=20)
                if pic.status_code == 200 and len(pic.content) > 4000:
                    return pic.content, _mime(pic.content), "FLUX (Hugging Face)"
                log_activity("image_fallback", f"{space}: download answered {pic.status_code}")
        except Exception as err:
            log_activity("image_fallback", f"{space} not reachable ({type(err).__name__})")
    if settings.ovh_url and settings.image_model_ovh:  # OVHcloud Stable Diffusion XL: free without a key, slower (~40 s)
        try:
            r = httpx.post(f"{settings.ovh_url.rstrip('/')}/images/generations", timeout=45,
                           json={"model": settings.image_model_ovh, "prompt": prompt, "n": 1, "size": size})
            if r.status_code == 200:
                item = (r.json().get("data") or [{}])[0]
                if item.get("b64_json"):
                    raw = base64.b64decode(item["b64_json"])
                    return raw, _mime(raw), "OVHcloud (Stable Diffusion XL)"
            log_activity("image_fallback", f"OVHcloud image model answered {r.status_code}")
        except Exception as err:
            log_activity("image_fallback", f"OVHcloud image model not reachable ({type(err).__name__})")
    # Last resort, when every other free service is busy or out of free time: Pollinations without a key. It
    # stamps a small "pollinations.ai" in the bottom corner, so the picture is made a little taller and that
    # strip is cut off: pictures from Simon never carry a watermark.
    try:
        extra = max(48, round(h * 0.08))
        r = httpx.get(f"https://image.pollinations.ai/prompt/{quote(prompt)}", timeout=45, follow_redirects=True,
                      params={"width": w, "height": h + extra, "nologo": "true", "seed": random.randint(1, 10**9)})
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image/") and len(r.content) > 4000:
            from PIL import Image
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            cut = round(img.height * extra / (h + extra))
            img = img.crop((0, 0, img.width, img.height - cut))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=90)
            return out.getvalue(), "image/jpeg", "Pollinations (FLUX)"
        log_activity("image_fallback", f"Pollinations answered {r.status_code}")
    except Exception as err:
        log_activity("image_fallback", f"Pollinations not reachable ({type(err).__name__})")
    return None


# ------------------------------------------------------------------ moving pictures (AI video clips)
# A picture of a video scene is brought to life by LTX-Video (an open model by Lightricks) on its free Hugging
# Face Space: no key, a 5 to 8 second clip in about 15 seconds. With HF_TOKEN (a free Hugging Face account) the
# daily free GPU time is larger. When the Space is busy or out of free time the app keeps the moving picture.
CLIP_SIZES = {"portrait": (480, 832), "landscape": (832, 480), "square": (640, 640)}  # width, height (multiples of 32)
CLIP_NEGATIVE = "worst quality, inconsistent motion, blurry, jittery, distorted, deformed, text, watermark"


def generate_clip(picture: bytes, mime: str, prompt: str, seconds: float, shape: str = "portrait",
                  deadline: float = 50) -> tuple[bytes, str] | None:
    """(MP4 bytes, service) for a picture brought to life, or None when no free video service delivered one."""
    started = time.time()
    w, h = CLIP_SIZES.get(shape, CLIP_SIZES["portrait"])
    seconds = round(max(2.0, min(float(seconds), 8.0)), 1)
    prompt = " ".join(f"{prompt}. Smooth cinematic camera motion, natural movement.".split())[:900]
    headers = {"Authorization": f"Bearer {settings.hf_token}"} if settings.hf_token else {}
    for space in [s.strip().rstrip("/") for s in settings.video_spaces.split(",") if s.strip()]:
        base = (space if space.startswith("http") else f"https://{space}.hf.space") + "/gradio_api"
        try:
            with httpx.Client(timeout=20, follow_redirects=True, headers=headers) as c:
                ext = mime.split("/")[-1].replace("jpeg", "jpg") or "png"
                up = c.post(f"{base}/upload", files={"files": (f"scene.{ext}", picture, mime or "image/png")})
                path = up.json()[0] if up.status_code == 200 else None
                if not path:
                    log_activity("video_fallback", f"{space}: upload answered {up.status_code}")
                    continue
                data = [prompt, CLIP_NEGATIVE, {"path": path, "meta": {"_type": "gradio.FileData"}}, None, h, w,
                        "image-to-video", seconds, 9, random.randint(1, 2**31 - 1), False, 1, True]
                start = c.post(f"{base}/call/image_to_video", json={"data": data})
                event = start.json().get("event_id") if start.status_code == 200 else None
                if not event:
                    log_activity("video_fallback", f"{space}: start answered {start.status_code}")
                    continue
                left = deadline - (time.time() - started)
                if left < 8:
                    return None
                text = c.get(f"{base}/call/image_to_video/{event}", timeout=left).text  # server-sent events
                found = re.search(r'"url":\s*"([^"]+?\.mp4)"', text)
                if not found:
                    log_activity("video_fallback", f"{space}: no clip ({text.strip()[-160:]})")
                    continue
                clip = c.get(found.group(1), timeout=max(5, deadline - (time.time() - started)))
                if clip.status_code == 200 and len(clip.content) > 10_000:
                    return clip.content, "LTX-Video (Hugging Face)"
                log_activity("video_fallback", f"{space}: download answered {clip.status_code}")
        except Exception as err:
            log_activity("video_fallback", f"{space} not reachable ({type(err).__name__})")
    return None
