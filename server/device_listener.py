"""A LAN TLS listener that exposes only device routes (decision 028)."""

import asyncio
import contextlib
import socket
from collections.abc import Generator
from pathlib import Path
from typing import Any

import uvicorn

DEVICE_SCOPE = "retroharbor.device"


def gateway(app: Any) -> Any:
    """Pass device requests through, refuse everything a browser would send."""

    async def handle(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        path: str = scope["path"]
        names = {name.lower() for name, _ in scope["headers"]}
        if (path == "/health" or path.startswith("/api/v1/agent/")) and not names & {
            b"origin",
            b"cookie",
        }:
            await app({**scope, DEVICE_SCOPE: True}, receive, send)
            return
        await send(
            {
                "type": "http.response.start",
                "status": 404,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b'{"detail":"Not found"}'})

    return handle


class Listener(uvicorn.Server):
    # The main server owns process signals and stops this one during shutdown.
    @contextlib.contextmanager
    def capture_signals(self) -> Generator[None]:
        yield


async def start(
    app: Any, port: int, key: Path, cert: Path
) -> tuple[Listener, asyncio.Task[None]]:
    # Bind here so a busy port fails startup with a clear error.
    if socket.has_dualstack_ipv6():
        sock = socket.create_server(
            ("", port), family=socket.AF_INET6, dualstack_ipv6=True
        )
    else:
        sock = socket.create_server(("", port))
    server = Listener(
        uvicorn.Config(
            gateway(app),
            lifespan="off",
            ssl_keyfile=str(key),
            ssl_certfile=str(cert),
            access_log=False,
            proxy_headers=False,
            # Leave logging as the main server configured it.
            log_config=None,
        )
    )
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            task.result()
            raise RuntimeError("The device listener stopped during startup")
        await asyncio.sleep(0.01)
    return server, task
