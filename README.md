# SIMON – personal AI assistant

A self-hosted, JARVIS-style assistant: voice + text conversation, long-term memory,
free-first AI routing, tools, and a confirmation step for every sensitive action.
One responsive web app (installable as an app) for iPhone, Android, tablets, Windows and Mac.

## Architecture

```
 Browser / phone (React PWA)  ──HTTPS──►  SIMON API (FastAPI, Python)
   voice in: browser speech recognition        │
   voice out: /api/tts (edge-tts)              ├─ agent.py   prompt + tool loop (streaming)
                                               ├─ llm.py     free-first router ─┬─► FreeLLMAPI ─► Gemini, Groq, Cerebras,
                                               │                                │                 Mistral, OpenRouter, … (free tiers)
                                               │                                ├─► Ollama (local model on the server)
                                               │                                └─► paid model ONLY after user approval
                                               ├─ memory.py  long-term memory (auto-extracted facts + search)
                                               ├─ tools.py   weather, crypto, stocks, web search, maps, reminders …
                                               └─ PostgreSQL conversations, memories, approvals, activity log
```

| Part | What it does |
|---|---|
| `backend/app/llm.py` | Tries FreeLLMAPI first (which itself rotates across many free providers with quota tracking), then the local Ollama model. Failed providers cool down and every switch is logged. A paid provider is never used automatically: the UI shows provider, model, reason and cost note and asks first. |
| `backend/app/memory.py` | After every exchange, extracts durable facts about the user (name, preferences, projects, decisions…) and stores them. Recent memories go into every prompt; older conversations are searchable. Viewable / editable / deletable in the **Memory** page. |
| `backend/app/tools.py` | All capabilities. Tools marked `sensitive=True` (money, publishing, deleting) are only *prepared*; they run after **Confirm** or an explicit "yes" in a following message. |
| `backend/app/agent.py` | System prompt, conversation history, streaming answer, tool-calling loop. |
| `frontend/` | React PWA: animated orb, chat, voice mode, charts, approval cards, Memory / Activity / AI Providers pages. |

## What works in this version

- Real-time voice conversation: one tap and the microphone stays open; SIMON answers aloud and listens
  again by himself. A short pause does not cut your sentence; if you go on while he is thinking, he waits
  and joins both parts. Talk over him and he stops at once and answers what you said, knowing how much of
  his answer you heard. Another tap ends the conversation. When you ask by voice he says a short phrase
  at once ("Moment.") while he works out the answer; the microphone can be muted during a conversation.
- Files in the chat: PDF, Word (.docx) and text files – Simon reads them and answers questions about them
- Video studio (free): "make me a video/reel about …" – Simon writes the scenes, the app makes a picture per
  scene, records the voice-over in Simon's voice and renders the video in the browser (slow zoom, cross-fades,
  subtitles; 9:16 reel, 16:9 or square) to watch and download – see `frontend/src/video.js`
- News (Google News), Wikipedia and currency conversion (today's rates) – free, no key
- Optional free keys that make pictures more reliable: `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`
  (FLUX pictures, free daily quota) and `POLLINATIONS_KEY` (enter.pollinations.ai)
- Pictures: attached pictures are read by a free vision model (Groq Qwen 3.8 with the Groq key, models marked
  "reads pictures" in the administration, OVHcloud Qwen2.5-VL without a key, or Gemini); Simon can also create
  pictures (Pollinations FLUX, OVHcloud Stable Diffusion XL – both free, no key) – see `backend/app/media.py`
- Long memory: facts about the user (up to 150), the last 24 messages of a conversation and a running
  summary of everything older
- Persistent memory, synced across devices (everything is stored on the server)
- Free-first routing FreeLLMAPI → Ollama → paid-with-approval, failover + activity log
- Tools: weather & forecast, crypto price + chart + simple analysis (RSI/trend), stock charts, web search,
  read web page, Google Maps route link, reminders with notifications, memory search
- Confirmation system: demonstrated with crypto orders (prepared and confirmed, but **no exchange is connected yet**, so nothing is bought)
- Activity log, provider status page, login, installable PWA

Planned for later phases (not in this version): AI video production, Instagram publishing,
exchange / eBay order execution, email & calendar, PC file management, self-improvement agent.

## Run locally (Windows / Mac / Linux)

Requirements: Python 3.11+, Node 20+, a Postgres database (e.g. a free Neon database) or SQLite for tests.

1. `cp .env.example .env` and fill in `DATABASE_URL` and at least one AI key (e.g. `GROQ_API_KEY`).
2. Backend:
   ```bash
   cd backend
   python -m venv .venv && .venv/Scripts/activate      # Linux/Mac: source .venv/bin/activate
   pip install -r ../requirements.txt
   uvicorn app.main:app --reload --port 8000
   ```
3. Frontend:
   ```bash
   cd frontend && npm install && npm run dev
   ```
   Open http://localhost:5173. On the very first start, create the administrator account on the setup page.

## Deploy on Vercel (live demo link)

Vercel cannot run Docker, so FreeLLMAPI and Ollama are not available there. On Vercel, SIMON
calls the free tiers of Groq / Gemini / OpenRouter directly; everything else works the same.
`vercel.json` already configures the build (React app) and the API (`api/index.py`, Python).

1. vercel.com → **Add New → Project** → import this GitHub repository → **Deploy**
   (no build settings to change).
2. Project → **Storage → Create Database → Neon (Postgres)** → connect it to the project.
   This adds `DATABASE_URL` automatically.
3. Project → **Settings → Environment Variables**:

   | Name | Value |
   |---|---|
   | `JWT_SECRET` | optional: a long random string for login tokens (otherwise generated once and kept in the database) |
   | `GROQ_API_KEY` | from console.groq.com (free) |
   | `GEMINI_API_KEY` | from aistudio.google.com (free) – optional second provider |
   | `TIMEZONE`, `DEFAULT_CITY`, `LANGUAGE`, `TTS_VOICE_DE`, `TTS_VOICE_EN` | optional |
   | `FISH_AUDIO_KEY` | optional: German voice from Fish Audio (free model only), from fish.audio → API keys |

4. **Deployments → Redeploy**. Open `https://<project>.vercel.app/api/health` – it should show
   `"database": "ok"` and the configured AI providers. Then open the main URL and log in.

Every `git push` to `main` deploys automatically. On phones, open the link and use
"Add to Home Screen" to install SIMON like an app.

## Deploy on an own server (Docker, one command)

See **[docs/SERVER.md](docs/SERVER.md)**. In short, on a Linux server with the domain's DNS pointing to it:

```bash
git clone <repo> simon && cd simon
cp .env.example .env && nano .env      # DOMAIN, DATABASE_URL, API keys
sudo bash deploy/install.sh            # installs Docker, starts SIMON + HTTPS, starts again after every reboot
```
