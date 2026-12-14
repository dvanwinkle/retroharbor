#!/bin/sh
set -eu
tmp=$(mktemp -d)
python3 scripts/demo.py "$tmp/library"
before=$(cksum "$tmp/library/gb/Moon Bay.gb")
id=$(docker run -d -p 127.0.0.1::8000 -v "$tmp/library:/library:ro" "$1")
trap 'docker rm -fv "$id" >/dev/null; rm -rf "$tmp"' EXIT
request() {
  route=$1; shift
  port=$(docker port "$id" 8000/tcp | head -1 | cut -d: -f2)
  curl -fsS -H 'Host: localhost:8000' -H 'Origin: http://localhost:8000' -H 'X-Requested-With: web' -H 'Content-Type: application/json' -b "$tmp/session" -c "$tmp/session" "http://127.0.0.1:$port$route" "$@"
}
ready() {
  for i in $(seq 1 40); do
    if request /health 2>/dev/null | grep -q true; then return; fi
    sleep .5
  done
  docker logs "$id"
  exit 1
}
ready
request / | grep -q RetroHarbor
request /api/v1/auth/setup -d '{"name":"tester","password":"synthetic test password"}'
request /api/v1/scan -d '{}'
for i in $(seq 1 30); do
  if request /api/v1/library | grep -q '10 files indexed'; then break; fi
  sleep .5
done
key=$(request /api/v1/library | python3 -c 'import json,sys; games=json.load(sys.stdin)["games"]; assert len(games)==10; print(games[0]["id"])')
request /api/v1/collections -d "{\"name\":\"Weekend\",\"games\":[\"$key\"]}"
docker restart "$id" >/dev/null
ready
request /api/v1/library | grep -q Weekend
test "$before" = "$(cksum "$tmp/library/gb/Moon Bay.gb")"
echo "Container restart and import passed"
