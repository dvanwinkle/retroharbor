# RetroHarbor

A self-hosted game library for collectors and families. **Early developer preview.** Browse local games and build collections from a phone-sized or desktop browser. Handheld sync, saves and family controls are on the [roadmap](https://github.com/dvanwinkle/retroharbor/milestones).

![Library with synthetic games and locally generated fallback covers](docs/library.png)

## Try the preview

Install Docker with Compose. From a fresh checkout, make a sample library and start the server.

```sh
python3 scripts/demo.py library
docker compose -f deploy/compose.yaml up --build -d
```

Open [localhost on port 8000](http://localhost:8000) on the same machine. Create an administrator with a password of at least 12 characters. Choose **Scan library**, select game cards, name the collection and choose **Create collection**. Use the collection filter to return to it. Filter by file status to find missing games and duplicates. The browser shows 40 games per page. The sample files are plain text and cannot be played.

To start with your own files instead, skip the sample command and set **LIBRARY_PATH** to an existing absolute directory before starting Compose. Grant read and directory traversal access to UID 10001. The mount is read-only. Use only content you have permission to manage. The top folder names identify platforms. To customize names, set **PLATFORMS** to a JSON object such as `{"gb":"Game Boy","sfc":"Super Nintendo"}` before the first scan. Files directly under the root use Other.

Stop with `docker compose -f deploy/compose.yaml down`. Keep the state volume. Back it up while stopped before upgrades. It holds the database, password hash, sessions, collections and audit history. Keep this volume on local storage. The game directory can be a mounted share.

## Scope and safety

Scans recurse, skip links and hash supported files with SHA-256. Unchanged files reuse a stat-based cache. Identical bytes on the same platform share a card. Changed content or a changed platform name creates a new identity. Missing games retain memberships. An empty scan after a populated import fails closed. Archives are opaque. See [formats](server/library.py). UTF-8 M3U playlists and CUE sheets can group discs and tracks. Use relative paths without parent segments, at most 128 entries and 128 KiB per descriptor. Missing tracks or invalid descriptors abort the scan and preserve the prior snapshot. Standalone BIN, IMG, WAV and FLAC files are indexed as potential tracks only. Canonical metadata, server-side pagination and editing existing collections are pending. The current grid uses generated art.

Use a single process. No telemetry, external database or metadata account is required. Keep setup on a trusted loopback host. Any local user with access before setup could claim the administrator account. No password reset is available yet.

### Reverse proxy preview

After local setup, set **PUBLIC_URL** to a single HTTPS origin such as `https://games.example.org` and recreate the container. Terminate TLS with a valid certificate on a trusted same-host proxy. Preserve the original Host header including any nonstandard port, forward all paths to the loopback listener, enforce HTTPS and limit request sizes. Block direct external access to port 8000. The configured origin replaces local browser origins and enables Secure cookies. Sign in again over HTTPS. Browser calls use same-origin cookies and an X-Requested-With header. External TLS and tunnel behavior still need end-to-end validation. Keep this preview private.

## Development

See [contributing](CONTRIBUTING.md), [decisions](docs/DECISIONS.md), [security](SECURITY.md) and the [original brief](docs/PRODUCT_BRIEF.md). The original working title was RetroNest. Verified version tags beginning with v trigger GHCR builds for AMD64 and ARM64 and a GitHub prerelease. No stable release yet. Licensed under [AGPL-3.0-only](LICENSE).
