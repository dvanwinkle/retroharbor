# Optional integrations

These adapters are off by default. They never initiate acquisition. Only enable them on a private, trusted HTTPS deployment. Keep raw tokens and webhook URLs out of source control, browser storage, command arguments and logs.

## External library and fulfillment

Provide separate random bearer credentials (at least 32 bytes each, encoded in hex) to trusted integrations. Only put their SHA-256 digests in the corresponding server environment variables. Hash the encoded string without a trailing newline. Restart with the digest unset to revoke. Use dedicated keys per capability.

An external manager such as RomM can share a read-only mount using the documented folder convention. With IMPORT_TOKEN_SHA256 configured, GET /api/v1/integrations/waiting returns distinct approved, unfulfilled catalog IDs and titles. The operator-selected service may place authorized files on its own writable side of the mount and POST /api/v1/integrations/rescan with an empty JSON body once per minute. The administrator reviews and links the resulting game. This key grants no assignment, approval, file retrieval or user access. Use the local JSON and PNG provider for metadata exchange. No vendor API or proprietary provider credentials are required.

## Want list

WANTS_TOKEN_SHA256 (RETROHARBOR_WANTS_TOKEN_SHA256 in the Swarm stack) enables GET /api/v1/integrations/wants with its own read-only bearer token, for example to show the list in a phone app. Each entry has the IGDB ID, name, release year, systems and state: waiting for a file, arrived in the library, or sent to a collection. Add ?state=waiting to get one state. It omits file names, collections and handhelds. The key cannot change the list or read anything else. Keep it in the phone's secure storage. Web pages on other sites cannot call it, because the server sends no CORS headers.

## Notifications

EVENT_TOKEN_SHA256 enables GET /api/v1/integrations/events?after=0 with a distinct read-only bearer token. Results contain ascending event IDs, categories and server timestamps, up to 100 per page. They omit names, content, paths, device IDs and error details. Treat the timing of household activity as private. Events include completed or failed scans, pending fulfillment, deployment success or failure and verified saves.

To forward one batch, configure SERVER_URL, EVENT_TOKEN and WEBHOOK_URL in a trusted runner's private environment. Invoke `python3 scripts/notify.py /private/directory/cursor` from the checkout with an existing private directory and a dedicated cursor per destination. Run only one worker per cursor. The destination must be an operator-controlled HTTPS endpoint. It receives only the event and its Idempotency-Key. Redirects fail closed. A non-success response leaves that event pending for the next invocation. Handle possible redelivery by event ID. This runner is optional and not part of the default container. Never accept webhook destinations from untrusted input.
