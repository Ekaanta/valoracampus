"""All settings come from environment variables / the root .env file.

Nothing secret is ever hard-coded: swapping the developer's test keys for the
client's keys is a .env (or Vercel environment variable) change only.
"""
import os

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_database_url() -> str | None:
    """Vercel storage integrations may add a prefix (e.g. STORAGE_DATABASE_URL). Accept those too.

    Returns the name of the variable that was used (never its value).
    """
    for name in ("DATABASE_URL", "POSTGRES_URL"):
        if os.environ.get(name):
            return name
    for name, value in sorted(os.environ.items()):
        upper = name.upper()
        if value and upper.endswith(("_DATABASE_URL", "_POSTGRES_URL")) and "UNPOOLED" not in upper:
            os.environ["DATABASE_URL"] = value
            return name
    return None


DATABASE_URL_SOURCE = _find_database_url()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    # --- access -------------------------------------------------------------
    # Login page on/off. Off = anyone with the link can use SIMON. Turn on with REQUIRE_LOGIN=true.
    require_login: bool = False
    app_password: str = "change-me"
    jwt_secret: str = "change-me-too"
    cors_origins: str = "http://localhost:5173"

    # --- storage (Vercel/Neon set DATABASE_URL or POSTGRES_URL) --------------
    database_url: str = Field("postgresql+psycopg://simon:simon@localhost:5432/simon",
                              validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_URL"))

    # --- persona ------------------------------------------------------------
    assistant_name: str = "SIMON"
    language: str = "de"  # de | en: default language (the app can switch per device)
    timezone: str = "Europe/Berlin"
    default_city: str = "Berlin"
    tts_voice_de: str = "de-DE-ConradNeural"  # native German voice (edge-tts)
    tts_voice_en: str = "en-GB-RyanNeural"
    # German voice through Fish Audio (free model s2.1-pro-free only); empty key = standard voice above
    fish_audio_key: str = ""
    fish_voice_id: str = "52c4b7e78af343d7aed558478a19e6cb"  # German: "Jens Deutsche Stimme", licensed, deep, calm
    fish_voice_id_en: str = "c700b259c8554960b218a7cb275ee565"  # English: "SUPER AI ASSISTANT - Jarvis", licensed, calm

    def voice_for(self, lang: str | None) -> str:
        return self.tts_voice_en if lang == "en" else self.tts_voice_de

    def lang(self, lang: str | None) -> str:
        """The requested language if supported, otherwise the default."""
        return lang if lang in ("de", "en") else (self.language if self.language in ("de", "en") else "de")

    # --- AI providers, tried in this order (free first) ---------------------
    # 1) FreeLLMAPI: one OpenAI-compatible endpoint in front of many free providers (own server)
    freellmapi_url: str = "http://127.0.0.1:3001/v1"  # 127.0.0.1, not localhost: avoids a ~2 s IPv6 retry on Windows
    freellmapi_key: str = ""
    freellmapi_model: str = "auto"
    # 2) Direct free tiers, used where FreeLLMAPI cannot run (e.g. Vercel)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    groq_backup_model: str = "openai/gpt-oss-20b"  # own rate limit; "" turns it off
    # more Groq models with the same free key: each has its own per-minute and per-day limit, so long chats
    # keep going when the first ones are used up (a model Groq no longer offers is skipped for hours)
    groq_extra_models: str = "qwen/qwen3.8-27b"  # Dec 2026: the Llama models are no longer offered
    gemini_api_key: str = ""
    gemini_model: str = "gemini-flash-lite-latest"  # fast (about 1.5 s, also reads images); "gemini-flash-latest" can hang
    openrouter_api_key: str = ""
    openrouter_model: str = ""  # e.g. a ":free" model id from openrouter.ai/models
    cloudflare_account_id: str = ""  # Cloudflare Workers AI: free 10,000 neurons per day
    cloudflare_api_token: str = ""
    cloudflare_model: str = "@cf/openai/gpt-oss-120b"
    zai_api_key: str = ""  # Z.ai: free GLM Flash models
    zai_model: str = "glm-4.7-flash"
    # OVHcloud AI Endpoints (EU): free without any key, but only about 2 requests per minute per model
    ovh_url: str = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
    ovh_model: str = "gpt-oss-120b,Qwen3.6-27B,Meta-Llama-3_3-70B-Instruct,gpt-oss-20b"  # comma list, each model has its own limit; "" = off
    # pictures (see app/media.py): models that read images, and one that creates them ("" = off)
    vision_model_groq: str = "qwen/qwen3.8-27b"  # Groq's vision model (Dec 2026, see console.groq.com/docs/vision)
    vision_model_ovh: str = "Qwen2.5-VL-72B-Instruct"
    image_model_ovh: str = "stable-diffusion-xl-base-v10"
    cloudflare_image_model: str = "@cf/black-forest-labs/flux-1-schnell"  # with the Cloudflare keys: reliable, free daily quota
    pollinations_key: str = ""  # optional free key from enter.pollinations.ai: fewer limits than without a key
    # moving video scenes: free Hugging Face Spaces running LTX-Video (comma list, tried in turn; "" = off,
    # then videos use moving pictures only). HF_TOKEN (free account, huggingface.co/settings/tokens) = more free GPU time
    video_spaces: str = "lightricks-ltx-video-distilled"
    hf_token: str = ""
    # free picture Spaces on Hugging Face (no key; HF_TOKEN gives more free GPU time). No watermark.
    image_spaces: str = "black-forest-labs/FLUX.1-schnell"
    # smart home: a Home Assistant server (free, open source) reachable from the internet, e.g. via Nabu Casa or a
    # tunnel; the token is a long-lived access token from the Home Assistant profile page. Empty = not connected
    ha_url: str = ""
    ha_token: str = ""
    # 3) Ollama: local models on the server (leave empty where no Ollama runs)
    ollama_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = ""
    # 4) Optional paid provider: NEVER used without the user's explicit approval
    paid_name: str = ""
    paid_url: str = ""
    paid_key: str = ""
    paid_model: str = ""
    paid_cost_note: str = ""  # shown to the user before approval, e.g. "~$0.60 per 1M tokens"

    # HeyGen: talking-person videos in high quality. PAID: only after the user tapped the button with the price
    heygen_api_key: str = ""
    heygen_resolution: str = "720p"  # 720p | 1080p
    heygen_usd_per_minute: float = 2.31  # for the estimate on the button (Dec 2026, photo avatar, Avatar IV)
    heygen_daily_limit: int = 10  # videos per day for the whole app, protects the credit
    heygen_voice_female: str = ""  # optional HeyGen voice ids; empty = a native public voice in the script's language
    heygen_voice_male: str = ""

    # speech-to-text fallback (browsers without built-in speech recognition)
    stt_model: str = "whisper-large-v3"

    frontend_dist: str = "../frontend/dist"

    @field_validator("database_url")
    @classmethod
    def _use_psycopg3(cls, url: str) -> str:
        # Hosted Postgres URLs come as postgres:// or postgresql://; SQLAlchemy needs the driver name.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url


settings = Settings()
