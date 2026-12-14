#!/bin/sh
set -eu
python -m ruff check server tests scripts
python -m ruff format --check server tests scripts
python -m mypy server
python -m pytest
(cd web && npx prettier --check '*.tsx' '*.ts' '*.css' index.html && npm run build)
tmp=$(mktemp -d)
export DATA_DIR="$tmp/data" LIBRARY_DIR="$tmp/roms" PUBLIC_URL=""
python scripts/demo.py "$LIBRARY_DIR"
python -m uvicorn server.main:app --no-access-log &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true; rm -rf "$tmp"' EXIT
for i in $(seq 1 50); do
  kill -0 "$pid"
  if curl -fs http://127.0.0.1:8000/health >/dev/null; then break; fi
  sleep .2
done
kill -0 "$pid"
(cd web && npm test)
