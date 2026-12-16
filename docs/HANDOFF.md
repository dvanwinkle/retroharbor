# Handoff · 15 December 2026

Current state for whoever picks up development next. It merges the laptop Codex handoff with notes from the Claude session that built the admin screens and household looks. Update or replace this file when the state changes. Decisions belong in DECISIONS.md, not here.

## Before starting

- Check that no other developer, agent or scheduler is working on the repository. The laptop's hourly development and daily pull request automations are paused. None was started on the Mini.
- Use a fresh checkout and your own GitHub credentials and Git identity. Keep the development clone apart from Portainer, live volumes and ROMs. Never copy a virtual environment, credentials, private enrollment files or an automation database from another machine.
- Read AGENTS.md, docs/PRODUCT_BRIEF.md, CONTRIBUTING.md, docs/DECISIONS.md, agent/README.md and deploy/PORTAINER.md. RetroNest is the brief's working name. Keep the brief intact.
- Use Python 3.14, Node 26 and Go 1.26+. Set up as CONTRIBUTING describes. `npm ci` in web/ installs the bundled pixel font that the Cartridge look needs. Run `sh scripts/check.sh` with synthetic data. In agent/, run `go vet ./...` and `go test -race ./...`. Build Linux binaries with `sh scripts/build-agent.sh` into a new directory.

## Release and deployment boundary

- The latest release is [v0.1.0-alpha.3](https://github.com/dvanwinkle/retroharbor/releases/tag/v0.1.0-alpha.3) at `bc0d1c3`. Release CI passed.
- The Portainer branch `portainer-preview` is at `e769791`. Its expected image is `ghcr.io/dvanwinkle/retroharbor@sha256:3885571c100299857f4e61035d93a05be0d2aea9cbb41132a432b9f00e7093f0`.
- Scout manages the live stack. The live rollout and handheld upgrade have not been independently verified. Confirm the running digest, polling, HTTPS health, administrator sessions, preserved device records and the read-only library with Scout before relying on them. Keep the existing LAN restrictions and TLS settings. Do not expose services publicly.
- Main has four commits after alpha.3: collection edits, library sorting, player covers, separate admin screens, documentation and household looks. Main CI passed at `99dbbeb`. None of this is released, deployed or tested on hardware.
- Pushing a version tag can update Portainer automatically after CI. Agree release, backup and deployment timing with the owner and Scout first. A server rollout does not update the agent.

## Next work, in priority order

1. [Stock KNULLI · #7](https://github.com/dvanwinkle/retroharbor/issues/7), through [decision 028](DECISIONS.md). The live server is reachable only through a Cloudflare Tunnel, whose key cannot be pinned, so pairing waits for SSH provisioning and LAN device trust. Build it in small steps: server identity key and LAN device listener, signed device requests, the provisioning sequence and Add a handheld screen, then the Ports installer fallback. Publishing the LAN port is a live stack change for the owner and Scout. Test on the handheld after each device-facing step and follow [KNULLI_TEST.md](KNULLI_TEST.md) where it still applies.

   Done so far: server identity and LAN listener, signed requests, SSH provisioning and the Add a handheld screen. On 16 December provisioning set up the test handheld (KNULLI Scarab 2026/05/11) end to end from a local LAN test server, synced a synthetic game, and survived sleep and a hard power cycle (#20). Left: a refused default password on hardware and the Ports fallback (lower priority, since KNULLI has an SSH toggle). Next is a release and publishing the LAN device port on the live stack, both with the owner and Scout.

   Test handheld state on 16 December: RetroHarbor removed (install, state image, services, test game). The owner's `romsync`, `romm_metadata_sync`, `bios_sync` and `syncthing` services are enabled again. SSH stays on for the next test. The managed snes folder from the 15 December test and its gamelist entry were removed at the owner's request; the gamelist backup is beside it. On this device `reboot` powers off, so leave restarts to the owner.
2. **Save round trip on a device.** Confirm the agent, pairing and owner, then use a disposable test save. Stop the regular agent for diagnostics. Confirm the emulator's actual filename and run the offline native save check before enabling a mapping. Verify the backup in the UI, restore a separate copy, compare hashes and confirm the active save is intact. Test managed removal and reinstallation separately, including a platform's last entry. Never modify original files.
3. [Metadata and firmware · #9](https://github.com/dvanwinkle/retroharbor/issues/9). Preview before filling missing fields, preserve existing edits and back up the gamelist. PNG validation and comparison exist. Automatic image linking is unresolved: the upstream JSON importer skips path fields, and the media importer could overwrite unreferenced artwork.
4. [Offline play policies · #11](https://github.com/dvanwinkle/retroharbor/issues/11). Cached previews report limits and remaining time, and opt-in session tracking records usage. Native launch blocking, graceful exit and enforcement on a real device remain unverified. Never present the previews as working parental enforcement.

## Web UI notes

- Decisions 026 and 027 explain the per-task admin screens and the household look.
- The owner chose two looks, Harbor (default) and Cartridge. Pocket LCD, a BIOS setup screen and a 1990s desktop were considered and dropped. Per-user looks are a possible later step, layered over the household value.
- To add a look: add a `:root[data-look="name"]` block at the end of web/style.css, add the name to the `Look` model in server/main.py and to `looks` in web/ui.tsx. The browser test runs axe after switching to Cartridge, so cover any new look there too.
- Known gaps, which are not bugs:
  - Collections have no order and games have no added date, so there is no reordering and no "recently added" sort.
  - Devices show free space only, because the agent reports no capacity.
  - Play-rule hours stay in UTC because devices compare UTC hours. The UI shows local equivalents.
  - Phones get a compact filter row rather than a filter sheet.

## Working agreement

Continue small tested increments on main with conventional commit prefixes (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`). Run the full checks after every change. Ask the owner before large structural changes. Update GitHub issues with sanitized evidence and keep documentation current. Use synthetic fixtures only. Keep device identifiers, network details, credentials and private game data out of Git. In progress reports, keep main, released builds and verified deployments distinct.

Hardware writes, releases, deployments and production changes are excluded from unattended work. If the owner wants the earlier cadence back, first check that no equivalent job is already running. That cadence was development hourly and pull request review daily at 9 a.m. America/New_York. Reviews look at actual diffs, contributors, compatibility, security and checks against current main. Merge only verified safe changes at the reviewed commit with passing checks. Avoid privileged execution of untrusted code, skip overlapping runs, and stop when no independent roadmap work remains.
