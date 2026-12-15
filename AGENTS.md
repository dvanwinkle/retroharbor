# RetroHarbor engineering contract

Read docs/PRODUCT_BRIEF.md for scope and milestone acceptance and docs/HANDOFF.md for current status. RetroNest was the original name. Keep the supplied brief intact. Update decisions, README, tests and GitHub issues alongside behavior. Ship small working increments on main. Never claim untested hardware, connectivity or child protections.

* Keep one offline-capable server container with SQLite WAL, migrations and durable work. Maintain clear server, web, agent and protocol boundaries. Version API and protocol changes. Document deviations in ADRs.
* Use stable IDs, verified hashes, transactional updates, bounded retries and explicit failures. Never delete originals, unmanaged files, save versions or user metadata automatically. Validate paths without following links. Require explicit, audited destructive actions.
* Enforce authorization server-side. Protect sessions, secrets, saves and children. No telemetry by default. Only synthetic fixtures. Never disclose personal details, internal networks or credentials, modify production infrastructure or distribute proprietary content.
* Devices initiate outbound authenticated HTTPS. Verify identity across endpoints, support offline recovery and require acknowledgements before reporting application. No arbitrary shell (except one-time SSH provisioning started by the administrator, per decision 028) and no mandatory cloud, VPN, provider or broker.
* Follow CONTRIBUTING.md. Exercise failure paths and UI on mobile and desktop. Keep GitHub acceptance criteria honest. No CLA or license changes without owner approval.
