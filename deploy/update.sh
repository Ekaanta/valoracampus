#!/usr/bin/env bash
# Get the newest code from Git and restart SIMON with it (about a minute; the .env stays as it is):
#
#   sudo bash deploy/update.sh
set -euo pipefail
cd "$(dirname "$0")/.."
git pull --ff-only
PROFILE=""
if grep -qE '^DATABASE_URL=.*@db:5432' .env; then PROFILE="--profile localdb"; fi
docker compose $PROFILE up -d --build
docker image prune -f >/dev/null
docker compose ps
