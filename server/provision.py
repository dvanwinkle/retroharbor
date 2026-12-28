"""Set up a KNULLI handheld over one SSH session (decision 028).

The administrator starts a job with the handheld's address. The server runs
a fixed sequence and accepts no free-form commands: upload the agent and
installer, probe the device, run the installer with a fresh pairing code on
stdin, record the SSH host key and disconnect. Passwords stay in memory for
the session only. Every step is audited.
"""

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import shlex
import socket
import warnings
from contextlib import suppress
from pathlib import Path
from threading import Lock, Thread
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine

warnings.filterwarnings("ignore", message="DSA is deprecated")
import asyncssh  # noqa: E402

STEPS = [
    "connect",
    "upload",
    "probe",
    "check",
    "install",
    "storage",
    "pairing",
    "agent",
]
REMOTE = "/userdata/system/retroharbor"
SSH_PORT = 22
# KNULLI ships this published root password. It is tried first and never stored.
DEFAULT_PASSWORD = "linux"
# A handheld that leaves the network never closes the connection. It is given up
# after this many unanswered checks, about a minute. SSH answers them on its own,
# so a slow step that prints nothing is not cut off.
KEEPALIVE_SECONDS = 15.0
KEEPALIVE_MISSES = 3
# Ends a setup that is stuck on a handheld that still answers.
SETUP_SECONDS = 30 * 60.0
LOST = (
    "The connection to the handheld was lost. Make sure it is awake and on the "
    "network, then set it up again."
)
OVERDUE = "The handheld took too long. Restart it, then set it up again."
DEVICE_ID = re.compile(r"[0-9a-f]{32}")
# Why the handheld's menu is not ready, keyed by the agent probe's Frontend.
FRONTEND_PROBLEMS = {
    "busy-or-unknown": "Close any running game and return to the menu.",
    "unreachable": "The handheld's menu is not responding. Wait until it has "
    "finished starting, then try again.",
    None: "The handheld's menu gave an answer RetroHarbor does not recognise. "
    "Check that KNULLI is up to date.",
}
HOSTNAME = re.compile(r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.?)+")


class Start(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    address: str = Field(min_length=1, max_length=253)
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")
    password: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("address")
    @classmethod
    def plain_address(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError:
            if not HOSTNAME.fullmatch(value):
                raise ValueError("Enter an IP address or hostname") from None
        return value


class Failed(Exception):
    def __init__(self, step: str, reason: str, state: str = "failed") -> None:
        super().__init__(reason)
        self.step, self.reason, self.state = step, reason, state


log = logging.getLogger(__name__)


def unreachable(error: BaseException, address: str) -> str:
    """Say why the SSH connection failed, so the fix is clear."""
    if isinstance(error, ConnectionRefusedError):
        return (
            "The handheld refused the connection. Turn on SSH in its network settings."
        )
    if isinstance(error, socket.gaierror):
        return f"No device called {address} was found. Use the IP address the handheld shows."
    if isinstance(error, asyncssh.Error):
        return f"The handheld's SSH ended the connection: {error.reason}"
    return (
        f"This server cannot reach {address}. If it runs in Docker or on another "
        "network, check that it can reach the handheld's network."
    )


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def device_origin(sockname: tuple[Any, ...], port: int) -> str:
    """The server address as the handheld sees it on this connection."""
    host = sockname[0]
    if ipaddress.ip_address(host).version == 6:
        host = f"[{host}]"
    return f"https://{host}:{port}"


class Job:
    def __init__(
        self,
        db: Engine,
        key: str,
        form: Start,
        files: Path,
        fingerprint: str,
        port: int,
        origin: str | None,
    ) -> None:
        self.db, self.key, self.form, self.files = db, key, form, files
        self.fingerprint, self.port, self.origin = fingerprint, port, origin
        self.steps = [{"name": s, "state": "pending", "detail": ""} for s in STEPS]
        self.device = ""
        self.overdue = False

    def current(self) -> str:
        """The step in progress. The installer only reports finished steps."""
        for state in ("running", "pending"):
            for entry in self.steps:
                if entry["state"] == state:
                    return entry["name"]
        return STEPS[-1]

    def mark(self, step: str, state: str, detail: str = "") -> None:
        for entry in self.steps:
            if entry["name"] == step:
                entry.update(state=state, detail=detail)
        with self.db.begin() as c:
            c.exec_driver_sql(
                "update provisioning set steps=? where id=?",
                (json.dumps(self.steps), self.key),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"provision {self.key} {step} {state}",),
            )

    def finish(self, state: str, **fields: str) -> None:
        with self.db.begin() as c:
            c.exec_driver_sql(
                "update provisioning set state=?,host_key=coalesce(?,host_key),device=coalesce(?,device) where id=?",
                (state, fields.get("host_key"), fields.get("device"), self.key),
            )

    def run(self) -> None:
        try:
            asyncio.run(self.session())
        except Failed as failure:
            self.mark(failure.step, "failed", failure.reason)
            self.finish(failure.state)
        except Exception:
            self.mark(
                self.current(),
                "failed",
                "Unexpected error. Check the handheld and retry.",
            )
            self.finish("failed")

    async def session(self) -> None:
        self.mark("connect", "running")
        password = self.form.password or DEFAULT_PASSWORD
        # asyncssh reads the local username even when one is given, and a
        # container user with no account name has none.
        os.environ.setdefault("USER", "retroharbor")
        try:
            conn = await asyncssh.connect(
                self.form.address,
                port=SSH_PORT,
                username="root",
                password=password,
                known_hosts=None,
                client_keys=None,
                agent_path=None,
                config=[],
                preferred_auth="password,keyboard-interactive",
                connect_timeout=10,
                keepalive_interval=KEEPALIVE_SECONDS,
                keepalive_count_max=KEEPALIVE_MISSES,
            )
        except asyncssh.PermissionDenied:
            raise Failed(
                "connect",
                "The handheld refused the login. Enter its root password.",
                "needs-password",
            ) from None
        except (OSError, asyncssh.Error) as error:
            log.warning("SSH to %s failed: %r", self.form.address, error)
            raise Failed("connect", unreachable(error, self.form.address)) from None
        async with conn:
            host_key = conn.get_server_host_key()
            fingerprint = host_key.get_fingerprint() if host_key else ""
            self.finish("running", host_key=fingerprint)
            self.mark("connect", "ok", fingerprint)

            def expire() -> None:
                self.overdue = True
                conn.abort()  # Ends every wait on this connection.

            limit = asyncio.get_running_loop().call_later(SETUP_SECONDS, expire)
            try:
                await self.install(conn)
            except TimeoutError:
                raise Failed(self.current(), OVERDUE) from None
            except (OSError, asyncssh.Error) as error:
                if not conn.is_closed():
                    raise
                log.warning("SSH to %s was lost: %r", self.form.address, error)
                reason = OVERDUE if self.overdue else LOST
                raise Failed(self.current(), reason) from None
            finally:
                limit.cancel()

    def check_connected(self, conn: Any) -> None:
        """Tell a lost connection from a command that failed."""
        if conn.is_closed():
            raise asyncssh.ConnectionLost("Connection lost")

    async def command(self, conn: Any, step: str, line: str, stdin: str = "") -> str:
        result = await conn.run(line, input=stdin, check=False, timeout=600)
        if result.exit_status != 0:
            self.check_connected(conn)
            raise Failed(step, "The handheld could not complete this step.")
        return str(result.stdout)

    async def install(self, conn: Any) -> None:
        agent = self.files / "retroharbor-linux-arm64"
        installer = self.files / "install.sh"
        self.mark("upload", "running")
        await self.command(conn, "upload", f"mkdir -p {REMOTE} && chmod 700 {REMOTE}")
        async with conn.start_sftp_client() as sftp:
            await sftp.put(str(agent), f"{REMOTE}/.incoming-agent")
            await sftp.put(str(installer), f"{REMOTE}/install.sh")
        sums = await self.command(
            conn, "upload", f"cd {REMOTE} && sha256sum .incoming-agent install.sh"
        )
        expected = {file_sha(agent), file_sha(installer)}
        if {line.split()[0] for line in sums.splitlines() if line.strip()} != expected:
            raise Failed("upload", "The upload was corrupted. Retry.")
        self.mark("upload", "ok")

        self.mark("probe", "running")
        report = await self.command(
            conn,
            "probe",
            f"chmod 700 {REMOTE}/.incoming-agent && {REMOTE}/.incoming-agent -probe",
        )
        try:
            probe = json.loads(report)
        except ValueError:
            raise Failed(
                "probe", "The handheld returned an unreadable report."
            ) from None
        if probe.get("OS") != "linux" or probe.get("Architecture") != "arm64":
            raise Failed(
                "probe", "This handheld is not a supported ARM64 Linux device."
            )
        if not probe.get("ROMDirectory"):
            raise Failed("probe", "No KNULLI ROM folder found.")
        frontend = probe.get("Frontend")
        if frontend != "idle":
            raise Failed(
                "probe", FRONTEND_PROBLEMS.get(frontend, FRONTEND_PROBLEMS[None])
            )
        origin = self.origin or device_origin(
            conn.get_extra_info("sockname"), self.port
        )
        # Nothing is installed until the handheld can reach the device port:
        # a wrong DEVICE_URL or a firewall would otherwise fail at pairing.
        health = shlex.quote(origin + "/health")
        reply = await conn.run(
            f"curl -sk --max-time 5 -o /dev/null -w '%{{http_code}}' {health}",
            check=False,
            timeout=30,
        )
        if str(reply.stdout).strip() != "200":
            self.check_connected(conn)
            raise Failed(
                "probe",
                f"The handheld cannot reach this server at {origin}. Make sure "
                f"port {urlsplit(origin).port} is open to the handheld's network, "
                "or set DEVICE_URL to the address handhelds should use.",
            )
        self.mark("probe", "ok")

        code = secrets.token_hex(6)
        with self.db.begin() as c:
            c.exec_driver_sql("delete from pairing")
            c.exec_driver_sql(
                "insert into pairing values(?,unixepoch()+300)", (digest(code),)
            )
        cleanup = f"rm -f {REMOTE}/install.sh"
        try:
            state = await self.run_installer(conn, origin, code)
            if state == "revoked":
                # The handheld still holds a revoked pairing: pair it afresh,
                # which the administrator approves like any new device.
                self.mark("pairing", "running", "Pairing again after a revoke")
                state = await self.run_installer(conn, origin, code, fresh=True)
        except Exception:
            # Keep the first reason: this fails too on a lost connection.
            with suppress(Exception):
                await self.command(conn, "agent", cleanup)
            raise
        await self.command(conn, "agent", cleanup)
        if state is None or state == "revoked":
            raise Failed("pairing", "The handheld did not report a usable device.")
        self.finish("done", device=self.device)

    async def run_installer(
        self, conn: Any, origin: str, code: str, fresh: bool = False
    ) -> str | None:
        """Run the installer and return the state of the device it reports."""
        args = ["sh", f"{REMOTE}/install.sh", origin, self.fingerprint, self.form.name]
        process = await conn.create_process(
            " ".join(shlex.quote(a) for a in args + (["fresh"] if fresh else []))
        )
        process.stdin.write(code + "\n")
        process.stdin.write_eof()
        self.device = ""
        async for raw in process.stdout:
            parts = raw.rstrip("\n").split(" ", 3)
            if (
                len(parts) == 2
                and parts[0] == "DEVICE"
                and DEVICE_ID.fullmatch(parts[1])
            ):
                self.device = parts[1]
            if len(parts) >= 3 and parts[0] == "STEP" and parts[1] in STEPS:
                detail = parts[3] if len(parts) > 3 else ""
                if parts[2] == "ok":
                    self.mark(parts[1], "ok", detail)
                else:
                    raise Failed(parts[1], detail or "The installer stopped.")
        await process.wait(check=False)
        if any(s["state"] != "ok" for s in self.steps):
            self.check_connected(conn)
            raise Failed("agent", "The installer stopped without finishing.")
        with self.db.connect() as c:
            state: str | None = c.exec_driver_sql(
                "select state from devices where id=?", (self.device,)
            ).scalar()
        return state


def register(
    admin: APIRouter,
    db: Engine,
    files: Path,
    port: int | None,
    origin: str | None,
    identity: dict[str, str],
) -> None:
    busy = Lock()

    @admin.post("/devices/provision", status_code=202)
    def start(form: Start) -> dict[str, str]:
        if not port:
            raise HTTPException(
                409, "Turn on the device port before setting up handhelds."
            )
        if not all(
            (files / f).is_file() for f in ("retroharbor-linux-arm64", "install.sh")
        ):
            raise HTTPException(409, "Agent files are missing from this server.")
        if not busy.acquire(blocking=False):
            raise HTTPException(409, "Another handheld is being set up.")
        key = secrets.token_hex(16)
        try:
            with db.begin() as c:
                c.exec_driver_sql(
                    "insert into provisioning(id,address,name,state) values(?,?,?,'running')",
                    (key, form.address, form.name),
                )
                c.exec_driver_sql(
                    "insert into audit(event) values(?)", (f"provision {key} started",)
                )
            job = Job(db, key, form, files, identity["fingerprint"], port, origin)
        except BaseException:
            busy.release()
            raise

        def work() -> None:
            try:
                job.run()
            finally:
                busy.release()

        Thread(target=work, daemon=True).start()
        return {"id": key}

    @admin.get("/devices/provision/{key}")
    def status(key: str) -> dict[str, Any]:
        with db.connect() as c:
            row = c.exec_driver_sql(
                "select state,steps,host_key,device from provisioning where id=?",
                (key,),
            ).first()
            approved = (
                row
                and c.exec_driver_sql(
                    "select state from devices where id=?", (row.device,)
                ).scalar()
            )
        if not row:
            raise HTTPException(404, "Unknown setup")
        return {
            "state": row.state,
            "steps": json.loads(row.steps),
            "host_key": row.host_key,
            "device": row.device,
            "approved": approved == "approved",
        }


def recover(c: Any) -> None:
    c.exec_driver_sql("update provisioning set state='failed' where state='running'")
