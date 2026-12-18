#!/bin/sh
# Run at repository root with an empty destination.
set -eu
dest=${1:?supply a new destination directory}
mkdir "$dest"
dest=$(cd "$dest" && pwd)
for arch in arm64 amd64; do
  (cd agent && GOOS=linux GOARCH="$arch" CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags "-X main.version=${VERSION:-dev}" -o "$dest/retroharbor-linux-$arch" .)
done
cp LICENSE agent/README.md "$dest"
(cd "$dest" && shasum -a 256 retroharbor-linux-* > SHA256SUMS)
