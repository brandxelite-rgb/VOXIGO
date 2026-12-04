#!/bin/sh
# Starts a private, login-gated server. Does not enable outbound provider sends.
set -eu
cd "$(dirname "$0")/.."
for f in .env.release .env.identity; do
  if [ ! -f "$f" ]; then printf '%s\n' "Set up $f using its example; see SERVER_DEPLOY.md." >&2; exit 1; fi
done
if [ ! -f deploy/evidence.json ]; then
  umask 077
  cp deploy/evidence.example.json deploy/evidence.json
  chmod 0644 deploy/evidence.json
fi
if ! command -v docker >/dev/null 2>&1; then printf '%s\n' 'Docker with Compose is required.' >&2; exit 1; fi
docker compose --env-file .env.release -f compose.release.yaml config --quiet
docker compose --env-file .env.release -f compose.release.yaml build portal tasks
docker compose --env-file .env.release -f compose.release.yaml run --rm --no-deps --entrypoint python portal release.py check
docker compose --env-file .env.release -f compose.release.yaml up -d portal tasks identity edge
