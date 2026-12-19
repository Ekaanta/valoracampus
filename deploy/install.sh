#!/usr/bin/env bash
# SIMON on a fresh Linux server (Ubuntu or Debian), with one command from the project folder:
#
#   sudo bash deploy/install.sh
#
# It installs Docker if needed, makes Docker start at every boot, checks the .env file and starts SIMON
# (app + HTTPS web server). Running it again is safe: it rebuilds and restarts with the current code.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "$(id -u)" -ne 0 ]; then echo "Please run it as root: sudo bash deploy/install.sh"; exit 1; fi

if ! command -v docker >/dev/null 2>&1; then
  echo "==> Installing Docker (official install script from get.docker.com)"
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker >/dev/null

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo
  echo "==> .env was created from .env.example."
  echo "    Fill in DOMAIN, DATABASE_URL and the API keys:  nano .env"
  echo "    Then run this script again."
  exit 1
fi
chmod 600 .env  # only root can read the keys

DOMAIN=$(grep -E '^DOMAIN=' .env | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'" | xargs || true)
if [ -z "$DOMAIN" ]; then echo "Please set DOMAIN=... in .env (e.g. DOMAIN=simon.life)"; exit 1; fi
if ! grep -qE '^DATABASE_URL=.+' .env; then echo "Please set DATABASE_URL=... in .env"; exit 1; fi

# an active firewall must let the web through (SSH stays as it is)
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw allow 443/udp >/dev/null
fi

PROFILE=""
if grep -qE '^DATABASE_URL=.*@db:5432' .env; then PROFILE="--profile localdb"; fi  # own Postgres on this server

echo "==> Building and starting SIMON (the first build takes a few minutes)"
docker compose $PROFILE up -d --build

echo "==> Waiting for SIMON to answer"
for _ in $(seq 1 40); do
  if docker compose exec -T simon python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)" >/dev/null 2>&1; then
    docker compose ps
    echo
    echo "SIMON is running:  https://$DOMAIN"
    echo "(The HTTPS certificate is fetched on the first visit; DNS for $DOMAIN must point to this server.)"
    exit 0
  fi
  sleep 3
done
echo "SIMON did not answer yet. Look at the log:  docker compose logs --tail 80 simon"
exit 1
