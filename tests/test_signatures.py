import hashlib
import secrets
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from server.main import create

URL = "https://games.example.org"
AUTH = {"name": "player", "password": "synthetic test password"}
MANIFEST = "/api/v1/agent/manifest"


@pytest.fixture
def paired(tmp_path, monkeypatch, signer):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    monkeypatch.delenv("DEVICE_PORT", raising=False)
    (tmp_path / "roms").mkdir()
    with TestClient(create(), base_url="http://localhost:8000") as c:
        c.post(
            "/api/v1/auth/setup",
            json=AUTH,
            headers={"Origin": "http://localhost:8000", "X-Requested-With": "web"},
        )
    monkeypatch.setenv("PUBLIC_URL", URL)
    c = TestClient(
        create(), base_url=URL, headers={"Origin": URL, "X-Requested-With": "web"}
    )
    with c:
        c.post("/api/v1/auth/login", json=AUTH)
        device = signer()
        code = c.post("/api/v1/pairing").json()["code"]
        form = {"name": "Pocket", "code": code, "key": device.public}
        device.device = c.post("/api/v1/agent/enroll", json=form).json()["id"]
        yield c, device, tmp_path / "data" / "app.db"


def test_pending_then_approved(paired):
    c, device, _ = paired
    assert c.get(MANIFEST, auth=device).status_code == 403
    assert c.post(f"/api/v1/devices/{device.device}/access/approve").is_success
    assert c.get(MANIFEST, auth=device).is_success


def test_rejects_replay_tampering_and_strangers(paired, signer):
    c, device, _ = paired
    c.post(f"/api/v1/devices/{device.device}/access/approve")
    header = device.header("GET", MANIFEST, b"")
    assert c.get(MANIFEST, headers={"Authorization": header}).is_success
    replay = c.get(MANIFEST, headers={"Authorization": header})
    assert (replay.status_code, replay.json()["detail"]) == (401, "Replayed request")

    other_path = device.header("GET", "/api/v1/agent/policy", b"")
    assert c.get(MANIFEST, headers={"Authorization": other_path}).status_code == 401
    heartbeat = "/api/v1/agent/heartbeat"
    signed_body = device.header("POST", heartbeat, b'{"version":"1","free":1}')
    tampered = c.post(
        heartbeat,
        headers={"Authorization": signed_body, "Content-Type": "application/json"},
        content=b'{"version":"2","free":1}',
    )
    assert (tampered.status_code, tampered.json()["detail"]) == (
        401,
        "Invalid signature",
    )

    stranger = signer()
    stranger.device = device.device
    assert c.get(MANIFEST, auth=stranger).status_code == 401
    stranger.device = secrets.token_hex(16)
    assert c.get(MANIFEST, auth=stranger).status_code == 401
    for bad in ("Signature nonsense", "Bearer " + secrets.token_hex(32)):
        assert c.get(MANIFEST, headers={"Authorization": bad}).status_code == 401


def test_clock_skew_reports_server_time(paired):
    c, device, _ = paired
    c.post(f"/api/v1/devices/{device.device}/access/approve")
    device.offset = -3600
    stale = c.get(MANIFEST, auth=device)
    assert (stale.status_code, stale.json()["detail"]) == (401, "Clock skew")
    assert abs(int(stale.headers["x-server-time"]) - time.time()) < 5
    device.offset = 590
    assert c.get(MANIFEST, auth=device).is_success, "within the drift window"


def test_bounds_signed_bodies(paired):
    c, device, _ = paired
    c.post(f"/api/v1/devices/{device.device}/access/approve")
    heartbeat = "/api/v1/agent/heartbeat"
    header = device.header("POST", heartbeat, b"")
    huge = {"Authorization": header, "Content-Length": str(18 << 20)}
    assert c.post(heartbeat, headers=huge).status_code == 413

    def chunks():
        yield b'{"version":"1","free":1}'

    chunked = c.post(heartbeat, headers={"Authorization": header}, content=chunks())
    assert chunked.status_code == 413


def test_keys_are_unique_and_revocation_applies(paired, signer):
    c, device, _ = paired
    spent = {"name": "Pocket", "code": "0" * 12, "key": device.public}
    retry = c.post("/api/v1/agent/enroll", json=spent)
    assert retry.json()["id"] == device.device, "lost response is recoverable"
    code = c.post("/api/v1/pairing").json()["code"]
    old = {"name": "Old", "code": code, "token": secrets.token_hex(32)}
    assert c.post("/api/v1/agent/enroll", json=old).status_code == 422
    c.post(f"/api/v1/devices/{device.device}/access/approve")
    form = {"name": "Copy", "code": code, "key": device.public}
    assert c.post("/api/v1/agent/enroll", json=form).status_code == 409
    assert c.post(f"/api/v1/devices/{device.device}/access/revoke").is_success
    revoked = c.get(MANIFEST, auth=device)
    assert (revoked.status_code, revoked.json()["detail"]) == (
        401,
        "Device unavailable",
    )


def test_legacy_bearer_devices_keep_working(paired):
    c, _, db_path = paired
    token = secrets.token_hex(32)
    with sqlite3.connect(db_path) as db:
        db.execute(
            "insert into devices(id,name,token,state) values('legacy','Old',?,'approved')",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
    bearer = {"Authorization": "Bearer " + token}
    assert c.get(MANIFEST, headers=bearer).is_success
    assert (
        c.post(
            "/api/v1/agent/rotate", headers=bearer, json={"key": "a" * 64}
        ).status_code
        == 422
    )
    new = secrets.token_hex(32)
    rotated = c.post("/api/v1/agent/rotate", headers=bearer, json={"token": new})
    assert rotated.is_success
    assert c.get(MANIFEST, headers=bearer).status_code == 401
    assert c.get(MANIFEST, headers={"Authorization": "Bearer " + new}).is_success
