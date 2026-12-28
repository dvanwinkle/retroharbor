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

Stop with `docker compose -f deploy/compose.yaml down`. Keep the state volume. It holds the database, password hashes, sessions, save backups, collections, audit history and the server's identity key. The server copies its database before an update changes it, but that copy is on the same disk, so also back up the volume elsewhere while the server is stopped. Keep this volume on local storage. The game directory can be a mounted share.

### Go back after an update

Some updates change the database, and older versions cannot use it afterwards. Before such a change, the server puts a verified copy in `upgrade-backups` in the state volume, named after the database version it came from and the time in UTC, such as `app-022-20260301T183000Z.db`. It keeps one copy for each of the last three versions it updated from and removes its own older ones. To keep a copy for good, move it elsewhere. A copy holds everything the database does, including password hashes, sessions and saves, so keep it private. If there is not enough space, or the copy fails, the server stops without changing anything and `docker compose -f deploy/compose.yaml logs` says why ([decision 051](docs/DECISIONS.md)).

Going back returns the database to that copy. Anything added since is not in it: collections, accounts, requests, handhelds and save backups. These steps set the newer database aside, so nothing is lost for good. They need free space for one more copy of the database.

1. Stop the server. Never add `-v`, which deletes the state volume.

   ```sh
   docker compose -f deploy/compose.yaml down
   ```

2. List the copies and choose the one made when you updated.

   ```sh
   docker compose -f deploy/compose.yaml run --rm retroharbor ls -l /data/upgrade-backups
   ```

3. Put your copy's name in the first line and run both. All files starting with `app.db` move together, because a leftover one would damage the copy. The backup itself stays where it is.

   ```sh
   copy=app-022-20260301T183000Z.db
   docker compose -f deploy/compose.yaml run --rm retroharbor sh -c 'cd /data && cp "upgrade-backups/$1" restored.db && mkdir -m 700 newer-database && mv app.db* newer-database/ && mv restored.db app.db && echo Done' sh "$copy"
   ```

   If it does not print Done, stop and read the message. If `newer-database` is still there from an earlier time, move or rename it first.

4. Start the version you had before, with the same settings as always. From a checkout, use its tag or commit. If you run a published image, set its older tag instead.

   ```sh
   git checkout v0.1.0-alpha.19
   docker compose -f deploy/compose.yaml up --build -d
   ```

5. Sign in and check your library. Then choose **Sync now** for each handheld under **Devices**. Pair handhelds again that you added after the update. A child's handheld refuses play rules older than the last it received and stops syncing with "stale policy". If that happens, save that player's play rules again until it syncs. Remove `newer-database` when you are sure you don't need it.

If you start an older version without these steps, it stops and changes nothing. Versions with this feature say which copy to use. Earlier ones only say `Can't locate revision`.

Copying a large database takes a while, and the server answers only once the update is done. The image allows 10 minutes before failed health checks count. Docker Compose never restarts a container for being unhealthy, but Docker Swarm replaces it, which would start the copy again. If yours needs longer, raise `start_period` under `healthcheck` in your stack. Kubernetes ignores the image's health check, so give the pod a startup probe that allows enough time.

## Scope and safety

Scans recurse, skip links and hash supported files with SHA-256. Unchanged files reuse a stat-based cache. Identical bytes on the same platform share a card. Changed content or a changed platform name creates a new identity. Missing games retain memberships until you remove them: choose the **Missing** filter, then **Remove all missing**, or open one and choose **Remove from library**. This never touches files and keeps games with save backups ([decision 034](docs/DECISIONS.md)). An empty scan after a populated import fails closed. Archives are opaque. The single-file formats of the systems KNULLI runs on handhelds are recognized; see [formats](server/library.py) and [decision 047](docs/DECISIONS.md). After an update that adds formats, the next scan can add many games. The scan result counts files that did not become games, and lists their extensions, most common first. Details, covers, saves, text, pictures and hidden files are not counted. UTF-8 M3U playlists, CUE sheets and GDI files can group discs and tracks. Use relative paths without parent segments, at most 128 entries and 128 KiB per descriptor. A file that can't be used doesn't stop the scan. It is skipped, and the Library screen lists it with the reason: a name that isn't UTF-8 or has a backslash, no read permission, a change during the scan, a playlist, CUE sheet or GDI file that is invalid or names a missing file, or invalid details, covers or firmware checksums. Whatever the library already had for that file stays as it was, so a disc set with a missing track stays listed until you restore the track or remove its playlist or sheet. The discs of a new broken playlist are not added as separate games, unless the playlist itself can't be read. Storage problems, such as a folder or disk that can't be read, still fail the scan and change nothing ([decision 043](docs/DECISIONS.md)). Standalone BIN, RAW, IMG, WAV and FLAC files are indexed as potential tracks only, and counted as skipped. The exception is a BIN in the folder of a cartridge console, such as megadrive or atari2600, which is a game unless a sheet lists it. Canonical metadata and collection ordering are pending. Adding or removing games queues a sync for every handheld that gets games from that collection. Games without a cover show generated art.

Use a single process. No telemetry, external database or metadata account is required; IGDB lookups happen only after you add credentials. Keep setup on a trusted loopback host. Any local user with access before setup could claim the administrator account. The administrator can set a new password for any player under **Family**. The administrator's own password can be changed while signed in, but there is no way to recover it if it is lost, so keep it somewhere safe.

### Reverse proxy preview

After local setup, set **PUBLIC_URL** to a single HTTPS origin such as `https://games.example.org` and recreate the container. Terminate TLS with a valid certificate on a trusted same-host proxy. Preserve the original Host header including any nonstandard port, forward all paths to the loopback listener, enforce HTTPS and limit request sizes. Block direct external access to port 8000. The configured origin replaces local browser origins and enables Secure cookies. Sign in again over HTTPS. Browser calls use same-origin cookies and an X-Requested-With header. An isolated Caddy TLS proxy test covers sign-in and origin checks. Public DNS and tunnels still require site-specific validation. Keep this preview private.

### Handheld listener preview

Set **DEVICE_PORT** to serve handhelds directly on the LAN over the server's own TLS identity ([decision 028](docs/DECISIONS.md)). The container sets 8443 and Compose publishes it. On first start the server creates a private key and long-lived certificate under `identity/` in the state volume. Devices pin that key, so back up the state volume and never replace the key: a new key disconnects every paired handheld. The listener serves only device routes and refuses requests carrying browser origins or cookies. Pairing codes work through it without **PUBLIC_URL**. Administrators can read the fingerprint from `/api/v1/identity`.

To set up a KNULLI handheld, turn on SSH in its menu, open **Devices → Add a handheld**, enter its address and a name, and press **Set up**. A checklist shows each step. The same flow is available as `POST /api/v1/devices/provision` with `GET /api/v1/devices/provision/<id>` for progress. The server logs in as root with KNULLI's published default password, or asks for the real one with state `needs-password`. Passwords are used for that session only and never stored. Over one SSH session it uploads the agent and installer from **DEVICE_FILES** (/app/device in the container), checks the upload hashes, probes the handheld, and runs the installer with a fresh pairing code on standard input. It then records the SSH host key, removes the installer and disconnects. A running game, or a handheld that cannot reach the device port, stops setup before anything is installed. If the handheld sleeps or leaves the network, setup stops within about a minute and says the connection was lost. Running setup again is safe: it updates the agent and keeps the pairing. A handheld whose access was revoked, or that was paired with another server, pairs again and waits for approval as a new device. The new device appears under Devices for approval. The handheld reaches the server at the address the server used for SSH. Set **DEVICE_URL**, such as `https://192.0.2.10:8443`, when port mapping makes that address wrong.

## Development

See [contributing](CONTRIBUTING.md), [decisions](docs/DECISIONS.md), [security](SECURITY.md) and the [original brief](docs/PRODUCT_BRIEF.md). The original working title was RetroNest. Verified version tags beginning with v trigger GHCR builds for AMD64 and ARM64 and a GitHub prerelease. No stable release yet. Licensed under [AGPL-3.0-only](LICENSE).

### Library and remote setup

Under **Settings**, choose the household look: Harbor or Cartridge. It applies to every account and the sign-in page. Open **Settings** after scanning to map platform labels. This changes grouping in filters without changing game identities. Collection membership survives edits. After a scan, **Library** lists the files it skipped and why, up to 100 of them, to the administrator only. The web UI requests 40 games per page. Install from a compatible browser on localhost or HTTPS. Only the reconnect page works offline. Browsers keep the app's own files, and keep covers and screenshots but ask the server before each use ([decision 053](docs/DECISIONS.md)). Account responses and library data stay out of the service worker cache.

For a same-host Caddy proxy, point a domain you control at the proxy, arrange HTTPS reachability, and use a site block like this with your own domain.

```caddyfile
games.example.org {
    request_body {
        max_size 17MB
    }
    reverse_proxy 127.0.0.1:8000
}
```

This limit is enough for everything except uploading larger games on the Inbox page. For those, raise `max_size`; the server itself accepts files up to 4 GB. A tunnel or hosted proxy may have a lower limit that you can't change. You can always copy a file straight into `.retroharbor/inbox` in the library instead, which avoids these limits.

Finish initial setup locally, then run `PUBLIC_URL=https://games.example.org docker compose -f deploy/compose.yaml up -d` using the same domain and library settings. Visit that origin, verify the certificate and sign in again. Check the endpoint under Settings. A 403 usually indicates a Host or Origin mismatch. If behind CGNAT, use a trusted HTTPS tunnel or reachable reverse proxy. Respect provider transfer limits. Keep the backend loopback-only.

To reproduce verification, build with `docker build -t retroharbor:test .` and run `sh scripts/proxy.sh retroharbor:test`. The test requires Go and OpenSSL and uses temporary internal Docker networks, a private Caddy CA and disposable state. It never modifies system trust or exposes a public listener.

### Optional local metadata and firmware

Beside a game such as Moon.gb, place Moon.gb.json with a title and optional description, year, developer, publisher, genre and player count (players). A neighboring Moon.gb.png supplies a cover. Use UTF-8 JSON up to 64 KiB and PNG up to 2 MiB with dimensions at most 2048 on each axis. Rescan to import. The latest imported metadata stays available if the sidecar disappears or can't be used. Keep a backup of edited sidecars. Handhelds that have the game sync the change by themselves after the scan.

Optionally, Settings can fill in details, covers and screenshots from IGDB for games without sidecars. It uses your own free Twitch developer app (create one at dev.twitch.tv/console and enter its Client ID and secret), and IGDB is free for non-commercial use. The server stores the secret in its database and never shows it again. To keep it out of the database, set **IGDB_CLIENT_ID** and **IGDB_CLIENT_SECRET** instead; they win over saved ones. **Look up games** matches each title, without region tags, on its platform. It also fetches up to 10 screenshots for each matched game, including games matched before this was added; they show on the game's page, stay in the server's database and are not sent to handhelds. A single exact name match is applied; anything else waits for you to pick a game or choose none of these. A game IGDB has no usable answer for is named in Settings and tried again at the next lookup, without holding up the others. Sidecars always win, including ones added later.

To correct a match, open the game and choose **Change IGDB match**. Search IGDB on the game's system and pick another game, or **None of these**. This works for any game, matched or not. Title, details, cover, age rating and screenshots change together, and what the new match lacks is cleared. If IGDB fails partway, the old match stays. Later lookups and scans keep your choice. Play rules use the new rating at once, so a player can gain or lose the game.

After each sync, a KNULLI handheld copies the title (replacing only its file-name default), description, developer, publisher, genre and player count into fields its own game list leaves empty and adds the cover to games without one. It never changes a value or image already there, so after a corrected match, a title, detail or cover it filled in earlier stays until you edit it on the handheld. A game whose exact file is already in the handheld's own system folder isn't copied twice.

**Find games** browses and searches IGDB for the systems your library has folders for, including empty ones, and marks games already in your library. It needs the same IGDB credentials. A game counts as yours when its IGDB match is that game, or when an unmatched game has the same title on the same system; other regional titles can be missed. **Original releases only** leaves out mods and games first released after a system was discontinued, which is most homebrew. IGDB does not record which games came on a cartridge, so this goes by date: real games without a release date are hidden too, and unlicensed games from the time still show. It does not apply to home computers, arcades and systems that also sold downloads, such as the Switch ([decision 039](docs/DECISIONS.md)). Covers load through the server, so browsers never contact IGDB. It lists games only and offers no files.

Choose **Want** on a game to put it on the **Want list**. When a file that matches it joins the library, through the inbox or a scan, the game is ticked off. You can also choose a collection for it to join on arrival; handhelds using that collection then sync it. A game filed by the inbox waits up to 10 minutes for its IGDB details first, so they reach the handheld with it. A game is added once, so removing it from the collection later sticks. 

To have wants fill themselves, put your own zipped games in .retroharbor/archive inside the library, one folder per system and one game per zip. Set **ARCHIVE_DIR** to use another mounted folder; read access is enough. Folder names can be the library's own (snes), No-Intro names or common ones such as Super Nintendo; the Inbox screen lists what it recognized. When someone wants a game that is there, RetroHarbor unzips a copy, files it and scans it, and it is in the library for everyone. The archive itself is never changed. This needs the writable library described below. Games made of several files, `.7z` files and names that don't match exactly stay on the list with a reason ([decision 037](docs/DECISIONS.md)).

To add games from the web app, set **LIBRARY_MODE** to `rw` and grant UID 10001 write access to the library. The folders and files RetroHarbor creates get the same access as the folder they're in, so if you can write to the library you can write to the inbox. Then drop files into .retroharbor/inbox inside the library, or use **Inbox → Upload files**. A dropped file is checked once it has been unchanged for 30 seconds, then filed under its system folder, scanned and looked up on IGDB. The lookup runs in the background, so it never holds up other files. RetroHarbor only creates new files: it never overwrites, renames or deletes anything already in the library. A game gets its name only once its copy is complete, and a hidden temporary file left by a crash is removed after about an hour or two. This needs storage with hard links or a rename that never replaces a file; on other storage games stay in the inbox with an explanation. Files already in the library, files whose name is taken, games made of several files and extensions that fit several systems wait on the Inbox screen for you. Optionally put No-Intro or Redump DAT files in .retroharbor/dats, named after a system folder (snes.dat) or with their original header, to mark known good dumps and use their names. A file that doesn't match its system's DAT waits until you add it anyway. A file RetroHarbor can't read, or can't file because a folder is closed to it or the storage is full, is listed with the reason and tried again every ten minutes or when you choose **Check now**. Use only files you are entitled to, such as your own cartridge dumps. RetroHarbor does not search for or download games.

Firmware is opt-in. Put your authorized BIOS files under .retroharbor/bios inside the library, laid out like the handheld's BIOS folder, such as scph5501.bin or dc/dc_boot.bin (up to three levels, 32 MiB per file), and rescan. Every assigned handheld is offered them, and each one decides: a KNULLI handheld installs a file only when its own BIOS list (knulli-systems) names that path with a matching MD5, and never replaces a file already there. Optionally add SHA-256 values in a JSON object at .retroharbor/checksums.json, keyed by the same paths. A listed file whose checksum differs is not offered. If checksums.json itself is invalid, the previous firmware list stays. Settings shows each file as offered, verified, conflicting, missing or unreadable.

### Optional household

Under Family, add an account for each person, as a standard user or a child. Everyone can change their own password at the top of the page, and you can reset one under Family. Everyone sees the library and the administrator's global collections, within their play rules, and makes private collections of their own. A personal collection can follow global ones, so it changes as they do. Standard users start on the Library page, where they can add games to their own collections and handhelds. They can also find and want games. Children start on the page for asking for games. A child asks for games: share a collection or enter a catalog title for them under Family, or let them add one to their handheld. No infrastructure, device credentials or save history is exposed to either.

Every handheld has its own collection, which decides what is installed on it. Open it under **Collections** to follow other collections and add single games. Under **Devices**, choose who each handheld belongs to; one person can have several. A game that cannot be sent is marked with the reason and never holds up the rest ([decision 036](docs/DECISIONS.md)). The same goes for a game the handheld can't take, for example because it has no folder for that system or the card is full. Fix the cause and choose **Sync now** to try again.

Players sign in with their own usernames and passwords. A pending request can be cancelled. The administrator may approve or decline each request, and can change the decision later under **Requests**. After a no, the player can choose **Ask again**, which puts the request back in front of the administrator. Asking while a request is open adds nothing. Taking back an approval stops the game from being sent to that child's handhelds. A copy already installed can be played until the handheld next syncs, which then removes it as if it had left the collection; saves stay ([decision 042](docs/DECISIONS.md)). A shared catalog entry has one fulfillment record. If a game is missing, import authorized content, select the matching game and explicitly link it to that entry. Approval never starts an external download.

When a player has a handheld, the administrator approves a game and adds it to that handheld in one step. With several, choose which one; **Don’t add to a handheld** only approves it. The choice for a title without a file is kept until one is linked, unless the approval is taken back or the handheld is no longer theirs. Requests shows which handhelds each approved game goes to, or why it can't ([decision 046](docs/DECISIONS.md)).

A child's handheld receives only games approved for them. Ready requires the device to acknowledge the revision. Disabling a player invalidates sessions and revokes assigned devices without deleting installed content. Disabled accounts are listed under **Family** and can be enabled again with their password, play rules, collections, requests and history. Old sign-ins stay ended, and handhelds stay revoked until they are paired again ([decision 050](docs/DECISIONS.md)). The current server has a single optional family group and one administrator. Recovery copies are managed centrally by this administrator and restricted to devices assigned to the same player. Devices without an owner share the administrator’s save scope.

### Play rules and experimental session measurement

A new player can see every game, unless you choose a preset by age when you create the account: Young kids (E or PEGI 3), Older kids (E10+ or PEGI 7) or Teens (T or PEGI 12). Presets hide unrated games unless you include them, and set no time limits. Ratings come from IGDB, ESRB first and PEGI when there is none, or from your own files, which win. After an update, choose **Look up games** in Settings once to fill in ratings for games matched earlier.

Open Play rules for a player under Family to change the preset or to set school-night and weekend end hours, daily and weekly minutes and rating limits. Hours are local to the time zone named in the form, which is your browser's for new rules. Rules saved before time zones existed stay in UTC until you choose **Use my time zone**, check the hours and save. Update the agent on the player's handhelds first: an older agent keeps its last rules until they expire, and Family shows Waiting for device. Daily and weekly minutes still count UTC days, and the week starts Monday. Before going back to a server version without time zones, set the rules to UTC hours, because it would read local hours as UTC. To set a rating yourself, add `rating` to the game's own JSON file as a string such as E, E10+, T, M, AO or a PEGI value of 3, 7, 12, 16 or 18. Content without a recognized rating follows the unrated switch. An explicit denial wins over an allow exception. To add exceptions, tick games in the library and choose Player rules. Remove them from the player's Play rules. Requests and titles waiting for a game file are under Requests. These choices further restrict the catalog already shared with that player. The server checks new requests, approvals, deployments and download access.

The simulator stores the received policy, including its allowed game IDs, for seven days. It rejects new simulated sessions after expiry or backward clock movement and reserves up to five seconds before each interval. A restart can therefore count a few extra seconds. A temporary extension overrides time limits until 15 minutes after the server action and does not override game eligibility. The player total combines reported time today. Limits are enforced separately per device and cannot prevent playing on two offline devices. Clock jumps, lost state, unrestricted launchers and removable storage can bypass controls.

The [KNULLI agent](agent/README.md#measure-one-knulli-session-offline) includes an opt-in foreground session observer. It stores estimated running time locally and reports daily totals on the next normal policy sync. Hardware verification remains pending.

**No real emulator enforcement is claimed.** Policy received means stored, not enforced by KNULLI. A simulated session warns before expiry and exits cooperatively. No emulator is terminated and no frontend is locked down. Real hardware tests remain required.

Use your own apps and scripts with the [API](docs/API.md). An app signs people in with their username and password; a script uses a token from **Settings → API tokens**.

See [optional integrations](docs/INTEGRATIONS.md) for approved fulfillment, external library imports and notification delivery.

An [optional self-hosted relay](deploy/relay/README.md) is available for isolated testing. No managed relay or cloud account is required.
