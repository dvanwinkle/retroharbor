"""Send one batch from a trusted HTTPS origin to a fixed operator-selected webhook."""

import json
import os
import sys
from http.client import HTTPSConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def exchange(
    url: str, method: str, headers: dict[str, str], body: bytes | None = None
) -> bytes:
    target = urlsplit(url)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.username is not None
        or target.fragment
    ):
        raise ValueError("HTTPS URL required")
    conn = HTTPSConnection(target.hostname, target.port, timeout=10)
    try:
        path = target.path or "/"
        if target.query:
            path += "?" + target.query
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"HTTP {response.status}")
        return response.read(65536)
    finally:
        conn.close()


def deliver(state: Path, server: str, token: str, destination: str) -> int:
    cursor = int(state.read_text()) if state.exists() else 0
    source = urlsplit(server)
    if source.path not in ("", "/") or source.query:
        raise ValueError("Expected an origin")
    batch: list[dict[str, Any]] = json.loads(
        exchange(
            server.rstrip("/") + "/api/v1/integrations/events?after=" + str(cursor),
            "GET",
            {"Authorization": "Bearer " + token},
        )
    )
    for entry in batch:
        event = {k: entry[k] for k in ("id", "kind", "created")}
        if not isinstance(event["id"], int) or event["id"] <= cursor:
            raise ValueError("Unexpected event order")
        exchange(
            destination,
            "POST",
            {"Content-Type": "application/json", "Idempotency-Key": str(event["id"])},
            json.dumps(event).encode(),
        )
        cursor = event["id"]
        tmp = state.with_suffix(".pending")
        tmp.write_text(str(cursor))
        tmp.replace(state)
    return len(batch)


if __name__ == "__main__":
    try:
        print(
            deliver(
                Path(sys.argv[1]),
                os.environ["SERVER_URL"],
                os.environ["EVENT_TOKEN"],
                os.environ["WEBHOOK_URL"],
            )
        )
    except Exception as exc:
        print(
            "Delivery failed. Check credentials, destination and cursor.",
            type(exc).__name__,
            file=sys.stderr,
        )
        sys.exit(1)
