# SIMON on an own server (Docker)

SIMON runs in Docker on any Linux server (tested target: Ubuntu 22.04/24.04 or Debian 12, e.g. STRATO Linux VPS).

- **One command** starts everything: `sudo bash deploy/install.sh`
- **Keys stay out of the code**: they live only in the `.env` file on the server (never in Git, never in the image).
- **Runs in the background 24/7** and **starts by itself after every reboot** (Docker starts at boot, the
  containers have `restart: always`).
- **HTTPS** for your domain is set up and renewed automatically (Caddy + Let's Encrypt).
- **Works while the app is closed**: routines with a task (e.g. "every morning at 7, my briefing") are carried
  out on the server when no phone has the app open; the answer waits in a new conversation and appears on the
  Activity page.

## What runs

| Container | What it does |
|---|---|
| `simon` | The app: web app + API (port 8000, only inside Docker) |
| `caddy` | The web server in front: ports 80/443, HTTPS certificate for `DOMAIN` |
| `db` (optional) | Own Postgres database on the server (`--profile localdb`) |

## Before you start

1. **DNS**: the domain's **A record** (e.g. `simon.life`, optionally also `www`) points to the server's IP address.
   Set it where the domain is registered (e.g. STRATO → Domains → DNS). It can take up to an hour to work.
2. **SSH access** to the server as root (or a user with sudo). An SSH key is better than a password.

## Install (first time)

```bash
# 1) log in to the server
ssh root@<server-ip>

# 2) get the code (private repo: use a deploy key or a personal access token)
apt-get update && apt-get install -y git
git clone https://github.com/<owner>/<repo>.git simon
cd simon

# 3) settings and keys
cp .env.example .env
nano .env          # DOMAIN, DATABASE_URL and the API keys (copy them from Vercel → Settings → Environment Variables)

# 4) start
sudo bash deploy/install.sh
```

The first build takes a few minutes. When it says `SIMON is running: https://<domain>`, open that address.
On the iPhone: open it in Safari → Share → **Add to Home Screen** (and delete the old icon).

### Database: keep it or move it

- **Keep the current database (simplest)**: put the existing Neon address into `DATABASE_URL`. All users,
  conversations, memories and files stay as they are.
- **Own database on the server**: set `POSTGRES_PASSWORD` and
  `DATABASE_URL=postgresql+psycopg://simon:<password>@db:5432/simon`. `install.sh` then also starts Postgres.
  (To bring the old data along, dump it from Neon with `pg_dump` and load it with `psql` into the new database.)

## Daily use

| Task | Command (in the project folder) |
|---|---|
| Status | `docker compose ps` |
| Log | `docker compose logs -f --tail 100 simon` |
| Restart | `docker compose restart simon` |
| Update to the newest code | `sudo bash deploy/update.sh` |
| Change a key | `nano .env` then `docker compose up -d` |
| Stop | `docker compose down` (data and certificates are kept) |

## Move to another server (a few minutes)

1. Point the DNS A record to the new server.
2. Copy the project folder **including `.env`** (e.g. `scp -r simon root@<new-ip>:~/`), or clone the repo again
   and copy only `.env`.
3. On the new server: `cd simon && sudo bash deploy/install.sh`.

With an own database (`localdb`), also move the data: `docker compose exec db pg_dump -U simon simon > simon.sql`
on the old server, and after the first start on the new one:
`docker compose exec -T db psql -U simon simon < simon.sql`.

## Safety notes

- `.env` holds all keys: it is readable by root only (`install.sh` sets `chmod 600`). Never commit or send it.
- Only ports 80 and 443 are opened for SIMON; the app and the database are not reachable from outside.
- Vercel keeps working independently, so it can stay as a fallback until the server is confirmed.
