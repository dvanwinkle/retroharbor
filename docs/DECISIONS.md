# Founding decisions

## 001 · Name, scope and license

[RetroNest Core](https://github.com/emira4i/RetroNest-Core) already uses the proposed name in emulation. RetroHarbor suggests a home port for handhelds. An unrelated festival branding concept uses the same name. Initial repository and web searches found no obvious competing game project under that spelling. This is preliminary screening only. [RomM](https://github.com/rommapp/romm) overlaps on library management. Our focus is family operation across handhelds, durable saves and remote device reconciliation. Start independently with synthetic data.

Choose [AGPL-3.0-only](https://www.gnu.org/licenses/agpl-3.0.html) so operators of modified network versions must offer corresponding source to remote users. [Apache 2.0](https://choosealicense.com/licenses/apache-2.0/) includes explicit patent provisions and permits proprietary derivatives. [MIT](https://choosealicense.com/licenses/mit/) minimizes reuse friction but also permits closed hosted modifications. Favor reciprocal improvements. Contributions use the project license without a CLA. Review third-party terms before integrating providers or redistributing binaries.

## 002 · Single writer

One FastAPI process serves the React build and runs one durable scan queue. Use SQLAlchemy Core with explicit SQLite statements, WAL and Alembic. One active scan per database, with a process lock and bounded restart recovery. Read files outside write transactions and publish complete snapshots atomically. Scope the first UI to a single administrator and a configured mount. A small typed fetch wrapper and refresh during scans suffice for this view. Revisit a query cache as independent screens arrive.

## 003 · Connection and threat model

An untrusted network can redirect endpoints, interrupt transfers or replay commands. Use an operator-configured HTTPS origin for browsers, with TLS termination at a trusted proxy. Deny foreign origins and hosts, require a custom header on mutations and issue expiring opaque cookies. Protect first setup locally. A compromised host can read the database. Restrict host access and protect backups. Treat library inputs as untrusted and never extract archives during indexing.

For M2 prefer per-device keys over reusable bearer credentials for durable identity. Keys complicate provisioning but avoid keeping replayable long-lived tokens on the server. Evaluate standard mTLS support through proxies before committing. Pair via short-lived single-use codes with administrator approval. Pin logical identity across explicitly trusted endpoints, rotate and revoke per device, scope short-lived file grants to manifests. Never trust discovery or follow arbitrary redirects. Require unique command IDs, verified hashes, atomic staging and durable acknowledgements.

Prefer local HTTPS then reachable public HTTPS on 443. Retry with jitter and periodically retest trusted paths. No inbound device service. CGNAT requires a reachable server, tunnel or later outbound relay. Captive portals and transfer limits can block sync. Separate control, save and bulk queues. Persist policies, pending work, offsets and inventory offline. Never infer enforcement from delivery. Test outages, hostile endpoints and clock drift in simulation before hardware validation.

## 004 · Direct enrollment preview

Use a high-entropy bearer token scoped to one device plus TLS chain validation and a dedicated operator-provided proxy public-key pin. This works with TLS termination without forwarding client certificates. The server holds token digests. Compromised device storage still enables impersonation until revocation. Revocation prevents new transfers and cannot recall bytes already delivered. Do not share the pinned key with unrelated services. Key rotation currently requires manual trusted provisioning. A later public-key device identity can reduce credential replay exposure. Do not allow insecure fallback.

Deployment targets a private subdirectory per game under the original platform folder. A journal records intent before transfer. Stage all components on the target filesystem, verify and rename the complete directory, then request a reload. A revision can contain several independent games. Failed batches may leave verified games installed but remain unacknowledged. Assume exclusive ownership of managed paths and a trusted local user. Independent heartbeat and save attempts run during long downloads.

## 005 · Recheck KNULLI before refresh

Asset transfers can take place after game publication. Check the local running-game endpoint again at the reload boundary and withhold the applied report on uncertainty or refresh failure. Reuse the deployment journal on retry. Separate HTTP calls cannot exclude a launch between the final check and reload. Native launcher coordination remains unverified.

## 006 · Separate destination inspection from deployment

An applied revision on temporary storage cannot establish readiness on the native ROM volume. Use an authenticated manifest GET and read-only local checks for the proposed destination. Treat existing game directories as occupied even when the agent has an inventory for a different location. Never infer ownership or acknowledge a revision from this report.

## 007 · Bind the local inventory to one deployment destination

A server revision belongs to a paired device. Persist a digest of the resolved ROM directory and adapter with its private identity before enrollment. Reject changes locally before normal synchronization, including the already-applied fast path. A read-only inspection remains independent. Existing identities require explicit confirmation of their original settings and verification of any recorded games. This prevents accidental path and adapter changes but does not identify removable media or protect against state tampering. No protocol or database migration is required.

## 008 · Separate index membership from refresh acceptance

The [upstream HTTP handler](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpServerThread.cpp) schedules refresh on the UI thread. A successful HTTP response can precede completion. Check indexing on demand after refresh without changing the deployment receipt. Compare verified managed paths and platform names locally, discard unrelated metadata and return only aggregate counts. Do not infer launchability or trigger another refresh when a check fails.

## 009 · Explicit native text import

The [upstream importer](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpApi.cpp) accepts partial string fields. Use its path-derived MD5 only for lookup. Require the expected path, system and ID as well as SHA-256 checks on content. Restrict the operation to a separate opt-in command and a small field allowlist. Compare two reads before writing and verify the result, including previously populated fields. A concurrent change between the last read and write remains possible. Do not rewrite gamelist XML, attempt rollback over new edits or treat text import as a game deployment acknowledgment.

## 010 · Compare native artwork before importing

The [upstream media importer](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpApi.cpp) writes to a scraper-selected path without an exclusive creation guarantee. An empty frontend field cannot establish that the destination is unused. Keep artwork comparison read-only until publication can protect unreferenced local files. Fetch the known loopback media route for a verified managed game and ignore URLs in metadata. Retain no image data after comparison.

## 011 · Verify a running game separately from enforcing rules

A busy status alone does not identify a managed game. For an explicit offline check, match the frontend system and path to the bound installation, verify inventory hashes and read the running game again. Evaluate the existing simulator rules only after a match. Keep the result local and avoid inferring session length from a snapshot. No enforcement or server acknowledgment follows from this check.

## 012 · Check native assignments before staging games

A desktop simulator can create platform folders on an empty volume. On a handheld, a missing platform folder may indicate a wrong mapping or unavailable card. Require real platform directories for native operations, check every new destination before starting transfers and account for partial downloads. Keep per-game atomic publication, hash verification and exclusive rename checks because free space and files may change during transfer. Decision 044 replaces stopping the whole assignment for one game.

## 013 · Observe one session independently of enforcement

Explicit foreground observation uses two matching frontend samples per interval and the existing private usage file. Persist completed intervals only, split at UTC midnight and reject gaps over ten seconds or inconsistent clocks. Restarting the observer starts a new interval. Policy synchronization later sends cumulative daily counts so repeated receipts cannot double-charge a day. The simulator shares date splitting but still reserves intervals in advance. A sampled running game does not establish active input or enforce a limit.

## 014 · Explicit proxy key replacement

Pin changes require the original digest and a separately trusted replacement. Check the private identity and destination binding first, then validate every supplied HTTPS origin using the replacement pin before atomically updating the identity. Preserve device credentials, inventory and policy. Do not automatically adopt a key from the network or follow redirects. Require any pending device token rotation to finish before this operation.

## 015 · Require index evidence for native deployment

Extend decision 008 to use the index check during normal KNULLI and Batocera sync. The reload endpoint queues work. Store its acceptance separately from the server acknowledgment and recheck the index on subsequent polls until every desired bundle is represented. Reuse hashes verified in the current reconciliation. A new revision requests a new reload. If the process stops after a reload and before saving the receipt, a retry may request another reload. Removal-only revisions retain the previous acknowledgment semantics.

## 016 · Recover lost KNULLI inventory only with owner confirmation

Temporary private storage can disappear while managed game folders survive. Normal sync continues to reject unknown folders. An explicit recovery command requires the operator to confirm a revision on an enrolled device. Verify every assigned folder and file hash while idle, compare the assignment again, then publish the private inventory exclusively. Content checks cannot establish provenance, so the operator must confirm prior ownership. Leave transfers and deployment acknowledgment to subsequent reconciliation.

## 017 · Test state persistence separately from permissions

Keep the existing permission check read-only. Offer a separate opt-in Linux test before enrollment to distinguish private temporary storage from a directory that survives a restart. Store a digest of a random nonce and the kernel boot identifier in an exclusively created marker. Retain a checksum in the operator's code to detect marker changes. Verification requires a different boot and matching marker on the same device. This diagnostic assumes trusted parent directories and operator control. It cannot establish future durability or network share exclusions.

## 018 · Preview native text updates before writing

Share the field comparison between the read-only KNULLI preview and the optional fill. Report only aggregate counts and discard partial reports on verification errors. The preview grants no write authorization. A fill reads current data again and retains the checks for concurrent edits and post-write verification.

## 019 · Explain the next offline play limit

Use one evaluation for the simulator and native running-game preview. Report one limiting rule and seconds until reevaluation, with no game identifiers or raw policy. Game eligibility and policy expiry still constrain extensions. Keep missing rules, expired rules and clock uncertainty distinct from a policy block. The preview does not debit usage or enforce the result.

## 020 · Preserve player ranges and validate staged artwork

The [frontend metadata definition](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/MetaData.cpp) represents player counts as strings. Fill only empty fields with explicit multiplayer counts. A normalized single player value is indistinguishable from an omitted value. Preserve custom ranges.

Apply the artwork audit's full PNG validation to both newly downloaded and existing media copies. A matching checksum alone cannot establish that the file decodes. The [upstream JSON importer](https://github.com/batocera-linux/batocera-emulationstation/blob/master/es-app/src/services/HttpApi.cpp) skips path fields, so a text metadata patch cannot safely attach staged images. Decision 010 still applies.

## 021 · Validate the full inventory before reconciliation

Removed games have no current assignment entry to constrain which folder gets archived. Verify each recorded target and relative file path against the same artifact mapping used for incoming manifests, require unique staging paths and reject linked journals before processing any entry. Keep the existing content verification before moving directories. Structural validation cannot establish provenance, so private storage and trusted backups remain necessary.

## 022 · Require menu evidence for native removals

Extend decision 015 to cover removals. Record the prior managed paths in private state before archiving. The active inventory still controls file operations. Pending removal records only identify index entries to check. Keep them across retries and restarts until a successful index read shows the old paths absent or a new assignment restores the same target. Require valid absolute paths and the expected system for removal checks. An unavailable platform index cannot prove absence. Physical behavior after the last game leaves a system remains unverified.

## 023 · Require explicit flat save mappings on KNULLI

A platform save folder can contain unrelated games and multiple versions with identical names. Require an operator-selected game ID and filename, derive the platform from the validated inventory and reject ambiguous managed stems. Keep the existing mirrored convention by default. Scope duplicate detection to the game and path. Use the existing snapshot queue, hash receipt and separate restore copies. Matching names cannot establish ownership of unmanaged saves.

## 024 · Check flat save mappings offline before upload

Share the mapping and file stability checks with native capture. The explicit diagnostic additionally verifies the installed bundle against the inventory while the frontend is idle. Keep this potentially expensive hash check out of the recurring backup loop. Report aggregate readiness only and exit before creating a server connection. No queue or restore changes are needed to test a mapping.

## 025 · Revalidate restores at publication and confirmation

A transfer can outlast an idle check. Recheck before creating the restore directory and publishing the copy. On retry, verify any existing regular copy under the request-specific directory before fetching bytes. Require the target device to remain authorized, assigned the game and associated with the same player as the source when recording confirmation. Keep confirmation idempotent while eligible. These checks do not lock the emulator or activate restored saves.

## 026 · Give each admin task its own screen

Replace the stacked admin sections with hash-routed screens and badges for pending requests and devices. Selection becomes one dock for collection, exception and fulfillment actions. Edit collections in place with an audited endpoint. Membership changes reach a device only when it is reassigned. Players fetch covers by offer ID after the same eligibility and rating checks as requests, so game hashes stay hidden. Keep play-rule hours in UTC because devices compare UTC hours. Show the local equivalent beside each hour. (Decision 040 replaces the UTC hours.) Show free device storage only, since the agent does not report capacity. Replace browser confirm dialogs with in-page dialogs that list consequences.

## 027 · Store one look for the household

An administrator picks the theme in Settings. The server stores it in a settings table and returns it with the session, so players and the sign-in page match without a per-user preference. Each look is a block of CSS variables plus a few component overrides, and the browser test runs its accessibility checks in both. Fonts ship with the app because it must work offline under a self-only content policy. Per-user looks can later layer over the household value.

## 028 · Provision handhelds over SSH and trust the server on the LAN

Decision 004 asks the operator to supply a proxy key digest and a private state location. Stock KNULLI has neither an obvious place for state nor a proxy of its own: the root filesystem is RAM, /userdata is exFAT, and a Cloudflare Tunnel holds a shared key that cannot be pinned. A parent without technical knowledge cannot be expected to fix this. Setup becomes: enable SSH on the handheld, enter its address under Devices and press Set up.

The server opens one SSH session started by the administrator. It runs a fixed sequence and accepts no free-form commands: probe the device, stop with a plain reason if a check fails, upload the verified agent, create a private ext4 state image on the card with a boot service that checks and mounts it outside /userdata, write the server address, server key fingerprint and a single-use enrollment code, start the agent, then disconnect. It tries the KNULLI default login first and otherwise asks for the password once without storing it. It records the SSH host key it sees, logs each step for audit and keeps no SSH access afterward. It never touches ROMs or saves and never reboots without asking. At the end it may offer to change a default password but never does so silently. This is a narrow exception to the rule against arbitrary shell: the agent itself still accepts no commands, and all later sync stays device-initiated HTTPS. A downloadable installer script for the handheld's Ports menu runs the same steps where SSH is unavailable.

A handheld that sleeps or leaves the network does not close the SSH connection. The server checks the connection every 15 seconds while it is quiet and ends the setup after three unanswered checks, about a minute. The handheld's SSH server answers these checks itself, so a slow step without output, such as creating the state image, is not cut off. A setup on a handheld that still answers ends after 30 minutes. Either way the unfinished step fails with the reason and a new setup can start.

The server generates its own long-lived identity key on first start and serves devices on a LAN listener with it. The handheld pins the fingerprint delivered by provisioning, so no certificate authority, DNS change or proxy is needed. Each device creates its own key pair at enrollment and signs every request with a timestamp and nonce. The server stores public keys only, which removes replayable bearer tokens. The administrator still approves each new device by name and model, which limits address spoofing on the LAN. Decision 004 remains for operator-configured HTTPS origins until remote sync is designed.

Device sync is LAN-only by default. Remote sync and game downloads over a remote route will be later opt-in settings, off by default. Tunnels such as Cloudflare decrypt traffic at their edge, and their terms restrict bulk file delivery. Signed requests and signed manifests keep a tunnel from impersonating a device or altering what gets installed, but it can still read content, including children's play data. The browser app can use any HTTPS route the operator chooses. The Swarm stack must publish a LAN port for the device listener. Discovery on the LAN, on-screen feedback from a Ports script, the network share layout and power-loss behavior of the state image all need hardware verification.

## 029 · Sign device requests

Implements the device keys in decision 028. The agent's existing 32-byte secret becomes an Ed25519 seed for new pairings. Enrollment sends the public key, and each request carries the device ID, Unix time, a random 128-bit nonce and a signature over the method, raw request target, time, nonce and body hash. The server verifies before any route runs, accepts a nonce once and keeps it for twice the freshness window. The window is ten minutes either side because handhelds often lack a battery clock. A rejection includes the server time, and the agent adopts it and retries once when its clock differs by more than a minute. Time proves freshness only, so trusting the server clock over pinned TLS adds no new trust. Signed bodies need a declared length of at most 17 MiB, so a chunked body cannot exhaust memory. Re-enrolling the same key while the device is pending returns its ID, which recovers a lost response without a new code. Rotation registers a new public key signed by the old one. Devices paired with bearer tokens keep working until re-paired, and new token enrollments are refused. Stolen device storage still allows impersonation until revocation, as with tokens, but nothing the server stores or a proxy observes can be replayed.

## 030 · Let an opt-in inbox add games to the library

The library mount was read-only so RetroHarbor could never damage a collection. Adding games meant copying files to the share, scanning and building a collection by hand. Letting RetroHarbor write to the library removes those steps. The mount stays read-only by default; setting the library mode to rw turns on an inbox at .retroharbor/inbox inside the library, which the scanner already skips.

A new file in the inbox is left alone until it has been unchanged for 30 seconds, so a copy in progress is never read; an upload through the web app is complete when it lands. RetroHarbor hashes each file and holds it when it is not a usable game, is made of several files (CUE, M3U), is already in the library by content, or has a name taken by a different file. The system comes from the owner's choice, a DAT checksum or the file extension; extensions that fit several systems wait for the owner. DAT files the owner supplies in .retroharbor/dats mark known good dumps and supply canonical names. The project cannot ship them. A file whose system has a DAT but no match waits for the owner. Filing copies, syncs and verifies the hash before the game gets its name and the inbox file is deleted, and never overwrites, renames or deletes an existing library file (decision 041). Folders RetroHarbor creates take the permissions of the folder they sit in, and filed games take their folder's permissions without execute bits, so anyone who can add games to the share can also use the inbox and manage what was filed. Folders made by earlier versions are widened to match; folders RetroHarbor does not own are never changed. Filing and the owner's removals are audited. A library scan then adds the game, and the IGDB lookup runs for it when credentials are set. Duplicate checks need a current index, so the inbox waits for any queued scan and runs one first on a fresh install. A file that cannot be read, or whose folder or storage does not take it, is held with the reason and never stops the files after it. It is tried again every ten minutes and whenever the owner checks the inbox, because fixing permissions or freeing space does not change the file itself.

RetroHarbor does not search for or download games. Only free homebrew whose license allows redistribution may later be offered for download.

## 031 · Browse IGDB for games on the library's systems

Seeing which games exist for a system meant leaving RetroHarbor. Find games lists and searches IGDB, limited to platforms that match a library folder. IGDB was chosen over DAT files because it has covers, descriptions and one entry per game, where DATs list every regional dump by file name and the project cannot ship them. Nothing from a browse is stored in the database: IGDB stays the source, and a bounded number of covers stay in memory.

A game is marked as in the library when its stored IGDB match is that game. A game without a match counts when its normalized title is the same and its folder is a platform the game was released on. This can miss other regional titles, but it does not claim a game from a different system. Sorting by rating count or release leaves out games without that value, and IGDB ranks text searches itself. Covers pass through the server so that the content security policy stays closed and household browsers never contact IGDB. Browsing and background lookups share one request timer, because IGDB's limit of four requests a second applies to the owner's credentials as a whole. The screen is for the administrator only and offers no game files, in line with decision 030.

## 032 · Keep a want list that the library ticks off

People should be able to pick games in Find games and have them reach a handheld once a file is supplied. A want stores the IGDB game, its name, and the library folders for the systems it was released on, limited to one system when the owner was browsing one. Whether it has arrived is computed from the library with the same matching as Find games, not stored, so files added by the inbox, by hand or before the want all count, even with IGDB unreachable.

By default an arrived game only stays in the library. The owner can choose a collection for it, and the server then adds the game and resyncs handhelds using that collection in one transaction, through the same checks as a manual edit. A refusal, such as a family rule, changes nothing, is shown on the list and is tried again. Each want is delivered once and audited, so a game the owner later takes out of the collection is not put back. A game the inbox just filed waits up to ten minutes for IGDB details and its age rating so that a handheld receives them in the same sync.

The list never looks for or downloads files. The owner supplies them, in line with decision 030. Players asking for games is left for later.

## 033 · Open the API to other apps with revocable tokens

Other apps, such as a phone app, need the want list, games, collections and the rest. The web app's API already covers these, so apps use the same routes instead of a second set, plus single-game and collection reads that the web app did not need. A browser session does not suit an app: it lasts 12 hours and needs the administrator's password.

The administrator creates named tokens in Settings, either read or manage. Only a hash is stored, the secret is shown once, and revoking works on the next request. A token reaches only routes listed in `server/tokens.py`, so a new route stays closed until someone lists it. Accounts, passwords, IGDB credentials, play rules, pairing, handheld setup and approval, save restores and tokens themselves stay with the signed-in administrator: a lost phone must not lock the owner out, let a new device in or loosen a child's rules. Extending play time by 15 minutes is allowed, as it is temporary. Manage calls are audited with the token's number.

Token requests skip the browser origin check when they carry no Origin header. Another site cannot send the token, and a request with one never falls back to a session, so cookies set by a proxy do no harm. No CORS headers are sent. The integration keys in the environment remain for services limited to one capability. The want list key added after alpha.14 was never released and is replaced by read tokens.

## 034 · Let the owner remove missing games

A game whose files are gone stays in the library as missing, so that a lost mount or moved folder does not erase collections and details. People also delete files on purpose, and there was no way to clear those entries. Removal is a separate, confirmed and audited action, and a scan never does it.

The request carries the number of games the owner was shown and is refused if that has changed. It is also refused during a scan, when storage cannot be read, or when none of the files last seen can be found, so an empty mount is not mistaken for deleted games. A single missing system folder looks the same as a deleted one, so the confirmation says to check storage in that case. Removal deletes only database rows: the entry, its details and artwork, and its collection membership. A game with save backups is kept. So is a game whose file is back; the reason is shown. Handhelds that held a removed game sync in the same transaction. Players keep the title of a game shared with them, as one waiting for a file, a want returns to waiting, and play-rule exceptions stay in case the file returns. API tokens cannot remove games.

## 035 · Keep IGDB screenshots on the server

Screenshots help people decide what to play. For each game matched on IGDB, the lookup stores up to 10 as JPEGs, using IGDB's 720p size because its screenshot sizes crop older 4:3 pictures. They are kept in the database like covers, so they work offline and browsers never contact IGDB, but in their own table: covers and details are sent to handhelds, and screenshots would take space on a small card for no use there.

New games are identified before screenshots are fetched, in batches, so a large library does not delay details for a game that just arrived. Earlier matches are filled in the next time the owner looks up games or the inbox looks up a new one. A picture that fails is tried again at the next lookup and does not hold up other games. The database grows with the library, and so do copies made of it.

## 036 · Give users their own collections, and each handheld one

A household can have several people with one or more handhelds each, all signing in from their own apps. Collections used to be the administrator's alone, and a handheld used exactly one of them, so two people sharing a list could not differ by a single game.

Collections now come in three kinds. Global ones belong to the administrator, and everyone can see them. Personal ones belong to one user and are private to them. Every approved handheld has exactly one of its own, which decides what is installed on it. A collection can *follow* another, which means it includes that collection's games and keeps up with changes to it. A personal collection may follow global ones, and a handheld's may follow global ones and its owner's personal ones. Nothing may follow a handheld's or make a global one depend on a user, so there are no cycles and a user cannot change what others get. Existing handhelds keep what they hold: the upgrade gives each a collection that follows the one it used, without a new sync.

With shared lists, one game must not block a change for everyone. A sync now leaves out a game it cannot send and says why, where it used to refuse the whole edit. An installed game whose file is missing is left on the handheld, so an unplugged disk does not empty it. Whether a handheld has a file is recorded when it reports a finished sync and carried over to the next one, so several edits in a row do not lose track of it. A change that makes no difference to a handheld does not make it sync. A file renamed in the library keeps the name a handheld already has it under, because the agent refuses a known game under a new one; downloads find the file by its checksum. The server remembers the names each handheld was sent until the handheld confirms the game is gone, because a game can leave a collection and return renamed while the handheld is off. After a scan or an IGDB lookup, handhelds whose games, details or firmware changed sync by themselves.

Standard users choose freely within their play rules. A child's handheld still gets only games approved for them. A child adding a game to it asks for that game, and the administrator adding one approves it. Children see the library within their rules. They cannot search IGDB or want games, because IGDB is not filtered by age. The administrator can give an approved handheld to another user at any time, which used to be possible only before its first sync. It then stops following the previous owner's personal collections.

An app signs in with a username and password and gets a token that acts as that account. This replaces the browser's 12-hour session for apps, and means the administrator's password is not needed on everyone's phone. The token is stored as a hash, listed in Settings, and ends on sign-out, when the account is disabled or after 90 unused days. Wrong passwords count toward the same limit as the web sign-in. People can change their own password, and the administrator can set a new one for a user; both end that account's other sign-ins. Tokens made in Settings are separate and stay. The administrator's own app sign-in is held to the routes a manage token can use (decision 033), so a lost phone cannot change accounts or approve devices.

## 037 · Fill wants from a local archive

Some people keep a large set of games, zipped one per file in a folder per system. When someone taps Want, a game in that set should be added to the library for everyone. Putting everything in the library would bury the games people chose, so the set stays in a separate folder: `.retroharbor/archive` in the library, or **ARCHIVE_DIR**. RetroHarbor only reads it. This does not change decision 030: it never looks for or downloads games online.

A want matches a file whose name, without region and release tags, is exactly the wanted title on one of its systems. Similar names are not guessed. Among several versions it takes a finished one over a beta or hack, then a preferred region, then the newest revision. The single game file inside the zip is copied to the inbox, which files it as usual without overwriting anything. A file from the archive is not held back when it is missing from a DAT, because whoever set up the archive has already chosen its contents; its state is still shown. Zips with several game files or disc tracks, password-protected ones, `.7z` files and anything over 4 GB are left alone with a reason on the want list. A failed file is not tried again until it changes. The game then gets the IGDB details of exactly what was wanted, instead of a guess from its file name. Names inside a zip are reduced to a plain file name, so they cannot write elsewhere.

## 038 · Start accounts open, with age presets

A new child account sees every game, which is what most self-hosters expect, and presets make a stricter start one choice while creating it. A preset only fills in ordinary play rules, so it can be changed later and nothing remembers which one was used. Presets set rating limits and no time limits, because handhelds do not enforce time yet and a preset must not suggest that they do. The rules and the account are saved together, so a child never has a moment without them. Approval per game (decision 036) applies either way.

Rating limits hid nearly everything before, because ratings came only from the owner's own files. The IGDB lookup now stores an ESRB rating, or PEGI when there is none, beside the match. It is kept out of the details sent to handhelds, so filling it in for an existing library does not make every handheld sync. A rating in the owner's own file wins. Many games older than the rating boards have none, so the form says how many and offers to include them.

## 039 · Narrow Find games to original releases by date

Find games mixes original releases with homebrew and other later additions. The ideal filter would show only games published on cartridges. IGDB does not record that. Its physical or digital marker belongs to store listings, which old games rarely have. The filter therefore keeps games first released by the end of a system's last commercial year and leaves out what IGDB calls mods and forks. It is named Original releases only, because it does not check for a cartridge and also suits disc systems. It is off by default.

The last years are a fixed list in server/find.py, checked against published game lists where those had dates, and rounded late when the end is unclear, so that a stray later game shows rather than a real one being hidden. Home computers, arcades and systems that also sold downloads have no year and are not filtered, and the screen names them. Known gaps: games without a release date are hidden, unlicensed games from the time still show, new games sold on real cartridges are hidden, and a late fan port of an old game can slip through, because the date is the game's first release on any system.

DAT files were considered. Their names tag aftermarket and unlicensed games, but each installation would need one for every system, matching by title misses games, and filtering after IGDB answers leaves pages of uneven length. The conditions go to IGDB instead, repeated for each group of systems with the same year, because IGDB documents alternatives only between whole groups. Tests use a stand-in for IGDB, so the results have not been checked against the real service.

## 040 · Keep play hours in a named time zone

This replaces the UTC hours of decision 026. Parents think in local hours, and converting them to UTC in the browser cannot work: an evening can cross midnight UTC, Friday evening becomes Saturday, and a fixed UTC hour moves when the clocks change. Rules now store an IANA time zone beside the hours, and the agent compares local time. Rules without a zone mean UTC, so existing ones keep their meaning and need no migration. The server checks names against the pinned tzdata package and the agent carries its own copy, so neither depends on system files. An agent that does not know a zone reports the rules as unavailable and never falls back to UTC.

An older agent would read local hours as UTC. Agents that understand zones ask for `policy?zone=1`. Any other agent gets revision 0 for rules outside UTC, which it already treats as nothing new, because an error would stop its games and saves from syncing too. It keeps its last rules until they expire. An older server ignores the zone, so rules must go back to UTC hours before a rollback.

The form uses the browser's zone for new rules and keeps the saved one when editing, so a parent who is travelling does not change it by accident. Switching leaves the hour numbers alone and asks the parent to check them. Budgets still count UTC days, and the form says when they reset. Moving them to local days is separate work, because it changes how play time is recorded.

## 041 · Give a filed game its name only when it is complete

This replaces the way decision 030 wrote games. It created the file under its final name, so a crash or power cut during the copy left half a game that the next scan listed, and the complete file was then held because its name was taken. Filing now writes a hidden `.retroharbor-filing-` file in the same system folder, which the scanner skips, verifies it, and moves it into place in one step. Uploads and games from the archive get their inbox names the same way.

The move must fail when the name is taken, even if it was taken a moment ago. A hard link does that; the temporary name is removed afterwards. Some network shares have no hard links, so the fallback is a rename that the system refuses when the name exists. A plain rename would replace the other file, so it is never used. Storage that offers neither keeps the game in the inbox with an explanation, and refuses uploads.

A crash can still leave a temporary file. RetroHarbor looks for them at startup and then hourly, and removes those with its exact name pattern, in the folder where it makes them, that this server is not using and that have been unchanged for an hour. The hour protects a second server that shares the library. Half games left by earlier versions look like any other library file, so they are not removed automatically.

## 042 · Let decisions on requests change

A decision used to be final: a declined game could not be approved under Requests, asking again was accepted but did nothing, and an approval could only be undone with a play rule. The administrator can now change a decision in either direction, and a player can ask again after a no, with the request button or by adding the game to a handheld's collection.

Each player still has one request per game, and its status changes in place. Asking while it is open does nothing, and it can only be asked again after the administrator has answered or the player has cancelled, so a player cannot pile up requests. There is no waiting time after a no: a request nobody wants to answer can be left open. Requests are listed by latest activity, so a repeated one is seen.

A decision names the status it was based on, and is refused if that has changed. Two decisions at once therefore cannot silently overwrite each other. Without that field only a pending request can be decided, as before, so older apps cannot undo a decision by accident. Every decision is audited, with the one it replaced.

Taking back an approval syncs the child's handhelds, which remove the game like any other that left the collection (decision 036). Until a handheld syncs, its copy stays playable, and the screen says so. The game stays in the collection, so approving it again sends it again. Handhelds of standard users never depended on approval and do not change. A title that nobody is approved for any more leaves the list of those waiting for a file.

## 043 · Skip bad files instead of failing the scan

A scan used to stop at the first file it could not use, so one bad name or playlist among thousands hid every new game. It now skips that file, finishes and lists what it skipped with a reason. The list is stored with the scan, limited to 100 files with the full count, and names are shown only to the administrator because play rules can hide games from others.

A skipped file must not cost anything the library already has. Its previous entry is kept, including the stored identity and every part of a disc set, so handhelds are not told to remove or change files because a playlist or track is broken. The set stays listed even if a track is really gone, until its playlist or sheet is fixed or removed. When a playlist is new, the discs it seems to name are held back rather than added as separate games, because fixing it later would leave those behind as missing. Paths in a broken playlist may be wrong, so files beside it also match by name alone. A new playlist that cannot be read at all gives no names, so its discs are added as games.

Only problems that belong to one file are skipped: its name, permissions, format, or a change during the scan. Input and output errors, unreadable folders, a scan that can read none of the files, and an empty scan after a populated one still fail and change nothing, because they look the same as a lost mount. A single file on a damaged disk therefore still fails the scan, which then names it.

## 044 · Skip a game a handheld cannot take

This replaces the part of decision 012 that stopped the whole assignment at the first problem, and applies decision 036 on the handheld: one game must not hold up the rest. The agent still checks everything before the first transfer. A game is now left out, with a reason, when its system has no folder, it does not fit, its files were changed or deleted on the handheld, or something else is in its place. The rest is installed and removed as usual. When space is short, the games that need the least go first, so most get in. Nothing that was changed is overwritten, moved or forgotten, also when it left the collection: it stays recorded and is tried again at the next sync.

A missing card must not look like a missing folder. The agent stops, and reports a failed sync, when the ROM folder has no system folders, when none of the games it installed can be found while any of them is still wanted or lacks its folder, or when reading the card fails. It checks again before removing anything. This is stricter than it has to be: someone who deletes the only installed game by hand has to take it out of the collection before others install. A different card holding some of the same managed folders cannot be told apart. Game folders without the agent's record of them still stop the sync, because writing a new record would rule out the recovery of decision 016.

The agent sends the skipped game IDs with its finished report, up to 5,000, and the server keeps the reasons until the next finished one. The manifest says `skips` when the server understands this. For an older server, or a longer list, the agent installs what it can and reports the sync as failed, because "applied" would claim the skipped games too. An older agent sends no list and still installs everything or fails. A finished sync is not repeated by itself when space is freed or a folder appears; the owner chooses Sync now.

## 045 · Keep filing while a lookup runs

The inbox used to look up a filed game itself and wait for the result. A lookup also fetches every missing screenshot in the library (decision 035), so one new game could hold up the files after it for as long as that took. Lookups started by the inbox now run in the background, like those started in Settings, and still one at a time. A game filed meanwhile is either picked up by the running lookup or gets the next one: the inbox comes back every two seconds while a filed game waits for a lookup, and waits 30 seconds after one that failed. A wanted game can now be ready to send while its lookup is still going, so it also waits for its age rating, within the same ten minutes as its details (decision 032). Otherwise a child's handheld could briefly be sent a game that the rating then blocks.

**Check now** asks the inbox's own worker for a check and answers at once, because reading and copying files can outlast what a proxy allows for one request. The answer says that a check is under way, and the screen shows that until it is over.

Stopping the server stops a lookup before its next step. It waits up to two seconds for that, and an answer that arrives later is dropped, so the lookup is repeated after the restart.

A file in the system folder with the size of a new one used to be read in full to compare them. The hash in the library index is used instead when the file's identity, size and both timestamps are what the scan recorded. Any other file is read, at most once per pass over the inbox. An index entry for a file that has changed or gone therefore never hides a duplicate or invents one in that comparison.

## 046 · Put an approved game on a handheld in the same step

Approval says a player may have a game, and a handheld's collection says what is installed on it (decision 036). Approving a shared game changed only the first, so the player saw it approved and it never arrived. The administrator can now name one of the player's handhelds with the approval, which adds the game to that handheld's collection in the same transaction. The two stay separate: approving alone is still possible, and older apps that name no handheld work as before. The web app picks the only handheld by itself and asks when there are several, rather than putting the game on all of them, because storage differs and removing it again is more work than adding it.

A title can be approved before it has a file. The chosen handheld is then stored with the request and used once, when a file is linked. It is cleared when the approval is taken back, and checked again when the file is linked, so a handheld that was revoked or given to someone else gets nothing. Linking also syncs the other handhelds of every player approved for that title, because one may already list the game.

Each request now shows the player's handhelds that list the game and its state there, taken from the handheld's collection, so the screen never claims more than the sync does. Play rules refuse an approval of a blocked game. A title's rating is only known once it is linked, so a game blocked then stays in the collection as blocked, as when the administrator adds one there, and the player is not told it is available.

The administrator adding a game to one of a child's handhelds approves it for the child. That now syncs the child's other handhelds too, where it used to leave one that already listed the game waiting for its next change.

## 047 · Take KNULLI's single-file formats and count the rest

A scan ignored every extension outside a short list without a word. The list now has the formats that are a whole game in one file, taken from KNULLI's own [system definitions](https://github.com/knulli-cfw/distribution/blob/ab3a6809286b3cff1648fb8c96a0200bc869beb6/package/batocera/emulationstation/batocera-es-system/es_systems.yml). One list serves every folder, because folder names are the owner's. A format RetroHarbor accepts may still need a system or emulator that a particular handheld lacks. Agents never looked at extensions, so older ones install the new formats too.

Left out on purpose are formats that need other files beside them (such as CCD, MDS, TOC and MDF), programs, scripts and markers for a folder, extensions that mostly belong to other things (such as PNG, DAT, PAK, GZ and single digits or letters), and systems whose emulators KNULLI [builds only for PCs](https://github.com/knulli-cfw/distribution/blob/ab3a6809286b3cff1648fb8c96a0200bc869beb6/package/batocera/core/batocera-system/Config.in), such as Switch, Wii U and PlayStation 3.

GDI files are handled like CUE sheets, with the same limits, path checks and rules of decision 043, and a playlist can name them. The number of tracks must match, so a cut-off file is not taken for a complete game. A BIN is a disc track on some systems and a whole cartridge on others. It is a game only in the folder of a console for which KNULLI lists BIN but not CUE, and only when no sheet names it. The inbox still holds every BIN, because it cannot tell which it is.

Games already in the library keep their identity, because it depends only on contents and platform. The exception is an ISO track that was listed as a game of its own while its GDI was ignored: it becomes part of the GDI's game, and its old entry shows as missing.

The scan result counts what it left out by extension, up to 20 of them. Text after the last dot in a name can be anything, even part of a title, so only short plain extensions are kept and the rest are counted together. Users other than the administrator get the count alone. Common companions of games, such as details, covers, saves and notes, are not counted. In the inbox, an extension that belongs mostly to one system files a game there. One shared by several, such as PBP, CSO, CDI or RVZ, waits for the owner's choice.

## 048 · Recognize unchanged files on a handheld

Every sync read all installed games in full about three times and fetched every details file and cover. This narrows the full check on every sync that decisions 015 and 021 relied on. The agent now remembers the hash of each file it read, with its size and modification time, and reads an installed game again only when one of them differs. The owner's own copies, which are compared by content, are remembered the same way. Inode numbers and change times are left out because FAT and exFAT keep neither. Times are compared to two seconds, which is all that FAT keeps, and a file written less than four seconds before it was read is not remembered, because a later change could carry the same time.

A size and time cannot prove what is in a file. So they only decide that a game stays where it is. A new game is still read in full after its download and again before it is published. A removed game is read in full before it is moved aside: it happens once per game, nothing checks the files afterwards, and a file the owner changed must stay. Inspection commands, recovery, save checks and play checks also still read everything. A change or damage that keeps size and time goes unnoticed until the full check, which each file gets 30 days after its last one. A sync spends at most a twentieth of the remembered bytes on that, or 64 MiB if that is more, longest unread first, and retries of the same assignment share the allowance. A single larger file still gets its turn.

For details, the agent remembers which fields a file offers, not that they were filled, and asks the menu whether any is missing. For covers the menu's own answer is enough. Something the menu refused, or lost when its list was rebuilt, is therefore fetched again without a separate record of failures. Because a reset does not come with a sync, the service also looks once a day while idle.

All of this is one file in private state, apart from the inventory, so an older agent ignores it. If it is missing or damaged, or cannot be written, the sync does the full work instead of failing.

## 049 · Bound what waits for IGDB

Find games fetches covers and searches through the server (decision 031). Each request held one of the server's 40 worker threads until IGDB answered, so one page of 40 slow covers stopped everything else that needs a thread. Covers now have four threads of their own, and requests that wait for one hold no thread. The image server gets about five seconds for a cover, asked once. A browser waits up to 15 seconds, including the queue, and then draws its usual placeholder. Requests for the same cover share one fetch. A queued cover is dropped when the last browser that wanted it leaves, and a fetch under way is finished and kept. The queue holds 120 covers, and more are refused with 503.

Failures are never stored. The web app tries a missing cover again after 10 and then 40 seconds while it is on screen. It cannot see why an image failed, so this includes covers IGDB does not have.

Searches had the same problem, because they wait for each other. At most eight requests may now wait for an IGDB search, and further ones get 503 at once. They keep their longer time limit and retries, because there is no page to show without the answer.

## 050 · Enable a disabled account again

Disabling an account was final: it was listed nowhere, and its name could not be used again. Accounts are still never deleted, so the name stays taken, but disabled ones are now listed under Family and can be enabled. Creating an account with such a name says so. This comparison ignores case in every alphabet.

Enabling brings back the same account with its play rules, personal collections, requests and history. Its password works again, because the usual reason is a mistake or a break, and the administrator can reset it. Nothing that was signed in comes back: sign-ins end when the account is disabled, and again when it is enabled in case one was under way at that moment.

Its handhelds stay revoked, because one may have been lost or passed on meanwhile. Pairing one again makes it a new handheld with an empty collection. While an account is disabled its requests are hidden, and linking a file to an approved title sends it nowhere. Afterwards pending requests wait for a decision again and approvals still count, but a handheld chosen with an approval is not used unless it is approved and still theirs, so an old approval puts nothing on a handheld by itself.

Like disabling, this is only for the administrator's web sign-in and not for API tokens (decision 033), and it is audited.

## 051 · Copy the database before an update changes it

Older versions cannot use a database that a newer one has changed, so going back needs a copy from before. When migrations are pending, the server now makes one with SQLite's backup API, which includes the write-ahead log. It writes to an unfinished name, checks size, integrity and schema version, and only then gives the copy its real name. Not enough space or any failure stops the start before the database changes. The space needed is the database plus a tenth, or plus 64 MiB if that is more, because the update itself needs room too. New installs and starts without pending migrations copy nothing.

Copies live in a private folder in the data directory. They protect against a bad update, not against losing the disk. The server keeps one copy for each of the last three versions it updated from, and removes others only after the new one is verified and only if the name matches its own exact pattern. One per version matters when an update keeps failing and the container restarts in a loop: each attempt replaces the one before, so the disk does not fill and copies from other versions stay. The cost is that updating again from the same version replaces that version's earlier copy.

Migrations were meant to run in one transaction, but Python's SQLite driver opens one only at the first write to a row, so a failure could leave the first tables changed. The server now opens the transaction itself. A failed update therefore leaves the database as it was, and the old version still starts on it.

The server does not answer while it copies. Docker alone and Compose only mark such a container unhealthy, but Swarm replaces it, which would start the copy again without end. The image's start period is therefore 10 minutes. A crash still ends the container at once; only a server that hangs during its start is noticed later.

A version that finds a schema it does not know stops, says so and names the newest copy it can use. Going back stays a manual step, because it discards everything since the update. There are no downgrade migrations.

## 052 · Let the administrator correct an IGDB match

A match could only be chosen while a game waited for review, so a wrong one could not be undone without writing a details file. The administrator can now search IGDB from a game's page and pick another game on its system, or none, whatever state the game is in. The server checks the choice against the platforms IGDB lists for the game. When IGDB does not know the library folder, there is nothing to check against and any game is accepted.

Details, cover, rating and screenshots are all fetched before one transaction replaces them, together with the audit entry and the handhelds' new contents. Any failure to reach IGDB or its image server leaves the old match whole. A picture IGDB says it does not have is not a failure: a missing cover is cleared, and a missing screenshot is tried again at the next lookup. Only rows that came from IGDB are cleared, so the owner's own files stay. Lookups skip every game that has an answer, including none, and one already under way drops its result if the administrator chose first. At most four of these requests wait for IGDB, for the reason in decision 049.

The new rating counts at once: it can take a game off a child's handheld or allow it. Handhelds whose contents stay the same do not sync. The want list follows the match. A game without a match still counts by its title (decision 031). A game already sent to a collection stays there.

A handheld fills only empty fields (decisions 010 and 020) and never replaces a value, so it keeps a title, detail or cover it already shows. The screen and README say so. Replacing them would need the agent to prove that a value is its own, which is left for later.

## 053 · Let browsers keep the app and pictures

Every response said `no-store`, so each visit loaded the app and every cover again. The app's built files are named after their content, so browsers may now keep them for a year. The page that names them is still never kept, so an update shows at once.

Covers and screenshots are kept privately and checked before each use. The server decides about access before it compares the tag, so signing out or a new age rule hides a picture even when the browser has a copy. The saving is the download, not the request. The copy stays in the browser's own storage after signing out, where someone with access to that computer account could find it. That is accepted for box art and screenshots. Accounts, library data, saves and everything sent to handhelds stay `no-store`.

## 054 · Show recent activity, keep it a year, and keep matches from tokens

The audit log could not be read and only grew. The administrator can now read it in Settings, in plain words with current names. Entries store IDs, so something renamed shows its new name and something gone shows as a former one. An entry without wording shows as stored instead of being hidden. The steps of a handheld setup are left out unless one failed. Sign-ins and password changes now record whose they were. API tokens cannot read the log.

Entries, integration events and players' notices are deleted once they are a year old, checked daily. The newest event and notice always stay: SQLite would give their numbers out again, and a service that asks for everything after a number would miss the next ones.

Tokens can no longer change an IGDB match (decision 052), including those of apps the administrator signed in to. Another match can change a game's age rating, and a lost phone must not loosen what a child may play (decision 033). A token can still choose among the suggestions for a game that waits for review, as before decision 052.

## 055 · Look at the library before calling a file a duplicate

The inbox called a file a duplicate because the last scan had seen the same content, and never looked again. If the library file had been deleted since, removing the inbox file could delete the only copy.

Now the library file must be there, with the content the index has for it or, if it changed since the scan, after reading it again. This is repeated on every pass over the inbox while the file waits, which costs one look at the file's timestamps. When the copy is gone, the file is handled like any new one, so it is normally filed. Removing a duplicate looks once more at that moment and refuses if the copy is gone or can't be read. Storage that gives no clear answer is never taken as "gone" for filing: the file waits and is tried again.

## 056 · Free the space of removed games when the owner asks

Removing a game only hides its verified files on the card, so that a mistake or an interrupted sync never destroys anything. Nothing ever deleted them, so a card filled up as its collection shrank. The handheld now reports the size of its card and of these leftovers, and the device card shows both with a button that deletes them.

The server keeps a counter of requests and the last one the handheld finished. The request rides on the heartbeat until it is acknowledged, so a lost answer or a restart repeats it harmlessly, and only the handheld says that it is done. It waits while a game is running. Something it can't delete is reported once, and the owner can ask again. A game removed after the request but before the handheld gets it is deleted with the others.

The agent only takes directories with a name it gives itself, a prefix and 64 hexadecimal digits, directly inside a platform folder, and never follows links. Leftovers from before this decision have the same names, so they count too. It does not read the files again first: they were verified when they were hidden, and reading gigabytes to delete them helps nobody.

An unfinished download of a game that is no longer assigned is not worth asking about, so it goes by itself, only with the files the assignment listed. Without a readable inventory the agent can't tell which downloads are still wanted, so it leaves them.

A user may do this on their own handheld, like syncing it. Tokens made in Settings may not, because it deletes files.
