# RetroNest — Founding Engineering Brief

## Assignment and authority

Act as founding principal engineer, architect, product designer and initial maintainer. Create a public GitHub repository under my authenticated account, implement the product incrementally, write tests and documentation, create issues and milestones, configure CI and container publishing, and commit and push working changes. Begin implementation, not merely planning or scaffolding. Use RetroNest as a working name; check existing projects and obvious naming conflicts first. Document decisions and blockers. Do not modify my existing production infrastructure or publish personal information, credentials, private network details or copyrighted test assets.

## Product vision

Build the easiest self-hosted retro gaming management platform for individuals, collectors and families: the centralized library experience of Plex, discovery of Steam, parental controls of Nintendo Switch, automation of the *arr ecosystem and reliable cloud-style save backups. A nontechnical parent should be able to install one server, import games, pair handhelds, approve requests and manage devices from a phone, including when traveling.

Today's reference implementation requires RomM, SeerrNG, ROMarrNG, Prowlarr, external download clients, Syncthing, custom collection deployment, artwork, BIOS and frontend refresh services, and device monitoring. Each solves a legitimate problem, but users must reconcile accounts, platform identifiers, metadata, download identities, paths, errors and synchronization themselves. RetroNest should own the complete experience.

## Non-negotiable product principles

- Modular internally, integrated externally: prefer a modular monolith, not mandatory microservices.
- Standard installation: one server container, persistent application data directory, library directory, exposed application port and web UI; one lightweight agent per device. No mandatory Redis, external database, metadata account, VPN or cloud service.
- Local-first, self-hosted, offline-capable. Remote connectivity is foundational, not an afterthought.
- Non-destructive library scanning; never automatically delete original library files or unmanaged device files. Preserve save versions and user-generated metadata. Make destructive actions explicit, reversible where possible and auditable.
- Optional integrations, not required dependencies. Manage only content users are authorized to possess; do not bundle unauthorized ROM sources or proprietary firmware.
- Support single users without requiring household setup. Design for casual users and parents first, without excluding advanced users.

## Architecture

Use a modular monorepo with `server/`, `web/`, `agent/`, `protocol/`, `docs/`, `deploy/`, `scripts/`, and `.github/`. Organize server modules around auth, users, library, catalog, metadata, collections, devices, deployment, saves, firmware, requests, parental policies, jobs, integrations, notifications and audit. Avoid empty abstractions.

Preferred defaults (document justified deviations in ADRs):

- Server: Python/FastAPI, SQLAlchemy, Alembic, Pydantic, SQLite WAL, durable database-backed jobs, structured logging and OpenAPI. Optional PostgreSQL later.
- Web: React, TypeScript, Vite, TanStack Query or equivalent, accessible components, responsive PWA. Serve production assets from the same server container.
- Agent: lightweight Go binary, ARM64 and AMD64, minimal runtime dependencies, persistent local state, outbound HTTPS, device adapters. Verify target libc and filesystem compatibility.
- Deployment: multi-stage AMD64/ARM64 Docker builds, Compose example, GHCR images, non-root where practical, health checks, graceful shutdown, versioned migrations.
- Authentication: local accounts initially, optional OIDC later.
- Versioned `/api/v1` and agent protocol; typed contracts, explicit compatibility policy.

## Domain model

Distinguish platform, canonical game, platform-specific release (region/language/revision), actual game file (size/hash/format), library, collection, user, optional household, device, desired deployment, save artifact, immutable save version, request, policy, durable job and audit event. Use stable internal IDs, content hashes and provider mappings rather than titles, filenames or external IDs alone. Support multi-file releases, cue sheets, multi-disc images, M3U, CHD and archives without treating each file as a separate game.

## Initial device target

KNULLI on Anbernic H700 RG35XX H, ARM64 Buildroot/Batocera-derived OS, EmulationStation. Observed persistent paths: `/userdata/roms`, `/userdata/saves`, `/userdata/bios`, `/userdata/system/services`; service manager `knulli-services`. Local EmulationStation HTTP API observed on port 1234 supports system/game enumeration, metadata updates, artwork upload, game-list reload and running-game status. Verify against the target release; these are observations, not universal contracts. Prefer supported APIs and preserve favorites, play counts and history. Provide simulated adapter for CI; do not require access to my handhelds. Future adapters: Batocera, ROCKNIX, muOS, ES-DE, Steam Deck, Linux desktop and Android.

## Core functionality

### Library and catalog

Import existing local or NAS-mounted directories non-destructively; recursive and incremental scans, configurable platform mappings, hashing, duplicate and missing-file detection, multi-file grouping, metadata editing, search, filters, collections and health reporting. Distinguish broader catalog entries from owned content. Browse by platform, genre, year, region and language; display covers, screenshots, descriptions, player counts, ratings and owned/requested/deployed indicators. Pluggable IGDB, ScreenScraper, TheGamesDB, user-supplied DAT and local metadata providers; review terms, attribution, caching, licensing and rate limits. Core operation must not require provider credentials.

### Device management and deployment

Secure short-lived pairing codes, friendly names, user assignment, platform capabilities, storage/free space, heartbeat, online status, agent version, health and sync progress. Provide straightforward KNULLI installation and eventually guided provisioning. Use desired-state manifests, hashes, incremental/resumable transfers, available-space checks, atomic installation, multi-file consistency, safe paths, retry/recovery and managed-only removal. Defer unsafe changes while emulators are running; refresh frontend after consistent deployment and metadata operations. Show actionable errors. No required Syncthing.

### Metadata, saves and firmware

Deploy titles, descriptions, artwork, screenshots, dates, developers, publishers, genres, players and ratings where supported. Preserve local user metadata. Back up saves automatically with immutable versions, integrity verification, per-user/game organization, retention, storage reporting and explicit restoration. Start with one-way versioned backup; later bidirectional sync must detect conflicts, preserve both versions, handle unreliable clocks and partially written files, and account for emulator compatibility. Never silently overwrite saves. Support device replacement and restore. Validate user-supplied BIOS against known checksums, report missing/conflicting files, deploy only compatible firmware and never overwrite valid BIOS automatically.

### Household, requests and parental controls

Admin, standard and child accounts; optional households; per-user collections, preferences and device assignments; server-side RBAC. Requests: pending approval, approved, declined, waiting for content, available, deploying, ready, failed, cancelled. Separate approval, fulfillment and deployment; deduplicate underlying content fulfillment across users while preserving independent approvals. Existing library content skips acquisition.

Support ESRB/PEGI policies, explicit allow/deny lists, unknown-rating policy, request approval, daily/weekly playtime, bedtime, school-day/weekend schedules, temporary extensions, play history and per-child/device policies. Enforce on server and device where supported, including offline. Handle clock changes, reboot, policy expiry and disconnection. Warn and allow graceful shutdown to protect saves. Do not claim tamper-proof controls on replaceable-SD-card or unrestricted devices; document actual guarantees.

### Optional integrations and diagnostics

Interfaces for external library, metadata, authorized content fulfillment and notifications. Potential integrations: RomM, SeerrNG, ROMarrNG, Prowlarr, external download clients, Syncthing, OIDC, Home Assistant and webhooks. Core product must work without them. Unified dashboard: library/device health, requests, transfers, save backups, jobs, providers, storage, failures and updates. Redacted diagnostic bundles; never silently skip failed operations.

## Universal network connectivity — foundational requirement

Devices and administrator browsers must work across home LANs, VLANs, other households, hotel/public Wi-Fi, mobile hotspots, NAT/double NAT/CGNAT, and remote servers. Prefer ordinary outbound HTTPS on TCP 443. No inbound device ports, static IP, same-subnet assumption, router configuration on device networks, mandatory VPN or proprietary cloud. Captive portals, outages and blocked endpoints remain real limitations; do not promise literal universal connectivity.

### Connection architecture

All agent communication is outbound: authenticated polling, heartbeat, desired manifests, scoped file downloads, save uploads, job reporting, policy retrieval and command acknowledgements. Evaluate long polling/WebSockets/streaming later; retain HTTPS polling fallback. Automatically reconnect after network/IP changes, sleep, outages and server restarts without re-pairing.

Independent connection manager supports multiple trusted local DNS/address, public HTTPS, reverse proxy, tunnel and future relay endpoints. Prefer trusted local paths when available, fail over automatically, periodically reevaluate and resume transfers. Authenticate the same logical server identity across endpoints; prevent spoofing, insecure downgrade and sending credentials to untrusted hosts. Local discovery is optional convenience, never trust by itself.

Connectivity modes:

1. **Direct (initial release):** LAN, public HTTPS, reverse proxy, user-configured tunnel (e.g. Cloudflare Tunnel where suitable) or optional overlay (e.g. Tailscale). Document endpoint reachability and provider transfer limits. Router forwarding must not be required as the only option.
2. **Optional self-hosted relay (later):** both server and device connect outbound to a publicly reachable relay, enabling operation when neither accepts inbound connections. Evaluate established protocols, NAT traversal, end-to-end encryption, direct transfer optimization, multiplexing, abuse prevention, rate limits, availability and costs. Do not invent cryptography or VPN protocols.
3. **Optional managed relay (future):** enable remote connectivity, pair device, use from supported internet-connected networks without manual DNS, router or certificate setup. No mandatory hosted service or subscription. Managed connectivity/off-site saves may eventually fund the project; defer monetization decisions.

Polling alone does not solve server reachability behind CGNAT; a reachable endpoint, tunnel or relay is needed. Keep bulk transfers direct where possible to avoid relay bandwidth costs.

### Identity and enrollment

Remote and local pairing use expiring codes, cryptographically secure device identity, scoped credentials, administrator approval where appropriate, rotation and revocation. Identity independent of IP/MAC/hostname/location. Evaluate public-key authentication vs scoped bearer tokens in ADR. Lost devices individually revocable. No arbitrary remote shell; typed narrowly scoped commands only.

### Transfers and offline behavior

HTTP ranges, resumable downloads, checksum verification, incremental sync, atomic installation, bounded concurrency, bandwidth limits, backoff with jitter and restart recovery. Separate control plane from bulk data: policy updates and saves must not wait behind multi-gigabyte games. Allow any-network transfers, trusted-network-only large transfers, manual approval, bandwidth caps and pausing games while allowing saves. Do not assume metered-network detection is reliable.

Persist last applied manifest, managed inventory, pending backups, last valid policies, playtime accounting, acknowledgements, transfer progress and identity. Devices remain playable offline; queue remote operations and reconcile on reconnect. Distinguish requested, queued, delivered, acknowledged, applied and failed. Never claim applied before device acknowledgement. Define behavior for policy expiry, unreliable clocks and prolonged offline periods.

### Remote UI and acceptance

Remote settings show local/public endpoints, TLS, connectivity health, last remote connection, local/remote/relay/offline status, transfers and actionable diagnostics. Remote admin access must be secure. Initial remote-capable release demonstrates enrollment across separate networks, HTTPS sync, no inbound device ports, IP changes without re-enrollment, resumable transfers, remote save backups, offline usability and reconciliation without mandatory cloud. Test network isolation, failover, high latency, low bandwidth, intermittent links, restarts, credential expiry/revocation, untrusted endpoints, duplicate commands and offline policies using simulated devices.

## UX

Polished consumer-facing game library aesthetic: cover grids, platform artwork, accessible typography, dark/light modes, responsive navigation, meaningful empty states and sync indicators. Navigation: Home, Discover, Library, Collections, Devices, Requests, Saves, Family, Settings; permission-aware. Onboarding: start server, create admin, select library, scan, pair device, assign collection, deploy. No required metadata credentials. Children see eligible games, requests, assigned device content and playtime, not infrastructure or secrets. Parents should be able to replace an SD card and restore games and saves without reconstructing configuration.

## Security, privacy and reliability

Argon2id or equivalent password hashing, secure sessions, CSRF protection, server-side authorization, scoped device credentials, rate-limited auth/pairing, audit logs, secret redaction, input validation, safe filesystem operations, traversal and symlink defenses, archive extraction limits, decompression bomb and SSRF defenses, integrity checks. TLS and server identity verification for remote access; replay protection where applicable, idempotent command IDs, credential revocation. Devices can retrieve only authorized files, not entire library. Protect children's data and saves. Document reverse proxy/TLS configuration. Telemetry disabled by default. SECURITY.md and synthetic test data.

Stable identities (never correlate jobs solely by title), idempotency, durable jobs surviving restarts, actionable failures, transactional success only after verification, bounded retries, concurrency protection, offline reconciliation and explicit protocol compatibility. API endpoints for auth, users, libraries, platforms, games, collections, devices, enrollment, heartbeat, manifests, file transfers, saves, requests, policies, jobs and diagnostics. Conditional requests and manifest versions; no mandatory broker.

## Roadmap and acceptance criteria

### M0 — Foundation

Public repo, README, license, CONTRIBUTING, code of conduct, SECURITY, architecture/ADRs, AGENTS.md, dev environment, CI, Docker build, issues/milestones. Evaluate AGPL-3.0 (preferred starting point), Apache-2.0 and MIT; document tradeoffs and choice, no CLA without approval. Check project overlap and name availability. Establish lint, format, types and tests.

### M1 — Working server and library

Single container, admin onboarding/auth, migrations, library config/scanning/mapping/hashing, library UI/search/collections, persistent jobs, dashboard. Reverse proxy support, configurable public URL and secure remote admin; no LAN assumptions. Fresh installation imports synthetic library, displays games, creates collections, survives restart, rescans without duplicates, preserves originals and requires no external services.

### M2 — Pairing and deployment

Versioned protocol, Go agent, simulator, KNULLI adapter, secure remote enrollment, heartbeat, desired manifests, scoped HTTPS polling/transfers, trusted endpoint failover, reconnect, resume, atomic installation, managed-only removal, sync status and frontend refresh. Test across isolated networks, offline reconnect, interrupted transfer, running-game safety and unmanaged-file preservation.

### M3 — Save protection, metadata and firmware

Remote versioned save backup, history UI, explicit restore, replacement device workflow, provider interface/local metadata, artwork deployment, firmware validation, bandwidth management and transfer prioritization. Verify interrupted upload cannot corrupt existing backups, restore works and metadata preserves user data.

### M4 — Household and discovery

Users/children, RBAC, device assignments, catalog providers, discovery, request approval, per-user collections and notifications, remote approvals. Test eligible requests, approval/decline, existing content deployment, deduplication and child API authorization.

### M5 — Parental enforcement

Ratings, allow/deny lists, playtime tracking, schedules, offline policies, temporary extensions, remote policy updates, acknowledged commands and parent dashboard. Verify real-device enforcement and document limitations before claiming support.

### M6 — Optional integrations

External library and fulfillment interfaces, selected integrations, webhooks, metadata providers and notifications based on demand.

### M7 — Broader devices and optional relay

Expand device adapters without sacrificing initial reliability. Design and implement optional self-hosted relay and direct/relay optimization; evaluate managed relay separately. Do not delay direct internet connectivity until relay exists.

First useful v0.1 target: single container, polished UI, existing library import, collections, KNULLI pairing, managed deployment/removal, artwork, save backup/restore and remote-capable transport. Mark physical-device support experimental until verified.

## Testing and engineering standards

Backend unit/API/auth/migration/job recovery/filesystem/concurrency tests; frontend component/accessibility/Playwright workflows; agent unit/protocol/simulated integration/interruption/offline/filesystem/save tests. Reproducible end-to-end environment with synthetic library, simulated devices, mock providers, admin/child accounts and generated saves. Test failures, not only happy paths. No personal infrastructure or copyrighted fixtures. Prefer maintainable technology, typed interfaces, small coherent commits, explicit module boundaries and minimal dependencies. Keep docs synchronized; never hide failing tests or mark placeholders complete.

## GitHub and execution

Create public repo with description/topics, main branch, Actions, dependency updates, issue/PR templates, milestones, useful labels (bug, enhancement, security, documentation, architecture, frontend, backend, device-agent, parental-controls, integration, good-first-issue, help-wanted), GHCR publishing and release automation as appropriate. Record persistent instructions in AGENTS.md.

Begin now:

1. Verify GitHub authentication, naming availability, relevant existing projects and contribution/licensing considerations.
2. Create repository and document architecture decisions, including universal connectivity and security threat model.
3. Create roadmap issues and milestones.
4. Initialize backend, frontend and test infrastructure.
5. Implement first complete vertical slice: one container, administrator creation, synthetic library scan, browser game view and collection creation.
6. Run tests, lint, type checks and production builds; commit and push working changes.
7. Continue with the next logical functionality as execution permits. Do not attempt all milestones simultaneously or stop at scaffolding.

When blocked, document the blocker, complete independent work and ask for input only when necessary. End each session with repository URL, commits/branches, implemented features, tests/results, UI verification where practical, limitations, architectural decisions, blockers and next issues. Do not claim work that has not been executed.

Success means a non-software-engineer can manage a retro gaming household without understanding the underlying services, and devices can synchronize securely away from home whenever a supported network path is available.
