# Security

Report vulnerabilities privately through [GitHub private reporting](https://github.com/dvanwinkle/retroharbor/security/advisories/new). If unavailable, request a private contact in an issue without disclosing details. Include version, synthetic steps and impact. Never include session cookies, private paths, save files or household data.

Only main receives fixes during development. Keep the preview on loopback. Finish onboarding before connecting any proxy. Do not expose plain HTTP or trust forwarded headers from clients. Keep the library read-only and application data private. That includes `upgrade-backups` in the state volume: each copy there holds password hashes, sessions and saves. See docs/DECISIONS.md for boundaries and remaining risks.
