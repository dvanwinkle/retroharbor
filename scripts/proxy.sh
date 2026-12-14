#!/bin/sh
# Temporary TLS endpoint with isolated backend and client networks.
set -eu
tmp=$(mktemp -d)
name="harbor-$(basename "$tmp" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9')"
cleanup(){
  for unit in edge api; do docker rm -fv "$name-$unit" >/dev/null 2>&1 || true; done
  docker network rm "$name-back" "$name-front" >/dev/null 2>&1 || true
  docker volume rm "$name-state" >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT
docker network create --internal "$name-back" >/dev/null
docker network create --internal "$name-front" >/dev/null
docker volume create "$name-state" >/dev/null
server(){
  docker run -d --name "$name-api" --network "$name-back" --network-alias api -v "$name-state:/data" -e PUBLIC_URL="$2" "$1" >/dev/null
  for i in $(seq 1 30); do
    if docker exec "$name-api" python -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/health")' 2>/dev/null; then return; fi
    sleep .5
  done
  docker logs "$name-api"
  exit 1
}
server "$1" ""
docker exec "$name-api" python -c 'import json,urllib.request as u
url="http://127.0.0.1:8000"
u.urlopen(u.Request(url+"/api/v1/auth/setup",json.dumps(dict(name="demo",password="synthetic-test-only")).encode(),{"Content-Type":"application/json","Origin":url,"X-Requested-With":"web"}))'
docker rm -f "$name-api" >/dev/null
server "$1" "https://games.test"
printf 'games.test {\n tls internal\n reverse_proxy api:8000\n}\n' > "$tmp/Caddyfile"
docker run -d --name "$name-edge" --network "$name-back" -v "$tmp/Caddyfile:/etc/caddy/Caddyfile:ro" caddy:2-alpine >/dev/null
docker network connect --alias games.test "$name-front" "$name-edge"
for i in $(seq 1 30); do
  if docker cp "$name-edge:/data/caddy/pki/authorities/local/root.crt" "$tmp/root.crt" 2>/dev/null; then break; fi
  sleep .5
done
chmod 644 "$tmp/root.crt"
docker run --rm -i --network "$name-front" -v "$tmp/root.crt:/root.crt:ro" "$1" python - <<'PY'
import json,ssl,urllib.request as u,urllib.error as err,http.cookiejar
url="https://games.test/api/v1/"
jar=http.cookiejar.CookieJar()
client=u.build_opener(u.HTTPSHandler(context=ssl.create_default_context(cafile="/root.crt")),u.HTTPCookieProcessor(jar))
headers={"Origin":"https://games.test","X-Requested-With":"web","Content-Type":"application/json"}
body=json.dumps(dict(name="demo",password="synthetic-test-only")).encode()
client.open(u.Request(url+"auth/login",body,headers),timeout=8)
assert any(c.secure for c in jar)
assert json.load(client.open(url+"library?page=0"))["endpoint"]=="https://games.test"
try: client.open(u.Request(url+"scan",b"{}",dict(headers,Origin="https://other.test")))
except err.HTTPError as e: assert e.code==403
else: raise AssertionError("unexpected foreign origin")
print("TLS proxy login, Secure cookie and origin enforcement passed")
PY
