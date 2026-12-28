import asyncio
import hashlib
import http.client
import json
import pwd
import shlex
import socket
import sqlite3
import ssl
import threading
import time
import urllib.request
import warnings

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from server import provision
from server.main import create
from tests.conftest import free_port

warnings.filterwarnings("ignore", message="DSA is deprecated")
import asyncssh  # noqa: E402

URL = "http://localhost:8000"
AUTH = {"name": "player", "password": "synthetic test password"}
REMOTE = "/userdata/system/retroharbor"
DEVICE_PASSWORD = "synthetic-handheld-secret"


class Handheld:
    """A fake KNULLI handheld reachable over real SSH and SFTP."""

    def __init__(self, root, password):
        self.root, self.password = root, password
        self.probe = {
            "OS": "linux",
            "Architecture": "arm64",
            "ROMDirectory": True,
            "Frontend": "idle",
        }
        self.fail_at = None
        self.firewalled = False
        self.silent_at, self.silent = None, False
        self.slow_storage = 0
        self.commands, self.installs, self.paired = [], [], {}
        self.loop = asyncio.new_event_loop()
        self.port = 0
        ready = threading.Event()
        threading.Thread(target=self.serve, args=(ready,), daemon=True).start()
        ready.wait(10)

    def serve(self, ready):
        asyncio.set_event_loop(self.loop)
        handheld = self
        ssh_port = 0

        class Server(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, username, password):
                return username == "root" and password == handheld.password

        class Files(asyncssh.SFTPServer):
            def write(self, file_obj, offset, data):
                handheld.reach("sftp")
                return super().write(file_obj, offset, data)

        async def pump(reader, writer):
            try:
                while data := await reader.read(65536):
                    if not handheld.silent:
                        writer.write(data)
            except ConnectionError:
                pass
            writer.close()

        async def relay(reader, writer):
            """Carry the connection, or swallow it without closing it."""
            inner, outer = await asyncio.open_connection("127.0.0.1", ssh_port)
            await asyncio.gather(pump(reader, outer), pump(inner, writer))

        async def start():
            nonlocal ssh_port
            server = await asyncssh.create_server(
                Server,
                "127.0.0.1",
                0,
                server_host_keys=[asyncssh.generate_private_key("ssh-ed25519")],
                sftp_factory=lambda chan: Files(chan, chroot=str(self.root)),
                process_factory=self.handle,
                gss_host=None,  # Skip a slow local hostname lookup.
            )
            ssh_port = server.get_port()
            front = await asyncio.start_server(relay, "127.0.0.1", 0)
            self.port = front.sockets[0].getsockname()[1]
            ready.set()

        self.loop.run_until_complete(start())
        self.loop.run_forever()

    def reach(self, point):
        """Drop off the network at the chosen point of the setup."""
        if self.silent_at and self.silent_at in point:
            self.silent = True

    async def reach_after_output(self, point):
        if self.silent_at == point:
            await asyncio.sleep(0.2)  # Let earlier output arrive first.
            self.reach(point)

    def local(self, path):
        return self.root / path.lstrip("/")

    async def handle(self, process):
        command = process.command
        self.commands.append(command)
        if "install.sh http" not in command:
            self.reach(command)
        status = 0
        if command == f"mkdir -p {REMOTE} && chmod 700 {REMOTE}":
            self.local(REMOTE).mkdir(parents=True, exist_ok=True)
        elif command == f"cd {REMOTE} && sha256sum .incoming-agent install.sh":
            for name in (".incoming-agent", "install.sh"):
                data = self.local(f"{REMOTE}/{name}").read_bytes()
                process.stdout.write(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
        elif command.startswith(
            "curl -sk --max-time 5 -o /dev/null -w '%{http_code}' "
        ):
            code = await asyncio.to_thread(self.fetch, shlex.split(command)[-1])
            process.stdout.write(code)
            status = 0 if code != "000" else 7
        elif command.endswith("/.incoming-agent -probe"):
            process.stdout.write(json.dumps(self.probe) + "\n")
        elif command.startswith(f"sh {REMOTE}/install.sh "):
            status = await self.install(process, shlex.split(command)[2:])
        elif command == f"rm -f {REMOTE}/install.sh":
            self.local(f"{REMOTE}/install.sh").unlink(missing_ok=True)
        else:
            status = 127
        process.exit(status)

    def fetch(self, url):
        """Answer like curl -w '%{http_code}', reaching the real server."""
        if self.firewalled:
            return "000"
        insecure = ssl.create_default_context()
        insecure.check_hostname, insecure.verify_mode = False, ssl.CERT_NONE
        try:
            with urllib.request.urlopen(url, context=insecure, timeout=5) as reply:
                return str(reply.status)
        except OSError:
            return "000"

    async def install(self, process, args):
        server, pin, name, *rest = args
        code = (await process.stdin.readline()).strip()
        self.installs.append({"server": server, "pin": pin, "name": name})
        paired = None if rest == ["fresh"] else self.paired.get(pin)
        for step in ("check", "install", "storage"):
            if step == "storage":
                await self.reach_after_output("installer output")
                await asyncio.sleep(self.slow_storage)
            if self.fail_at == step:
                process.stdout.write(
                    f"STEP {step} fail Could not mount the state image\n"
                )
                return 1
            process.stdout.write(f"STEP {step} ok \n")
        device = paired or await asyncio.to_thread(enroll, server, pin, name, code)
        self.paired[pin] = device
        detail = "Already paired" if paired else ""
        process.stdout.write(f"STEP pairing ok {detail}\nDEVICE {device}\n")
        process.stdout.write("STEP agent ok \n")
        self.installs[-1]["device"] = device
        await self.reach_after_output("installer exit")
        return 0

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


def enroll(server, pin, name, code):
    """Enroll as the real agent would: over the LAN listener, trusting the pin."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    host, port = server.removeprefix("https://").rsplit(":", 1)
    conn = http.client.HTTPSConnection(host, int(port), context=context, timeout=5)
    try:
        conn.connect()
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        spki = (
            x509.load_der_x509_certificate(conn.sock.getpeercert(binary_form=True))
            .public_key()
            .public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
        )
        assert hashlib.sha256(spki).hexdigest() == pin, "pin must match the server"
        key = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
        body = json.dumps({"name": name, "code": code, "key": key})
        conn.request(
            "POST",
            "/api/v1/agent/enroll",
            body=body,
            headers={"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        assert response.status == 200, response.read()
        return json.loads(response.read())["id"]
    finally:
        conn.close()


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("DEVICE_URL", raising=False)
    (tmp_path / "roms").mkdir()
    files = tmp_path / "device-files"
    files.mkdir()
    (files / "retroharbor-linux-arm64").write_bytes(b"synthetic agent binary")
    (files / "install.sh").write_text("#!/bin/sh\n")
    monkeypatch.setenv("DEVICE_FILES", str(files))
    monkeypatch.setenv("DEVICE_PORT", str(free_port()))
    device_root = tmp_path / "handheld"
    device_root.mkdir()
    handheld = Handheld(device_root, DEVICE_PASSWORD)
    monkeypatch.setattr(provision, "SSH_PORT", handheld.port)
    client = TestClient(
        create(), base_url=URL, headers={"Origin": URL, "X-Requested-With": "web"}
    )
    with client as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        yield c, handheld, tmp_path
    handheld.close()


def wait(c, key):
    for _ in range(200):
        job = c.get(f"/api/v1/devices/provision/{key}").json()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("setup did not finish")


def start(c, **form):
    response = c.post(
        "/api/v1/devices/provision",
        json={"address": "127.0.0.1", "name": "Living Room", **form},
    )
    assert response.status_code == 202, response.json()
    return wait(c, response.json()["id"])


def test_sets_up_a_handheld(setup):
    c, handheld, tmp_path = setup
    job = start(c, password=DEVICE_PASSWORD)
    assert job["state"] == "done", job
    assert [s["state"] for s in job["steps"]] == ["ok"] * len(provision.STEPS)
    assert job["host_key"].startswith("SHA256:")
    install = handheld.installs[0]
    identity = c.get("/api/v1/identity").json()
    assert install["server"] == f"https://127.0.0.1:{identity['port']}"
    checked = [cmd for cmd in handheld.commands if cmd.startswith("curl ")]
    assert checked and checked[0].endswith(f"{install['server']}/health")
    assert install["pin"] == identity["fingerprint"]
    assert job["device"] == install["device"]
    pending = [d for d in c.get("/api/v1/devices").json() if d["id"] == job["device"]]
    assert pending[0]["state"] == "pending", "the administrator still approves"
    uploaded = tmp_path / "handheld" / REMOTE.lstrip("/") / ".incoming-agent"
    assert uploaded.read_bytes() == b"synthetic agent binary"
    assert not (uploaded.parent / "install.sh").exists(), "installer cleaned up"
    with sqlite3.connect(tmp_path / "data" / "app.db") as db:
        dump = "\n".join(db.iterdump())
    assert DEVICE_PASSWORD not in dump, "passwords are never stored"
    assert dump.count("provision ") >= len(provision.STEPS), "each step audited"
    assert all(DEVICE_PASSWORD not in command for command in handheld.commands)
    assert job["approved"] is False


def test_sets_up_as_a_container_user_with_no_name(setup, monkeypatch):
    c, _, _ = setup
    for name in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.delenv(name, raising=False)

    def nameless(uid):
        raise KeyError(uid)

    monkeypatch.setattr(pwd, "getpwuid", nameless)
    assert start(c, password=DEVICE_PASSWORD)["state"] == "done"


def test_setting_up_again_finds_the_same_device(setup):
    c, handheld, _ = setup
    first = start(c, password=DEVICE_PASSWORD)
    c.post(f"/api/v1/devices/{first['device']}/access/approve", json={})
    again = start(c, password=DEVICE_PASSWORD)
    assert again["state"] == "done", again
    assert again["steps"][6]["detail"] == "Already paired"
    assert (again["device"], again["approved"]) == (first["device"], True)
    c.post(f"/api/v1/devices/{first['device']}/access/revoke", json={})
    runs = len(handheld.installs)
    again = start(c, password=DEVICE_PASSWORD)
    assert again["state"] == "done", again
    assert len(handheld.installs) == runs + 2, "the installer ran again, fresh"
    assert again["device"] != first["device"] and again["approved"] is False
    devices = {d["id"]: d["state"] for d in c.get("/api/v1/devices").json()}
    assert devices[again["device"]] == "pending", "the administrator approves again"
    assert devices[first["device"]] == "revoked"


def test_asks_for_a_password_when_the_default_fails(setup):
    c, handheld, _ = setup
    job = start(c)
    assert job["state"] == "needs-password"
    assert job["steps"][0]["state"] == "failed"
    assert not handheld.commands
    assert start(c, password=DEVICE_PASSWORD)["state"] == "done"


def test_stops_before_installing_when_a_game_is_running(setup):
    c, handheld, _ = setup
    handheld.probe["Frontend"] = "busy-or-unknown"
    job = start(c, password=DEVICE_PASSWORD)
    probe = job["steps"][2]
    assert (job["state"], probe["state"]) == ("failed", "failed")
    assert "running game" in probe["detail"]
    assert not handheld.installs


@pytest.mark.parametrize(
    "frontend, reason",
    [("unreachable", "not responding"), ("unrecognized", "does not recognise")],
)
def test_names_why_the_menu_is_not_ready(setup, frontend, reason):
    c, handheld, _ = setup
    handheld.probe["Frontend"] = frontend
    job = start(c, password=DEVICE_PASSWORD)
    assert reason in job["steps"][2]["detail"]
    assert not handheld.installs


def test_stops_when_the_handheld_cannot_reach_the_server(setup):
    c, handheld, _ = setup
    handheld.firewalled = True
    job = start(c, password=DEVICE_PASSWORD)
    probe = job["steps"][2]
    assert (job["state"], probe["state"]) == ("failed", "failed")
    port = c.get("/api/v1/identity").json()["port"]
    assert f"cannot reach this server at https://127.0.0.1:{port}" in probe["detail"]
    assert not handheld.installs, "nothing installed"


def test_reports_where_the_installer_stopped(setup):
    c, handheld, _ = setup
    handheld.fail_at = "storage"
    job = start(c, password=DEVICE_PASSWORD)
    storage = next(s for s in job["steps"] if s["name"] == "storage")
    assert job["state"] == "failed"
    assert storage == {
        "name": "storage",
        "state": "failed",
        "detail": "Could not mount the state image",
    }
    assert not c.get("/api/v1/devices").json()


@pytest.fixture
def impatient(monkeypatch):
    monkeypatch.setattr(provision, "KEEPALIVE_SECONDS", 0.2)


@pytest.mark.parametrize(
    ("point", "step"),
    [
        ("mkdir", "upload"),
        ("sftp", "upload"),
        ("sha256sum", "upload"),
        ("-probe", "probe"),
        ("curl", "probe"),
        ("installer output", "storage"),
        ("installer exit", "agent"),
        ("rm -f", "agent"),
    ],
)
def test_ends_when_the_handheld_goes_silent(setup, impatient, point, step):
    c, handheld, _ = setup
    handheld.silent_at = point
    job = start(c, password=DEVICE_PASSWORD)
    assert handheld.silent, "the connection went silent without closing"
    assert job["state"] == "failed"
    failed = [(s["name"], s["detail"]) for s in job["steps"] if s["state"] == "failed"]
    assert failed == [(step, provision.LOST)]
    handheld.silent_at, handheld.silent = None, False
    assert start(c, password=DEVICE_PASSWORD)["state"] == "done", "can start again"


def test_keeps_the_first_reason_when_cleanup_goes_silent(setup, impatient):
    c, handheld, _ = setup
    handheld.fail_at, handheld.silent_at = "storage", "rm -f"
    job = start(c, password=DEVICE_PASSWORD)
    failed = [(s["name"], s["detail"]) for s in job["steps"] if s["state"] == "failed"]
    assert handheld.silent
    assert failed == [("storage", "Could not mount the state image")]


def test_waits_for_a_slow_handheld_that_still_answers(setup, impatient):
    c, handheld, _ = setup
    handheld.slow_storage = 2  # Well past the silence that ends a setup.
    assert start(c, password=DEVICE_PASSWORD)["state"] == "done"


def test_ends_a_setup_that_never_finishes(setup, impatient, monkeypatch):
    c, handheld, _ = setup
    monkeypatch.setattr(provision, "SETUP_SECONDS", 1.5)
    handheld.slow_storage = 60
    job = start(c, password=DEVICE_PASSWORD)
    storage = next(s for s in job["steps"] if s["name"] == "storage")
    assert (job["state"], storage["state"]) == ("failed", "failed")
    assert storage["detail"] == provision.OVERDUE
    handheld.slow_storage = 0
    monkeypatch.setattr(provision, "SETUP_SECONDS", 60)
    assert start(c, password=DEVICE_PASSWORD)["state"] == "done"


def test_checks_inputs_and_prerequisites(setup, monkeypatch):
    c, _, tmp_path = setup
    for form in (
        {"address": "127.0.0.1; reboot", "name": "Pocket"},
        {"address": "127.0.0.1", "name": "Pocket'; reboot"},
        {"address": "", "name": "Pocket"},
    ):
        assert c.post("/api/v1/devices/provision", json=form).status_code == 422
    monkeypatch.setattr(provision, "SSH_PORT", free_port())
    unreachable = start(c, password=DEVICE_PASSWORD)
    assert unreachable["state"] == "failed"
    assert "Turn on SSH" in unreachable["steps"][0]["detail"]
    (tmp_path / "device-files" / "install.sh").unlink()
    missing = c.post(
        "/api/v1/devices/provision", json={"address": "127.0.0.1", "name": "Pocket"}
    )
    assert missing.status_code == 409


def test_requires_the_device_port(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("DEVICE_PORT", raising=False)
    (tmp_path / "roms").mkdir()
    with TestClient(
        create(), base_url=URL, headers={"Origin": URL, "X-Requested-With": "web"}
    ) as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        response = c.post(
            "/api/v1/devices/provision",
            json={"address": "127.0.0.1", "name": "Pocket"},
        )
        assert response.status_code == 409
        assert c.get("/api/v1/devices/provision/unknown").status_code == 404


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (ConnectionRefusedError(), "Turn on SSH"),
        (TimeoutError(), "cannot reach 192.0.2.20"),
        (OSError(65, "No route to host"), "cannot reach 192.0.2.20"),
        (socket.gaierror(), "No device called 192.0.2.20"),
        (asyncssh.ConnectionLost("Connection lost"), "Connection lost"),
    ],
)
def test_says_why_the_handheld_was_not_reached(error, says):
    assert says in provision.unreachable(error, "192.0.2.20")
