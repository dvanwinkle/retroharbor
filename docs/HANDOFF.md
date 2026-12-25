# Handoff · 25 December 2026

Current state for whoever picks up development next. It merges the laptop Codex handoff with notes from the Claude session that built the admin screens and household looks. Update or replace this file when the state changes. Decisions belong in DECISIONS.md, not here.

## Before starting

- Check that no other developer, agent or scheduler is working on the repository. The laptop's hourly development and daily pull request automations are paused. None was started on the Mini.
- Use a fresh checkout and your own GitHub credentials and Git identity. Keep the development clone apart from Portainer, live volumes and ROMs. Never copy a virtual environment, credentials, private enrollment files or an automation database from another machine.
- Read AGENTS.md, docs/PRODUCT_BRIEF.md, CONTRIBUTING.md, docs/DECISIONS.md, agent/README.md and deploy/PORTAINER.md. RetroNest is the brief's working name. Keep the brief intact.
- Use Python 3.14, Node 26 and Go 1.26+. Set up as CONTRIBUTING describes. `npm ci` in web/ installs the bundled pixel font that the Cartridge look needs. Run `sh scripts/check.sh` with synthetic data. In agent/, run `go vet ./...` and `go test -race ./...`. Build Linux binaries with `sh scripts/build-agent.sh` into a new directory.

## Release and deployment boundary

- The latest release is [v0.1.0-alpha.19](https://github.com/dvanwinkle/retroharbor/releases/tag/v0.1.0-alpha.19) at `c8dc052`. Main also has play schedules in local time (decision 040), which is not released or deployed. It needs no migration. To roll it out, release it, re-run setup on each handheld to update its agent, then switch each player's rules to local time and check the hours. Before going back to an older server, set the rules to UTC hours. Release CI passed and moved `portainer-preview` to its image on 25 December; nobody has confirmed yet that the live server runs it. It adds the Original releases only filter in Find games (decision 039), with no database or agent change, so going back to alpha.18 needs no copy. alpha.18 at `b2e5356` has been live since 25 December. From alpha.17 to alpha.18: installed games stay when storage goes missing, handhelds sync by themselves after scans and lookups, files renamed in the library no longer upset a handheld, including when a game leaves a collection and returns before the handheld syncs, age ratings from IGDB with presets for new accounts, exact IGDB details for wanted games, password changes, IGDB keys from the environment, handhelds that keep syncing after moving to another player, library scans that no longer block edits or stop after a database error, uploads that no longer freeze the server while storage is slow, an IGDB lookup that carries on past a game it cannot get, an inbox that carries on past a file it cannot read or file, and handheld setup on a fresh KNULLI card that has no services folder yet. From alpha.8 to alpha.17: IGDB details, the inbox, Find games, the want list, API tokens, removal of missing games, IGDB screenshots, users with their own collections and handhelds, app sign-in, and filling wants from an archive folder (decisions 030 to 038).
- alpha.18 migrates the database to schema 024, and older images refuse to start on it. Going back needs a copy of `app.db` made before the update, and Swarm's automatic rollback cannot do that by itself. A rehearsal with synthetic data covered the update from alpha.17 and the way back. The release notes have the copy command.
- Portainer GitOps polls `portainer-preview`, and release CI moves that branch only on a `v*` tag. Pushes to main never deploy. A tag deploys within one poll, so every tag needs the owner's explicit approval. Coordinate the live stack with the owner.
- The live app stack publishes no host ports. Separate LAN-only stacks own the device port (TCP passthrough to the app's 8443) and the LAN browser port, and a proxy shim carries the public browser route. alpha.6 published 8443 from the app stack too: the app task stayed pending and the site was down until the port was removed. `tests/test_deploy.py` now keeps ports out of `deploy/portainer.swarm.yaml`. The owner keeps a private handoff with the topology. Keep it out of Git.
- Handheld setup is on in production through two stack environment variables, `RETROHARBOR_DEVICE_PORT` and `RETROHARBOR_DEVICE_URL`. These survive GitOps redeploys, but edits made to the stack file in Portainer do not.
- The public route blocks `/api/v1/agent/` (handheld traffic) and allows `/api/v1/devices/` (signed-in admin traffic, including starting setup).
- A server rollout does not update the agent. Re-running Devices → Add a handheld on an approved handheld installs the agent from the new image and keeps its approval.

## Next work, in priority order

0. **Verify the core before adding features.** The owner has put agent updates from the server on hold until then. Next in line: check alpha.19 against real services.

   Randomized runs of the real server and agent on 24 December, with synthetic games, renames, lost storage, restarts and killed syncs, matched a model of what each handheld should hold, also across an upgrade from alpha.17. Before alpha.18 a handheld could get stuck on "unmanaged or modified content" after a file was renamed or copied in the library and its collection was synced again. alpha.18 prevents this, but does not repair a handheld that is already stuck: take the game out of the collection, sync, and add it back.

   **Still to check in production.** Tests used synthetic data and a stand-in for IGDB. Not yet confirmed: Find games and its Original releases only filter, the want list and screenshots against the real IGDB, a wanted game filled from the owner's real archive and reaching a handheld, a real handheld syncing its own collection, and app sign-in and API tokens through the public route. The alpha.18 installer has not run on a real handheld: a second one was set up with alpha.17 after its missing services folder was made by hand. The owner has confirmed that the inbox files games on the real share.

1. **Gaps found during the production rollout.**
   - Handhelds keep their agent until setup is re-run. An agent update from the server, keeping pin and checksum checks, is on hold at the owner's request.

   Status of [stock KNULLI · #7](https://github.com/dvanwinkle/retroharbor/issues/7) and [SSH provisioning · #20](https://github.com/dvanwinkle/retroharbor/issues/20) on 18 December, on the test handheld (KNULLI Scarab 2026/05/11) against production v0.1.0-alpha.8:
   - Verified: SSH setup from the public admin page, approval, sync, mapping RomM's `genesis` folder to KNULLI's `megadrive`, the menu refresh and managed-only removal. Earlier runs against a local test server covered recovery after sleep and a hard power cycle.
   - Left: a refused default password on hardware, and the [Ports fallback · #21](https://github.com/dvanwinkle/retroharbor/issues/21), which is low priority.
   - Test handheld: it is paired with production as "Purple" and has SSH on. Ask the owner before leaving it on with the default password. The owner's own sync services are enabled. On this device `reboot` powers off, so leave restarts to the owner.
2. **Save round trip on a device.** Confirm the agent, pairing and owner, then use a disposable test save. Stop the regular agent for diagnostics. Confirm the emulator's actual filename and run the offline native save check before enabling a mapping. Verify the backup in the UI, restore a separate copy, compare hashes and confirm the active save is intact. Test managed removal and reinstallation separately, including a platform's last entry. Never modify original files.
3. [Metadata and firmware · #9](https://github.com/dvanwinkle/retroharbor/issues/9). Preview before filling missing fields, preserve existing edits and back up the gamelist. The agent now fills missing details and covers after each sync and checks firmware against KNULLI's own BIOS list. The owner saw details and artwork arrive on the test handheld. The issue still needs sanitized evidence before it is closed.
4. [Offline play policies · #11](https://github.com/dvanwinkle/retroharbor/issues/11). Cached previews report limits and remaining time, and opt-in session tracking records usage. Native launch blocking, graceful exit and enforcement on a real device remain unverified. Never present the previews as working parental enforcement.

## Ideas for later

Not started. The owner decides when, after the core is verified.

- **An app on the handheld,** opened from KNULLI's Ports menu and driven with the buttons, as a screen on top of the existing agent.
  - First version: the handheld's games and their state, sync progress, plain errors and Sync now.
  - Next: browse the library by collection and filter rather than typing, add and remove games, and let a child ask for one. A pairing code on screen could later replace SSH setup.
  - It acts as the handheld's owner, so a child's age limits and approvals still apply. That needs new, narrow device permissions on the server; today a handheld can only fetch what it was assigned. Browsing works on the home network only.
  - Start with a read-only look at which graphics and controller libraries KNULLI has, and the screen size. Other systems such as muOS need their own work.
- **Agent updates from the server,** with an Update button in Devices and an automatic option.

## Web UI notes

- Decisions 026 and 027 explain the per-task admin screens and the household look.
- The owner chose two looks, Harbor (default) and Cartridge. Pocket LCD, a BIOS setup screen and a 1990s desktop were considered and dropped. Per-user looks are a possible later step, layered over the household value.
- To add a look: add a `:root[data-look="name"]` block at the end of web/style.css, add the name to the `Look` model in server/main.py and to `looks` in web/ui.tsx. The browser test runs axe after switching to Cartridge, so cover any new look there too.
- Known gaps, which are not bugs:
  - Collections have no order and games have no added date, so there is no reordering and no "recently added" sort.
  - Devices show free space only, because the agent reports no capacity.
  - Play-rule hours are local to a saved time zone (decision 040), but daily and weekly budgets still reset at midnight UTC, which is the evening in New York. Moving them to local days also changes how the agent records play time and how the server works out today.
  - Phones get a compact filter row rather than a filter sheet.

## Working agreement

Continue small tested increments on main with conventional commit prefixes (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`). Run the full checks after every change. Ask the owner before large structural changes. Update GitHub issues with sanitized evidence and keep documentation current. Use synthetic fixtures only. Keep device identifiers, network details, credentials and private game data out of Git. In progress reports, keep main, released builds and verified deployments distinct.

Hardware writes, releases, deployments and production changes are excluded from unattended work. If the owner wants the earlier cadence back, first check that no equivalent job is already running. That cadence was development hourly and pull request review daily at 9 a.m. America/New_York. Reviews look at actual diffs, contributors, compatibility, security and checks against current main. Merge only verified safe changes at the reviewed commit with passing checks. Avoid privileged execution of untrusted code, skip overlapping runs, and stop when no independent roadmap work remains.
