#!/bin/sh
# Source only from proxy.sh. Use a dedicated test CA and a private key per peer.
mkdir "$tmp/client" "$tmp/relay"
openssl rand -hex 32 > "$tmp/relay/token"
cp "$tmp/relay/token" "$tmp/client/token"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=TestAuthority -keyout "$tmp/key" -out "$tmp/ca.pem" 2>/dev/null
for peer in relay client; do
  cp "$tmp/ca.pem" "$tmp/$peer/ca.pem"
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$peer.test" -keyout "$tmp/$peer/key.pem" -out "$tmp/request" 2>/dev/null
  printf 'subjectAltName=DNS:%s.test\n' "$peer" > "$tmp/ext"
  openssl x509 -req -in "$tmp/request" -days 1 -CA "$tmp/ca.pem" -CAkey "$tmp/key" -CAcreateserial -out "$tmp/$peer/cert.pem" -extfile "$tmp/ext" 2>/dev/null
done
docker network create --internal "$name-middle" >/dev/null
docker run -d --name "$name-relay" --network "$name-middle" --network-alias relay.test \
  -v "$tmp/relay:/run/relay:ro" -v "$PWD/deploy/relay/frps.toml:/frps.toml:ro" \
  ghcr.io/fatedier/frps:v0.72.1 -c /frps.toml >/dev/null
docker network connect --alias games.test "$name-front" "$name-relay"
docker run -d --name "$name-client" --network "$name-middle" \
  -e RELAY_HOST=relay.test -e EDGE_HOST="$name-edge" \
  -v "$tmp/client:/run/relay:ro" -v "$PWD/deploy/relay/frpc.toml:/frpc.toml:ro" \
  ghcr.io/fatedier/frpc:v0.72.1 -c /frpc.toml >/dev/null
docker network connect "$name-back" "$name-client"
for i in $(seq 1 40); do
  if docker logs "$name-client" 2>&1 | grep -q 'start proxy success'; then
    echo 'Mutually authenticated relay connected'
    break
  fi
  if [ "$i" = 40 ]; then
    docker logs "$name-relay"
    docker logs "$name-client"
    exit 1
  fi
  sleep .5
done
# Verify one authenticated connector cannot request a port outside the allowlist.
sed 's/remotePort = 443/remotePort = 9443/; s/name = "retroharbor"/name = "rejected"/' deploy/relay/frpc.toml > "$tmp/blocked.toml"
docker run -d --name "$name-blocked" --network "$name-middle" \
  -e RELAY_HOST=relay.test -e EDGE_HOST="$name-edge" \
  -v "$tmp/client:/run/relay:ro" -v "$tmp/blocked.toml:/frpc.toml:ro" \
  ghcr.io/fatedier/frpc:v0.72.1 -c /frpc.toml >/dev/null
for i in $(seq 1 20); do
  if docker logs "$name-blocked" 2>&1 | grep -qi 'port.*not allowed'; then
    echo 'Out-of-scope port rejected'
    break
  fi
  if [ "$i" = 20 ]; then
    docker logs "$name-blocked"
    docker logs "$name-relay"
    exit 1
  fi
  sleep .5
done
