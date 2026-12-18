#!/bin/sh
# Temporary TLS endpoint with isolated backend and client networks.
set -eu
tmp=$(mktemp -d)
name="harbor-$(basename "$tmp" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9')"
cleanup(){
  for unit in blocked client relay edge api; do docker rm -fv "$name-$unit" >/dev/null 2>&1 || true; done
  docker network rm "$name-middle" >/dev/null 2>&1 || true
  docker network rm "$name-back" "$name-front" >/dev/null 2>&1 || true
  docker volume rm "$name-state" >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT
docker network create --internal "$name-back" >/dev/null
docker network create --internal "$name-front" >/dev/null
docker volume create "$name-state" >/dev/null
python3 scripts/demo.py "$tmp/library"
mkdir -p "$tmp/library/.retroharbor/bios/gba"
printf 'synthetic-firmware' > "$tmp/library/.retroharbor/bios/gba/demo.bin"
printf 'synthetic-owned-firmware' > "$tmp/library/.retroharbor/bios/gba/owned.bin"
sha=$(openssl dgst -sha256 "$tmp/library/.retroharbor/bios/gba/demo.bin" | awk '{print $NF}')
printf '{"gba/demo.bin":"%s"}' "$sha" > "$tmp/library/.retroharbor/checksums.json"
printf '{"title":"A Coral Run","genre":"Simulation"}' > "$tmp/library/gba/Coral Run.gba.json"
cp web/public/icon192.png "$tmp/library/gba/Coral Run.gba.png"
server(){
  docker run -d --name "$name-api" --network "$name-back" --network-alias api -v "$name-state:/data" -v "$tmp/library:/library:ro" -e PUBLIC_URL="$2" "$1" >/dev/null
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
if [ "${WITH_RELAY:-0}" = 1 ]; then
  . ./scripts/relay-test.sh
else
  docker network connect --alias games.test "$name-front" "$name-edge"
fi
for i in $(seq 1 30); do
  if docker cp "$name-edge:/data/caddy/pki/authorities/local/root.crt" "$tmp/root.crt" 2>/dev/null &&
     docker cp "$name-edge:/data/caddy/certificates/local/games.test/games.test.crt" "$tmp/edge.crt" 2>/dev/null &&
     openssl x509 -in "$tmp/edge.crt" -noout 2>/dev/null; then break; fi
  sleep .5
done
chmod 644 "$tmp/root.crt"
test -s "$tmp/edge.crt"
pin=$(openssl x509 -in "$tmp/edge.crt" -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 | awk '{print $NF}')
arch=$(docker info --format '{{.Architecture}}')
case "$arch" in x86_64) arch=amd64;; aarch64) arch=arm64;; esac
(cd agent && CGO_ENABLED=0 GOOS=linux GOARCH="$arch" go build -o "$tmp/agent" .)
chmod 755 "$tmp/agent"
docker run --rm -i -e PIN="$pin" -e SSL_CERT_FILE=/root.crt -v "$tmp/agent:/agent:ro" --network "$name-front" -v "$tmp/root.crt:/root.crt:ro" "$1" python - <<'PY'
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
import os,subprocess,pathlib,time
def call(route, body=None):
 return json.load(client.open(u.Request(url+route,None if body is None else json.dumps(body).encode(),headers),timeout=10))
call("scan",{})
for _ in range(50):
 library=call("library?page=0")
 if library["games"]:break
 time.sleep(.2)
collection=call("collections",dict(name="Travel",games=[library["games"][0]["id"]]))
roms=pathlib.Path("/tmp/roms")
roms.mkdir()
import hashlib
assert library["firmware"][0]["state"]=="verified"
assert library["games"][0]["title"]=="A Coral Run"
media=pathlib.Path("/tmp/media")
bios=pathlib.Path("/tmp/bios")
media.mkdir()
bios.mkdir()
allow=pathlib.Path("/tmp/trust.json")
allow.write_text(json.dumps({n:hashlib.sha256(b).hexdigest() for n,b in [("gba/demo.bin",b"synthetic-firmware"),("gba/owned.bin",b"synthetic-owned-firmware")]}))
saves=pathlib.Path("/tmp/saves")
saves.mkdir()
args=["/agent","-media",str(media),"-bios",str(bios),"-allowlist",str(allow),"-saves",str(saves),"-servers","https://games.test:1,https://games.test","-state","/tmp/state","-roms",str(roms),"-once"]
def run(*flags,code="",success=True):
 result=subprocess.run([*args,*flags],input=code,text=True,timeout=20)
 assert (result.returncode==0)==success
run("-pin",os.environ["PIN"],"-pair","Pocket",code=call("pairing",{})["code"])
device=call("devices")[0]
assert device["state"]=="pending"
path="devices/"+device["id"]+"/"
call(path+"access/approve",{})
account={"name":"junior","password":"synthetic-player-pass"}
player=call("people",dict(account,role="child"))["id"]
offer=call("share",{"people":[player],"collection":collection["id"]})["offers"][0]
call("auth/login",account)
call(f"player/{offer}/request",{})
call("auth/login",json.loads(body))
call(f"requests/{player}/{offer}/approved",{})
call(f"people/{player}/device/"+device["id"],{})
run("-rotate")
call(path+"assign",{"collection":collection["id"]})
busy=pathlib.Path("/tmp/state/running")
busy.touch()
run()
assert call("devices")[0]["report"]=="deferred"
busy.unlink()
run("-pause-games")
assert not list(roms.glob("*/RetroHarbor-*"))
(bios/"gba").mkdir()
(bios/"gba"/"owned.bin").write_bytes(b"existing")
run("-game-rate","65536")
assert (bios/"gba"/"owned.bin").read_bytes()==b"existing", "firmware on the device is kept"
assert (bios/"gba"/"demo.bin").read_bytes()==b"synthetic-firmware"
assert next(media.rglob("game.png")).read_bytes().startswith(b"\x89PNG")
assert json.loads(next(media.rglob("game.json")).read_bytes())["title"]=="A Coral Run"
print("Metadata, artwork, pause and verified firmware preservation passed")
assert call("devices")[0]["applied"]==1
installed=next(roms.glob("*/RetroHarbor-*/*"))
assert installed.read_text().startswith("Synthetic test data")
active=saves/installed.parent.relative_to(roms)/"Moon.sav"
active.parent.mkdir(parents=True)
for value in [b"first",b"second"]:
 active.write_bytes(value)
 os.utime(active,(time.time()-10,time.time()-10))
 if value==b"first":
  run("-servers","https://games.test:1",success=False)
  assert list(pathlib.Path("/tmp/state").glob("*.pending"))
  assert not call("saves")["versions"]
 else:
  run()
run()
versions=call("saves")["versions"]
assert len(versions)==2
call("saves/"+versions[-1]["id"]+"/restore/"+device["id"],{})
run()
assert active.read_bytes()==b"second"
assert next((saves/"RetroHarbor-Restores").rglob("Moon.sav")).read_bytes()==b"first"
assert call("saves")["restores"][0]["state"]=="copied"
print("Immutable save versions and verified non-overwriting restore passed")
original=args
for directory in ["/tmp/newroms","/tmp/newsaves"]:os.mkdir(directory)
args=["/agent","-saves","/tmp/newsaves","-servers","https://games.test:1,https://games.test","-state","/tmp/replacement","-roms","/tmp/newroms","-once"]
run("-pin",os.environ["PIN"],"-pair","Replacement",code=call("pairing",{})["code"])
replacement=next(d for d in call("devices") if d["name"]=="Replacement")
newpath="devices/"+replacement["id"]+"/"
call(newpath+"access/approve",{})
call(f"people/{player}/device/"+replacement["id"],{})
call(f"policies/{player}",{"unknown":True,"daily":0})
call(newpath+"assign",{"collection":collection["id"]})
call("saves/"+versions[0]["id"]+"/restore/"+replacement["id"],{})
run()
assert next(pathlib.Path("/tmp/newsaves/RetroHarbor-Restores").rglob("Moon.sav")).read_bytes()==b"second"
print("Offline recovery and replacement device restore passed")
game=library["games"][0]["id"]
run("-simulate-play",game,success=False)
call(f"policies/{player}/extend",{})
run()
run("-simulate-play",game)
run()
policy=call("policies")[0]
reported=next(d for d in policy["devices"] if d["name"]=="Replacement")
assert reported["policy_received"]==2
assert reported["today"]>=1
print("Offline budget, temporary extension, receipt and accounting passed")
args=original
call(path+"assign",{"collection":None})
run()
assert not installed.exists() and next(d for d in call("devices") if d["id"]==device["id"])["applied"]==2
call(path+"access/revoke",{})
run(success=False)
print("Isolated Go agent, enrollment, rotation, deferred deployment, removal and revocation passed")
PY
