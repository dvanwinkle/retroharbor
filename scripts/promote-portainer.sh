#!/bin/sh
# Render a one-file GitOps branch for Portainer to poll. No forced pushes.
set -eu
repo=${1:?repository}
digest=${2:?image digest}
branch=refs/heads/portainer-preview
printf '%s\n' "$repo" | grep -Eq '^[a-z0-9_.-]+/[a-z0-9_.-]+$'
printf '%s\n' "$digest" | grep -Eq '^sha256:[a-f0-9]{64}$'
image="ghcr.io/$repo@$digest"
blob=$(sed "s|^    image: __IMAGE__$|    image: $image|" deploy/portainer.swarm.yaml | git hash-object -w --stdin)
tree=$(printf '100644 blob %s\tcompose.yaml\n' "$blob" | git mktree)
if remote=$(git ls-remote --exit-code origin "$branch"); then
    git fetch --no-tags origin "$branch"
    parent=$(git rev-parse FETCH_HEAD)
    if [ "$(git rev-parse "$parent^{tree}")" = "$tree" ]; then
        exit 0
    fi
    commit=$(printf 'Deploy RetroHarbor %s\n' "$digest" | git commit-tree "$tree" -p "$parent")
else
    rc=$?
    [ "$rc" -eq 2 ] || exit "$rc"
    commit=$(printf 'Deploy RetroHarbor %s\n' "$digest" | git commit-tree "$tree")
fi
git push origin "$commit:$branch"
