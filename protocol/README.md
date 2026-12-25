# Compatibility

Browser routes use /api/v1. Keep additive fields optional. Breaking changes require a new major prefix. Future agents must negotiate a shared protocol major before accepting work and reject unsupported required capabilities. Never execute unknown commands.

## Agent v1

All paths are below /api/v1/agent. Send JSON without browser cookies or Origin. Verify TLS and the dedicated SPKI pin before sending any secrets. The operator supplies a comma-separated preference list of HTTPS origins sharing the same trusted proxy key. Each route must preserve or canonicalize the Host to PUBLIC_URL at a trusted proxy. The same canonical origin with split DNS is simplest. The client checks preferred endpoints on every request and rejects redirects.

* POST enroll takes name, code and a device-generated 256-bit random token in lowercase hex. The server stores a digest and returns id. Subsequent requests require Authorization Bearer with this token. Only heartbeat is available until approval. POST rotate replaces the token. The agent journals the candidate before rotation so an interrupted response is recoverable.
* POST heartbeat accepts version and free bytes, returning id, state, revision and applied. The browser considers a device offline after 90 seconds.
* GET manifest supports If-None-Match and returns revision and files. Each file carries an opaque id, relative path, game, size and SHA-256. GET files/{id} requires current assignment and supports a single byte range with explicit start. Reassignment invalidates prior file IDs. Hash verification is mandatory.
* POST report takes revision and status (downloading, deferred, failed or applied). Only the current revision can transition. Duplicate acknowledgements are harmless. The simulator reports applied after verified installation and frontend refresh. For a nonempty assignment the KNULLI and Batocera agents also wait for an index match per game. Deferred can indicate a busy frontend or incomplete indexing. Commands never contain shell code.
* GET policy?zone=1 returns revision, issued, expires, rules, extension and games for the device's player. Revision 0 means nothing new. In rules, start, school and weekend are hours in zone, an IANA time zone name, and a missing zone means UTC. The zone=1 flag says that the agent understands zones. Without it, rules in any zone but UTC come back as revision 0, so an older agent does not read local hours as UTC. An agent that cannot load the zone must allow no play. Budgets and usage days stay in UTC.
* POST policy/ack takes the revision and the seconds played per UTC day.

### Versioned saves

POST saves/{game}/{request}?name=... sends up to 16 MiB of raw content with X-Content-SHA256 and a persistent random request ID. Retries must use the same bytes and ID. The server verifies authorization and digest before committing. GET restores lists explicitly queued copies for that device, GET restores/{id} returns verified bytes and POST restores/{id}/ack records a confirmed copy. Confirmation requires a current game assignment and matching player on both devices. Repeated acknowledgements are safe while eligible. Original bytes stay immutable under the initial single administrator account.
