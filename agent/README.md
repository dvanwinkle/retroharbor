# RetroHarbor device preview

Start on disposable storage. Requires a reachable HTTPS proxy with a dedicated key, trusted CA bundle, working clock, storage with Unix permissions and directory renames. No inbound device ports. Use Go 1.26 or newer.

```sh
go test ./...
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -o /tmp/retroharbor-agent .
```

Build with amd64 for Linux x86-64. For a native simulator use `go build -o /tmp/retroharbor-agent .`. On the trusted proxy machine calculate the leaf certificate public key digest from a trusted local certificate file. Transfer this value out of band.

```sh
openssl x509 -in leaf.pem -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256
```

1. Open Devices on the HTTPS site and generate a code. A new code cancels the prior code and expires after five minutes.
2. Prepare a private state directory (mode 0700) and separate disposable ROM directory. Use the hex digest for PIN. Run the command below and enter the code on standard input.
3. Compare the full identifier printed by the device with the pending device in the browser before approving. Assign a collection. Adding or removing its games syncs automatically; reassign to publish other library changes, such as rescanned files or new metadata.
4. Start subsequent runs without the pair and pin flags. The stored identity survives network changes. Use `-once` for one pass, `-rotate` to replace the device key, or Revoke access to permanently block new requests. If setup was interrupted after entering the code, run the same pair command again. The agent reuses its key and the server returns the pending device.

When pairing with a RetroHarbor server's own LAN listener rather than a proxy, add `-server-identity`. The agent then trusts the pinned key alone, because the server's identity has no certificate authority or hostname. The choice is stored with the identity. Provisioning sets it automatically.

New pairings create an Ed25519 signing key in the private state directory and sign every request with a timestamp and single-use nonce ([decision 029](../docs/DECISIONS.md)). The key never leaves the device and the server stores only its public half. A handheld whose clock is wrong adopts the server's time after one rejected request. Identities paired earlier keep their bearer token until re-paired. Agents from v0.1.0-alpha.3 and earlier cannot pair with this server.

```sh
/tmp/retroharbor-agent -state ./private -roms ./roms -servers https://games.example.org -pin "$PIN" -pair Pocket
```

To simulate a running game, create a file called running in the state directory. Deployment defers until it is absent. Installed sets appear in platform-specific RetroHarbor directories. Removal moves only full verified directories to hidden .removed-* siblings. A game whose directory was changed or has unknown files is skipped and left as it is. Archived directories consume storage until the owner chooses **Free up space** on the device card. The agent then deletes hidden .removed-* directories, and .partial-* ones its inventory does not list, in the platform folders. It only takes names it made itself, with a 64-digit token, waits until no game is running, and leaves a directory that holds links or other special files. The unfinished download of a game that is no longer assigned is deleted by itself, without anything else in its directory ([decision 056](../docs/DECISIONS.md)). Never share a managed directory between agents.

## KNULLI experimental adapter

Copy the ARM64 binary to a private executable location on persistent storage. First validate the OS release, mount options, CA bundle, permission bits, case sensitivity and free space. Use `-adapter knulli` only with a test copy of the ROM tree. It expects local EmulationStation on loopback port 1234, GET /runningGame returning HTTP 201 with msg NO GAME RUNNING when idle, and GET /reloadgames returning 200. Other status responses defer or fail the operation. These assumptions come from [upstream Batocera code](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpServerThread.cpp). Idle and running status were checked on one H700. Reload remains unverified. No startup service is installed. Do not enable unattended installation on a real library yet.

Games install under KNULLI's own system folders. Library folders that use other names, such as RomM's `genesis`, `sms`, `ps`, `tg16` or `dc`, map to `megadrive`, `mastersystem`, `psx`, `pcengine` and `dreamcast`. See `knulliFolders` in sync.go for the full list. The agent never creates a missing system folder, so a game whose folder KNULLI lacks is skipped and the rest are installed.

A single-file game whose exact file (same size and SHA-256) you already keep in that system folder, or up to two subfolders below it, is not copied again. Your copy is used and never moved, renamed or deleted. If an earlier sync already copied it, that managed copy is removed like a game leaving the collection. RetroHarbor's own folders, hidden folders and symlinks don't count. Multi-file games are always copied.

Hardware checklist for #7: verify architecture and persistence across boot, run while playing and confirm no installation, test an idle multi-disc install and frontend reload, verify favorite/history retention, interrupt a transfer, revoke and confirm denial, then archive managed games while checking unrelated checksums. Record the exact firmware build and redacted results. [docs/KNULLI_TEST.md](../docs/KNULLI_TEST.md) orders these steps with stop points.

### Installer

`knulli/install.sh` performs the on-device part of provisioning (decision 028). Run it as root with the server origin, pin and device name as arguments and the pairing code on standard input, after uploading the agent beside it as `.incoming-agent`. It checks for the ROM folder, ext4 tools, `knulli-services` and 128 MiB free. It then installs the agent, creates a 64 MiB ext4 state image on the card if none exists, adds boot services that mount it at /run/retroharbor and run the agent, creating KNULLI's services folder if the card has none, pairs once and starts the agent. Each step prints `STEP <name> ok|fail <reason>` and the script stops at the first failure. Re-running it keeps an existing image and identity. It never touches ROMs or saves and never reboots. The container ships it with both agent binaries in /app/device.

## Save protection preview

Pass `-saves /path/to/saves` to enable one-way backup for saves directly under a mirrored platform/RetroHarbor-<game-id> directory. Supported extensions are sav, srm, rtc, mcr and dsv. This is a simulator convention. Verify emulator naming and layout before relying on it. Requires a private state directory with enough room for queued snapshots and atomic no-replace rename support at the restore destination.

For experimental KNULLI backup of a flat save such as `gb/Moon.srm` for a managed `gb/Moon.gb`, first verify the actual emulator save path and player. Take the 64-character game ID from the installed folder after `RetroHarbor-`. Add these flags to the normal paired KNULLI command, replacing GAME_ID with that ID.

```sh
-saves /userdata/saves -native-save 'GAME_ID=Moon.srm'
```

Repeat `-native-save` for additional files. This switches new capture from mirrored folders to the listed files only. Previously queued snapshots still retry. The platform comes from the inventory. Only single-file games with an exact matching filename stem qualify. Missing saves or uninstalled games are skipped. Conflicting managed names, links or duplicate mappings block capture. An unrelated unmanaged game may use the same save, so confirm ownership before enabling uploads. Remove obsolete mappings when changing players or installations. Verify a version appears under Backups before relying on this feature. Physical emulator layouts remain unverified.

Before enabling uploads, stop the normal agent, exit the game and wait at least three seconds. Run this offline check with the same paired state and ROM root. Replace GAME_ID and the filename as above.

```sh
./retroharbor-linux-arm64 -adapter knulli -state ./private -roms /userdata/roms -saves /userdata/saves -native-save 'GAME_ID=Moon.srm' -check-native-saves
```

The JSON report counts selected mappings, ready saves, missing games, missing saves and empty or recently modified saves. The command verifies the managed game contents for each present save and checks the local frontend. It exits successfully only when every selection is ready. It never connects to the server, queues snapshots or processes restores. Ready means the local file could be read. It does not establish player ownership or confirm a server backup.

When idle, the agent snapshots stable nonempty regular files up to 16 MiB and journals them locally until it receives a matching hash receipt. Preserve the state directory across outages. Pending files require the game to remain assigned or be reassigned. Backups stay in the server state volume indefinitely. Monitor available space and back up that volume separately.

For replacement, pair and approve the new device, assign the same player and collection and enable saves. Under Backups, choose Restore on the old version, select the new device, then confirm Restore a copy. Look under RetroHarbor-Restores/<game-id>/<request-id>/ in the save tree. Copied means the device verified the recovered file. It does not activate it. Check emulator compatibility and preserve a copy of the current file before manually importing. No automatic overwrite or bidirectional synchronization.

## Optional transfers

* Use `-game-rate 1048576` to cap game writes to approximately one MiB per second or `-pause-games` to keep control and saves active without applying game changes. An interrupted download resumes on the next pass. The agent continues heartbeat and backup attempts during long transfers.
* Set `-media` to an existing private directory for immutable JSON and PNG copies under the game ID and checksum. PNG copies must pass a full decode, size and dimension checks even when the checksum matches. An invalid existing copy blocks acknowledgment and stays untouched. This adapter preserves local edits and leaves EmulationStation metadata untouched. Native KNULLI artwork import still requires hardware verification.
* For firmware, provide an existing `-bios` directory. Names are paths inside it, such as `scph5501.bin` or `dc/dc_boot.bin`. With `-adapter knulli` and no `-allowlist`, the agent uses KNULLI's own BIOS list in /usr/bin/knulli-systems as an independent check: it installs a file only when the path is listed and the downloaded bytes match one of its MD5 values. Setup passes `-bios /userdata/bios` when that folder exists. Other devices need a trusted local `-allowlist` JSON file mapping each path to its SHA-256. Unlisted or mismatched files are skipped and logged. A file already on the device is never replaced or downloaded again. The destination must support atomic no-replace renames. No firmware ships with the project.

## Policy simulator

Sync a freshly assigned player device with rules via `-once`. With that agent stopped, run `-state ./private -roms ./roms -simulate-play GAME_ID -seconds 30` on the same binary, substituting the game ID in the installed directory name. No connection is needed. The state lock prevents competing simulations. The next connected pass uploads daily totals. The simulation uses the last stored rule set for the duration of a session. It never launches, monitors or stops a real game. See the root README for limits.

## Additional adapter contracts

The opt-in desktop adapter expects a cooperating launcher to refresh a regular file named idle in the private state directory only while idle, deleting it before play. A missing or older-than-ten-second lease blocks installation. On a change, read the JSON string from reload.json and atomically write that same string to reloaded.json only after a successful refresh. Without a matching receipt within five seconds the agent reports failure. The launcher is responsible for excluding starts during installation. No external command is accepted.

The experimental batocera adapter shares the KNULLI loopback API checks. Verify the exact OS and permissions before use. Neither physical target is certified. For remote deployment see the [relay guide](../deploy/relay/README.md).

## Read-only compatibility probe

The Linux ARM64 and AMD64 binaries support `-probe` before enrollment. Run only the matching binary on a test system. For example, on the ARM64 handheld run `./retroharbor-linux-arm64 -probe` once at the menu and again with a game already running. The JSON report includes architecture, presence of standard directories, system CA availability, a coarse clock check and the frontend status category. It does not pair, persist state, enumerate games, change metadata or request a reload. The only HTTP request goes to the device's loopback running-game endpoint.

`Filesystems` names the filesystem behind `/`, `/userdata` and the standard ROM, save, BIOS and system directories under fixed labels, never paths. Add `-state /path/to/candidate` to include an existing candidate state directory as `State`. The probe reads mount information only and never creates or changes the directory. `ext`, `btrfs`, `f2fs` and `xfs` can hold Unix permissions. `exfat`, `vfat`, `ntfs` and `fuse` usually cannot. `tmpfs` and `ramfs` are RAM and lose everything on reboot. `overlay` and `other` need a closer look. A suitable type is a hint only. Still run `-check-state` and the reboot test below.

An idle result depends on an exact API response. Unknown or unreachable results block installation. A directory check does not prove write permission, available space, executable support or persistence. Include the firmware version separately when reporting results. Verify the downloaded binaries with SHA256SUMS before use. Builds are unsigned developer previews.

### Scarab storage compatibility

One RG35XX H running the May 11, 2026 Scarab build returned HTTP 201 and the expected message when idle and HTTP 200 while playing. The ARM64 probe found the CA pool and standard directories. On the tested exFAT data mount, creating a 0700 directory produced 0777 and hard links were unavailable. Atomic sibling renames with RENAME_NOREPLACE worked for files and directories and refused existing destinations. Older preview binaries that require hard links are unsuitable for that mount.

Use a separate private, persistent Unix-permission filesystem for the state directory. The agent refuses broadly accessible identity storage. Temporary RAM can support disposable tests only. Do not disable the permission check or format an existing card. The game, media and recovery destinations can be on a different filesystem from state. Verify each mount separately. A successful status probe does not certify startup, reload, save layout or parental enforcement.

### Check state permissions before pairing

Run `./retroharbor-linux-arm64 -check-state -state /path/to/private` as the intended agent user against an existing directory. This read-only command exits before pairing or network access. It requires a directory owned by that user with mode 0700 and rejects a symbolic link as the final directory entry. Normal startup applies the same check. Use trusted parent directories. Verify persistence across reboot and exclusion from network shares separately. If the check fails on stock exFAT, leave games in place and select a separate private location for state.

The KNULLI adapter checks for an idle frontend again immediately before requesting a reload. A busy or unknown response defers the revision. A rejected reload fails the attempt. The next poll verifies existing managed files and retries without downloading matching games again. A successful reload response does not confirm menu visibility or launchability.

### Preview a first KNULLI installation

Stop the agent first. With an approved identity and an assigned collection, run the following against an existing candidate ROM root. Use a trusted path and the same trusted HTTPS origin as enrollment.

```sh
./retroharbor-linux-arm64 -check-install -state ./private -roms /userdata/roms -servers https://games.example.org
```

The agent requests the current manifest even if that revision was acknowledged on temporary storage. It checks EmulationStation status, counts missing or linked platform directories and occupied game destinations, and compares game bytes plus 1 MiB against the free space at the ROM root. The JSON report omits titles, hashes, paths and device identifiers. A nonzero exit means a check failed or the assignment is empty.

This command does not download games, modify the inventory, report deployment status or reload the menu. A pass assumes one filesystem and does not test writability, allocation overhead, add-ons, supported extensions or menu visibility. Do not switch a running installation to a new root by reusing its inventory.

### Keep device state with its original ROM folder

New pairings remember the resolved ROM directory and adapter. Changing either stops synchronization before the agent uses a previous deployment receipt or inventory. For a native test after a simulator run, keep the old state intact, use a fresh private state directory, pair a new device with the native adapter and assign the test collection to it. The read-only `-check-install` command can still inspect another destination.

For pre-upgrade identities, stop the old agent and back up its private state. Only if you can independently confirm the original settings, run the following once with the original paths and adapter.

```sh
./retroharbor-linux-arm64 -confirm-original-root -state ./private -roms ./roms -adapter sim
```

This local upgrade checks recorded game folders and hashes, saves the binding and exits. An empty or absent inventory provides no evidence of the original location, so confirmation relies on the operator. If content is incomplete, finish the transfer with the previous binary first. Never use confirmation to switch destinations. A different card mounted at the same path cannot be detected by this check.

### Check the KNULLI game index after a test sync

Stop the agent and wait for EmulationStation to finish refreshing. Use an approved identity, the original HTTPS origin and the native ROM path.

```sh
./retroharbor-linux-arm64 -check-menu -state ./private -roms /userdata/roms -servers https://games.example.org
```

This diagnostic reads the current assignment and verifies each managed game directory against its expected contents and hashes. While idle, it reads the [frontend game index](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpApi.cpp) for each verified platform. The JSON counts assigned games, verified directories and indexed games. A game counts once if at least one of its files matches both the exact absolute path and system name. An empty assignment, missing match, busy frontend or unsupported response produces a nonzero exit. A platform response is limited to 16 MiB.

No reload, sync, gameplay or deployment report is triggered. Index membership does not prove a game appears under current filters or launches correctly. The route and response format need validation on Scarab.

### Preview KNULLI text metadata

Stop the agent and leave the frontend idle. With an approved pairing and a synced collection, run the read-only preview before considering a fill.

```sh
./retroharbor-linux-arm64 -check-metadata -state ./private -roms /userdata/roms -servers https://games.example.org
```

The JSON counts verified single-file games with assigned JSON sidecars, games that would change and empty fields eligible for filling. For nonblank source descriptions, developers, publishers, genres and eligible player counts, it also counts identical fields and differing local values that would be preserved. Zero games checked means no eligible sidecars were inspected. Verification errors stop the preview without printing partial counts. No game names, paths or field values appear in the report. A later fill recomputes the changes.

### Optional native text metadata test

Use a disposable KNULLI installation with a backed-up gamelist, an approved native pairing and one indexed single-file game with a JSON sidecar. Stop the normal agent and avoid games, scraping or metadata editing during the test. This experimental command writes to EmulationStation.

```sh
./retroharbor-linux-arm64 -adapter knulli -fill-metadata -state ./private -roms /userdata/roms -servers https://games.example.org
```

The command checks the assigned game against its managed inventory and file hash, verifies the sidecar checksum, then fills empty description, developer, publisher, genre and player count fields. A game still named after its file, which is EmulationStation's default, gets the sidecar's title. Only counts from 2 through 128 qualify because a missing player count defaults to 1 on the server. Existing ranges are preserved. Names you or a scraper set are preserved. It skips multi-file games and games that are not installed as assigned, and never sends ratings, favorites or history. Each update is read back before counting it. Zero updates can mean no eligible fields. On error, inspect the gamelist before retrying. Earlier writes can remain in place. The frontend has no atomic edit lock. Filled details survived a power cycle on one KNULLI handheld.

The same command then adds an assigned cover (a fully decoded PNG up to 2 MiB) to games whose record has no image. EmulationStation saves an upload as `images/<file name>-image.png` in the system folder and replaces any file already there, even art another game or a scraper uses. So the agent skips a game when any `<file name>-image` file exists in that folder, or when `images` is not a plain folder. Each cover is read back byte for byte before counting it. Covers on hardware have not been tested yet.

The installed KNULLI service runs the same fill with `-fill-after-sync` after each applied revision. It first waits a few seconds, because EmulationStation rebuilds its game lists in the background after a reload. A failed fill is logged, never fails the sync, and is retried on up to four later polls. The service fetches a game's details only when they are new, changed or missing from the menu, and a cover only when the game has no image and nothing is in its place. Once a day, while idle, it looks for missing details and covers without a sync, so they come back after EmulationStation's game list was reset.

### Compare assigned artwork with KNULLI

Stop the agent and leave the frontend idle. Run the following with an approved identity and its managed ROM folder after a test sync.

```sh
./retroharbor-linux-arm64 -check-artwork -state ./private -roms /userdata/roms -servers https://games.example.org
```

The read-only check compares assigned PNGs for verified single-file games with EmulationStation's primary image. It checks SHA-256, fully decodes each assigned PNG (up to 2 MiB and 2048 pixels per dimension) and checks the frontend game identity. It returns aggregate counts only.

* Matching means byte-identical artwork.
* Existing means different bytes, including recompressed artwork. Keep these images.
* Missing means no image reference in the frontend record. A file may still exist on disk.

All zeroes can mean there were no eligible assignments. Invalid PNGs, unverifiable games or broken image references stop the check. The check uploads, saves and overwrites nothing. Physical Scarab compatibility remains unverified.

### Check a native launch and preview cached rules

After installing a small synthetic test game with a paired native KNULLI agent, stop the agent and launch that game manually from the menu. Use the same state and ROM directories.

```sh
./retroharbor-linux-arm64 -adapter knulli -check-playing -state ./private -roms /userdata/roms
```

The diagnostic reads only local state, game files and the loopback running-game endpoint. It checks the reported system and absolute path against the inventory, verifies the whole bundle and checks that the same game is still reported. Hashing large games can slow gameplay.

Status is idle, unmatched or verified. Only verified games receive an offline rule preview. Check the JSON fields even on exit code zero. Missing rules, expiry and unreliable clocks are separate outcomes. The report omits titles, file paths and IDs. Errors include changed files and a game exiting during verification.

For a verified game with valid cached rules, `Boundary` explains a block or identifies the next limit under continuous play. Values include `game-list`, `schedule`, `daily-budget`, `weekly-budget`, `extension-end` and `policy-expiry`. Schedule hours use the time zone saved with the rules, or UTC without one, and a zone the agent does not know makes the rules `unavailable`. Budgets count UTC days. For example, `RemainingSeconds` of 30 with `extension-end` means the regular rules must be evaluated again in 30 seconds. The game may still be allowed then. Only interpret the duration when `CachedRule` is `would-allow`. Other outcomes return zero.

Enforced is always false. This snapshot cannot block play, measure elapsed playtime or report a session to the server. The preview reflects only cached policy and previously recorded usage. It cannot detect changes on another device while offline. Native launch matching still needs physical validation.

### Native batch checks

KNULLI and Batocera sync now require existing, non-linked platform directories. Before downloading, the agent checks the assigned platform folders and new destinations and estimates the remaining game bytes across the collection, crediting regular staged partial files. It skips a game without a platform folder, one that does not fit, one whose files were changed or deleted, and one with something else in its place, and installs the rest, smallest first when space is short ([decision 044](../docs/DECISIONS.md)). The server shows the reason beside each game. A removed game that was changed, or whose platform folder is missing, stays where it is and is tried again at the next sync.

If the ROM folder has no platform folders, none of the installed games can be found or the card cannot be read, the sync fails and nothing is removed. Check the mounted storage before retrying. A missing record beside existing game folders also stops the sync, see the recovery steps below.

The estimate assumes one ROM filesystem and leaves 1 MiB free. Per-file capacity and hash checks still run. A later failure, such as a lost connection, can leave individual verified games installed without acknowledgment of the full revision.

### What a sync reads again

A sync reads a new game in full after the download and again before it is published, and a removed game in full before it is moved aside. Other installed games, and your own copies in the system folders, are not read again while their size and modification time are the same ([decision 048](../docs/DECISIONS.md)). A file that was not read for 30 days is read in full at a later sync, up to a twentieth of the remembered bytes or 64 MiB per sync, whichever is more, and at least one file. The inspection commands and `-fill-metadata` always check in full.

This is kept in `verified.json` in the state directory. It is safe to delete while the agent is stopped: the next sync reads and fetches everything once. Older agents ignore it.

A change that keeps both the size and the modification time is noticed only at such a full check. Times are compared to two seconds, because FAT keeps no more. FAT stores local time, so a new time zone or daylight saving can make every file look changed and be read once.

### Measure one KNULLI session offline

For a supervised test with a paired native device, sync a player policy first. Stop the regular agent, launch a managed test game, then start the foreground observer with the same private state and ROM root.

```sh
./retroharbor-linux-arm64 -adapter knulli -track-play -state ./private -roms /userdata/roms
```

After verifying the active game, the observer samples the local frontend every five seconds. It saves daily totals locally while the same game remains active, including time beyond configured limits. It exits on game change, exit, sample failure, unreliable clock or policy expiry. Resume normal sync to report daily seconds through the existing policy acknowledgment. No game name or filename is added to the report.

This estimates running time, including pauses. It can miss short sessions, the final partial interval and time before verification. It cannot distinguish an immediate restart of the same game between samples. No tracking runs by default. This command neither blocks play nor stops an emulator. Physical testing remains pending.

### Replace a rotated proxy key without pairing again

Certificate renewal with the same public key needs no pin change. If the proxy key changes, stop the agent. Obtain both SHA-256 public key digests from trusted administrator records or certificate files on the proxy host using the command above. Never accept a new pin solely from a failed connection. Verify the origins still belong to the same RetroHarbor deployment.

```sh
./retroharbor-linux-arm64 -adapter knulli -state ./private -roms /userdata/roms -servers https://games.example.org -pin "$OLD_PIN" -replace-pin "$NEW_PIN"
```

Use the original adapter and directories and include every configured origin. Each must answer the anonymous health check with a trusted HTTPS chain, valid hostname and matching new key. The command sends no device credentials and exits without syncing. If any check fails, the stored key stays unchanged. On success restart normal sync without either pin flag. An anonymous health response cannot establish server ownership. Keep the independent key verification step.

### Native sync acknowledgment

KNULLI and Batocera now wait for every assigned game to have at least one matching file in the frontend index before reporting a nonempty revision as applied. A valid but incomplete index defers the revision. An unreadable or malformed index, as EmulationStation returns while it rebuilds its lists, also defers it for up to three polls in a row of a running service, then fails the attempt. A private receipt records the accepted reload by device and revision so later polls, including separate one-shot runs, can retry verification without repeating that reload.

If a revision stays deferred, wait for the frontend to settle, run the menu check and verify platform support. Queue a new revision to request another refresh. For removals, the agent records the old managed paths privately before archiving. Even when the assignment becomes empty, it waits for those exact paths to disappear from each affected platform index. A stale entry defers acknowledgment across restarts. A missing index endpoint or malformed response fails verification, including when the last game on a platform disappears. The standalone menu check covers only assigned games. Indexing cannot prove visibility under a particular filter or successful launch.

## Recover a KNULLI inventory after losing temporary state

If a reboot cleared private state but left installed games intact, revoke the lost enrollment and pair again under the same owner with `-adapter knulli -pause-games -once` and no save sync. Assign the original collection. Stop the agent, leave the handheld idle and use `-check-menu` to inspect the assignment. Confirm that every assigned RetroHarbor folder was previously installed by this owner. Matching bytes alone cannot prove ownership.

Replace 1 with the current assignment revision from Devices. This authorizes normal sync to manage those folders again, including archiving them on removal.

```sh
./retroharbor-linux-arm64 -adapter knulli -state ./private -roms /userdata/roms -servers https://games.example.org -recover-inventory 1
```

Recovery requires an absent inventory, a stable nonempty assignment and complete matching folders. It only creates the private inventory. It never downloads games, changes ROMs or saves, reloads the menu or acknowledges deployment. Resume normal sync afterward. Recovery cannot restore credentials, queued saves or cached rules. RAM-backed state still disappears on reboot.

## Test Linux storage across a reboot before pairing

A private directory in RAM can pass `-check-state` and still lose pairing on reboot. To test a candidate directory, run as the intended agent user on the same device throughout. Use an existing private directory outside network shares.

```sh
./retroharbor-linux-arm64 -state /path/to/private -test-persistence start
```

Keep the printed code somewhere separate. After a normal reboot, repeat the command with the code in place of `start`. The agent never initiates a reboot or connects to a server during this test. The first step writes one 64-byte marker named `.retroharbor-reboot-` followed by the first 16 characters of the code. Verification is read-only. A missing or changed marker, unsafe permissions or the same Linux boot fails verification. Leave pairing until the test succeeds and you have checked share exclusions.

A pass demonstrates one boot change only. Start a fresh test for each new check. You can remove the matching marker manually afterward.

### Inventory conflicts

The agent checks the entire private inventory before syncing, including entries for games removed from the assignment. It rejects linked inventory files, empty game entries, inconsistent file paths or game IDs, unexpected destination names and invalid or shared staging paths. Native metadata, play checks and legacy binding use the same validation.

If a conflict appears, stop the agent and preserve the state directory and game folders for inspection. Check the original storage mount and compare the inventory with a trusted backup before retrying. The recovery command cannot overwrite an existing inventory.

### Restore retries during play or network loss

The agent checks for an idle frontend again after downloading a restore. If a game started during the transfer, the agent defers writing the copy. If confirmation fails after publication, the next attempt checks the existing copy against the requested SHA-256 and retries confirmation without another download. A changed or linked copy blocks confirmation. Preserve any local edits and request a separate restore copy if needed.
