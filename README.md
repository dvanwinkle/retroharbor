# RetroHarbor

A self-hosted game library for collectors and families. **Early developer preview.** Browse local games and build collections from a phone-sized or desktop browser. Experimental [device sync](agent/README.md) is available. Versioned backups and recovery copies are available for the simulator. Physical verification and offline policy enforcement are on the [roadmap](https://github.com/dvanwinkle/retroharbor/milestones).

![Library with synthetic games and locally generated fallback covers](docs/library.png)

## Try the preview

Install Docker with Compose. From a fresh checkout, make a sample library and start the server.

```sh
python3 scripts/demo.py library
docker compose -f deploy/compose.yaml up --build -d
```

Open [localhost on port 8000](http://localhost:8000) on the same machine. Create an administrator with a password of at least 12 characters. Choose **Scan library**, tick game cards, choose **Add to collection**, name the collection and choose **Create collection**. Open a card for its details. Use the collection filter to return to a collection, rename it or remove selected games from it. Add selected games to an existing collection from the same dialog. Use the status chips to find missing games and duplicates. The sidebar, or the tab bar on a phone, switches between Library, Find games, Want list, Collections, Inbox, Requests, Family, Devices, Backups and Settings. A phone keeps the last six under **More**. The browser shows 40 games per page. The sample files are plain text and cannot be played.

To start with your own files instead, skip the sample command and set **LIBRARY_PATH** to an existing absolute directory before starting Compose. Grant read and directory traversal access to UID 10001. The mount is read-only unless you turn on the inbox. Use only content you have permission to manage. The top folder names identify platforms. To customize names, set **PLATFORMS** to a JSON object such as `{"gb":"Game Boy","sfc":"Super Nintendo"}` before the first scan. Files directly under the root use Other.

Stop with `docker compose -f deploy/compose.yaml down`. Keep the state volume. Back it up while stopped before upgrades. It holds the database, password hash, sessions, collections and audit history. Keep this volume on local storage. The game directory can be a mounted share.

## Scope and safety

Scans recurse, skip links and hash supported files with SHA-256. Unchanged files reuse a stat-based cache. Identical bytes on the same platform share a card. Changed content or a changed platform name creates a new identity. Missing games retain memberships until you remove them: choose the **Missing** filter, then **Remove all missing**, or open one and choose **Remove from library**. This never touches files and keeps games with save backups ([decision 034](docs/DECISIONS.md)). An empty scan after a populated import fails closed. Archives are opaque. See [formats](server/library.py). UTF-8 M3U playlists and CUE sheets can group discs and tracks. Use relative paths without parent segments, at most 128 entries and 128 KiB per descriptor. Missing tracks or invalid descriptors abort the scan and preserve the prior snapshot. Standalone BIN, IMG, WAV and FLAC files are indexed as potential tracks only. Canonical metadata and collection ordering are pending. Adding or removing games queues a sync for every handheld that gets games from that collection. The current grid uses generated art.

Use a single process. No telemetry, external database or metadata account is required; IGDB lookups happen only after you add credentials. Keep setup on a trusted loopback host. Any local user with access before setup could claim the administrator account. No password reset is available yet.

### Reverse proxy preview

After local setup, set **PUBLIC_URL** to a single HTTPS origin such as `https://games.example.org` and recreate the container. Terminate TLS with a valid certificate on a trusted same-host proxy. Preserve the original Host header including any nonstandard port, forward all paths to the loopback listener, enforce HTTPS and limit request sizes. Block direct external access to port 8000. The configured origin replaces local browser origins and enables Secure cookies. Sign in again over HTTPS. Browser calls use same-origin cookies and an X-Requested-With header. An isolated Caddy TLS proxy test covers sign-in and origin checks. Public DNS and tunnels still require site-specific validation. Keep this preview private.

### Handheld listener preview

Set **DEVICE_PORT** to serve handhelds directly on the LAN over the server's own TLS identity ([decision 028](docs/DECISIONS.md)). The container sets 8443 and Compose publishes it. On first start the server creates a private key and long-lived certificate under `identity/` in the state volume. Devices pin that key, so back up the state volume and never replace the key: a new key disconnects every paired handheld. The listener serves only device routes and refuses requests carrying browser origins or cookies. Pairing codes work through it without **PUBLIC_URL**. Administrators can read the fingerprint from `/api/v1/identity`.

To set up a KNULLI handheld, turn on SSH in its menu, open **Devices → Add a handheld**, enter its address and a name, and press **Set up**. A checklist shows each step. The same flow is available as `POST /api/v1/devices/provision` with `GET /api/v1/devices/provision/<id>` for progress. The server logs in as root with KNULLI's published default password, or asks for the real one with state `needs-password`. Passwords are used for that session only and never stored. Over one SSH session it uploads the agent and installer from **DEVICE_FILES** (/app/device in the container), checks the upload hashes, probes the handheld, and runs the installer with a fresh pairing code on standard input. It then records the SSH host key, removes the installer and disconnects. A running game, or a handheld that cannot reach the device port, stops setup before anything is installed. If the handheld sleeps or leaves the network, setup stops within about a minute and says the connection was lost. Running setup again is safe: it updates the agent and keeps the pairing. A handheld whose access was revoked, or that was paired with another server, pairs again and waits for approval as a new device. The new device appears under Devices for approval. The handheld reaches the server at the address the server used for SSH. Set **DEVICE_URL**, such as `https://192.0.2.10:8443`, when port mapping makes that address wrong.

## Development

See [contributing](CONTRIBUTING.md), [decisions](docs/DECISIONS.md), [security](SECURITY.md) and the [original brief](docs/PRODUCT_BRIEF.md). The original working title was RetroNest. Verified version tags beginning with v trigger GHCR builds for AMD64 and ARM64 and a GitHub prerelease. No stable release yet. Licensed under [AGPL-3.0-only](LICENSE).

### Library and remote setup

Under **Settings**, choose the household look: Harbor or Cartridge. It applies to every account and the sign-in page. Open **Settings** after scanning to map platform labels. This changes grouping in filters without changing game identities. Collection membership survives edits. Scan failures name the offending descriptor and missing reference where available. The web UI requests 40 games per page. Install from a compatible browser on localhost or HTTPS. Only the reconnect page is stored offline. Account responses and library data stay out of the service worker cache.

For a same-host Caddy proxy, point a domain you control at the proxy, arrange HTTPS reachability, and use a site block like this with your own domain.

```caddyfile
games.example.org {
    request_body {
        max_size 17MB
    }
    reverse_proxy 127.0.0.1:8000
}
```

Finish initial setup locally, then run `PUBLIC_URL=https://games.example.org docker compose -f deploy/compose.yaml up -d` using the same domain and library settings. Visit that origin, verify the certificate and sign in again. Check the endpoint under Settings. A 403 usually indicates a Host or Origin mismatch. If behind CGNAT, use a trusted HTTPS tunnel or reachable reverse proxy. Respect provider transfer limits. Keep the backend loopback-only.

To reproduce verification, build with `docker build -t retroharbor:test .` and run `sh scripts/proxy.sh retroharbor:test`. The test requires Go and OpenSSL and uses temporary internal Docker networks, a private Caddy CA and disposable state. It never modifies system trust or exposes a public listener.

### Optional local metadata and firmware

Beside a game such as Moon.gb, place Moon.gb.json with a title and optional description, year, developer, publisher, genre and player count (players). A neighboring Moon.gb.png supplies a cover. Use UTF-8 JSON up to 64 KiB and PNG up to 2 MiB with dimensions at most 2048 on each axis. Rescan to import. The latest imported metadata stays available if the sidecar disappears. Keep a backup of edited sidecars. Handhelds that have the game sync the change by themselves after the scan.

Optionally, Settings can fill in details, covers and screenshots from IGDB for games without sidecars. It uses your own free Twitch developer app (create one at dev.twitch.tv/console and enter its Client ID and secret), and IGDB is free for non-commercial use. The server stores the secret in its database and never shows it again. To keep it out of the database, set **IGDB_CLIENT_ID** and **IGDB_CLIENT_SECRET** instead; they win over saved ones. **Look up games** matches each title, without region tags, on its platform. It also fetches up to 10 screenshots for each matched game, including games matched before this was added; they show on the game's page, stay in the server's database and are not sent to handhelds. A single exact name match is applied; anything else waits for you to pick a game or choose none of these. A game IGDB has no usable answer for is named in Settings and tried again at the next lookup, without holding up the others. Sidecars always win, including ones added later. After each sync, a KNULLI handheld copies the title (replacing only its file-name default), description, developer, publisher, genre and player count into fields its own game list leaves empty and adds the cover to games without one. It never changes a value or image already there. A game whose exact file is already in the handheld's own system folder isn't copied twice.

**Find games** browses and searches IGDB for the systems your library has folders for, including empty ones, and marks games already in your library. It needs the same IGDB credentials. A game counts as yours when its IGDB match is that game, or when an unmatched game has the same title on the same system; other regional titles can be missed. **Original releases only** leaves out mods and games first released after a system was discontinued, which is most homebrew. IGDB does not record which games came on a cartridge, so this goes by date: real games without a release date are hidden too, and unlicensed games from the time still show. It does not apply to home computers, arcades and systems that also sold downloads, such as the Switch ([decision 039](docs/DECISIONS.md)). Covers load through the server, so browsers never contact IGDB. It lists games only and offers no files.

Choose **Want** on a game to put it on the **Want list**. When a file that matches it joins the library, through the inbox or a scan, the game is ticked off. You can also choose a collection for it to join on arrival; handhelds using that collection then sync it. A game filed by the inbox waits up to 10 minutes for its IGDB details first, so they reach the handheld with it. A game is added once, so removing it from the collection later sticks. 

To have wants fill themselves, put your own zipped games in .retroharbor/archive inside the library, one folder per system and one game per zip. Set **ARCHIVE_DIR** to use another mounted folder; read access is enough. Folder names can be the library's own (snes), No-Intro names or common ones such as Super Nintendo; the Inbox screen lists what it recognized. When someone wants a game that is there, RetroHarbor unzips a copy, files it and scans it, and it is in the library for everyone. The archive itself is never changed. This needs the writable library described below. Games made of several files, `.7z` files and names that don't match exactly stay on the list with a reason ([decision 037](docs/DECISIONS.md)).

To add games from the web app, set **LIBRARY_MODE** to `rw` and grant UID 10001 write access to the library. The folders and files RetroHarbor creates get the same access as the folder they're in, so if you can write to the library you can write to the inbox. Then drop files into .retroharbor/inbox inside the library, or use **Inbox → Upload files**. A dropped file is checked once it has been unchanged for 30 seconds, then filed under its system folder, scanned and looked up on IGDB. RetroHarbor only creates new files: it never overwrites, renames or deletes anything already in the library. A game gets its name only once its copy is complete, and a hidden temporary file left by a crash is removed after about an hour or two. This needs storage with hard links or a rename that never replaces a file; on other storage games stay in the inbox with an explanation. Files already in the library, files whose name is taken, games made of several files and extensions that fit several systems wait on the Inbox screen for you. Optionally put No-Intro or Redump DAT files in .retroharbor/dats, named after a system folder (snes.dat) or with their original header, to mark known good dumps and use their names. A file that doesn't match its system's DAT waits until you add it anyway. A file RetroHarbor can't read, or can't file because a folder is closed to it or the storage is full, is listed with the reason and tried again every ten minutes or when you choose **Check now**. Use only files you are entitled to, such as your own cartridge dumps. RetroHarbor does not search for or download games.

Firmware is opt-in. Put your authorized BIOS files under .retroharbor/bios inside the library, laid out like the handheld's BIOS folder, such as scph5501.bin or dc/dc_boot.bin (up to three levels, 32 MiB per file), and rescan. Every assigned handheld is offered them, and each one decides: a KNULLI handheld installs a file only when its own BIOS list (knulli-systems) names that path with a matching MD5, and never replaces a file already there. Optionally add SHA-256 values in a JSON object at .retroharbor/checksums.json, keyed by the same paths. A listed file whose checksum differs is not offered. Settings shows each file as offered, verified, conflicting, missing or unreadable.

### Optional household

Under Family, add an account for each person, as a standard user or a child. Everyone can change their own password at the top of the page, and you can reset one under Family. Everyone sees the library and the administrator's global collections, within their play rules, and makes private collections of their own. A personal collection can follow global ones, so it changes as they do. Standard users can also find and want games. A child asks for games: share a collection or enter a catalog title for them under Family, or let them add one to their handheld. No infrastructure, device credentials or save history is exposed to either.

Every handheld has its own collection, which decides what is installed on it. Open it under **Collections** to follow other collections and add single games. Under **Devices**, choose who each handheld belongs to; one person can have several. A game that cannot be sent is marked with the reason and never holds up the rest ([decision 036](docs/DECISIONS.md)).

Players sign in with their own usernames and passwords. A pending request can be cancelled. The administrator may approve or decline each request, and can change the decision later under **Requests**. After a no, the player can choose **Ask again**, which puts the request back in front of the administrator. Asking while a request is open adds nothing. Taking back an approval stops the game from being sent to that child's handhelds. A copy already installed can be played until the handheld next syncs, which then removes it as if it had left the collection; saves stay ([decision 042](docs/DECISIONS.md)). A shared catalog entry has one fulfillment record. If a game is missing, import authorized content, select the matching game and explicitly link it to that entry. Approval never starts an external download.

A child's handheld receives only games approved for them. Ready requires the device to acknowledge the revision. Disabling a player invalidates sessions and revokes assigned devices without deleting installed content. The current server has a single optional family group and one administrator. Recovery copies are managed centrally by this administrator and restricted to devices assigned to the same player. Devices without an owner share the administrator’s save scope.

### Play rules and experimental session measurement

A new player can see every game, unless you choose a preset by age when you create the account: Young kids (E or PEGI 3), Older kids (E10+ or PEGI 7) or Teens (T or PEGI 12). Presets hide unrated games unless you include them, and set no time limits. Ratings come from IGDB, ESRB first and PEGI when there is none, or from your own files, which win. After an update, choose **Look up games** in Settings once to fill in ratings for games matched earlier.

Open Play rules for a player under Family to change the preset or to set school-night and weekend end hours, daily and weekly minutes and rating limits. Hours are local to the time zone named in the form, which is your browser's for new rules. Rules saved before time zones existed stay in UTC until you choose **Use my time zone**, check the hours and save. Update the agent on the player's handhelds first: an older agent keeps its last rules until they expire, and Family shows Waiting for device. Daily and weekly minutes still count UTC days, and the week starts Monday. Before going back to a server version without time zones, set the rules to UTC hours, because it would read local hours as UTC. To set a rating yourself, add `rating` to the game's own JSON file as a string such as E, E10+, T, M, AO or a PEGI value of 3, 7, 12, 16 or 18. Content without a recognized rating follows the unrated switch. An explicit denial wins over an allow exception. To add exceptions, tick games in the library and choose Player rules. Remove them from the player's Play rules. Requests and titles waiting for a game file are under Requests. These choices further restrict the catalog already shared with that player. The server checks new requests, approvals, deployments and download access.

The simulator stores the received policy, including its allowed game IDs, for seven days. It rejects new simulated sessions after expiry or backward clock movement and reserves up to five seconds before each interval. A restart can therefore count a few extra seconds. A temporary extension overrides time limits until 15 minutes after the server action and does not override game eligibility. The player total combines reported time today. Limits are enforced separately per device and cannot prevent playing on two offline devices. Clock jumps, lost state, unrestricted launchers and removable storage can bypass controls.

The [KNULLI agent](agent/README.md#measure-one-knulli-session-offline) includes an opt-in foreground session observer. It stores estimated running time locally and reports daily totals on the next normal policy sync. Hardware verification remains pending.

**No real emulator enforcement is claimed.** Policy received means stored, not enforced by KNULLI. A simulated session warns before expiry and exits cooperatively. No emulator is terminated and no frontend is locked down. Real hardware tests remain required.

Use your own apps and scripts with the [API](docs/API.md). An app signs people in with their username and password; a script uses a token from **Settings → API tokens**.

See [optional integrations](docs/INTEGRATIONS.md) for approved fulfillment, external library imports and notification delivery.

An [optional self-hosted relay](deploy/relay/README.md) is available for isolated testing. No managed relay or cloud account is required.
