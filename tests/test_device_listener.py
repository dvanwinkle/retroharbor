import hashlib
import http.client
import json
import socket
import ssl

import pytest
from fastapi.testclient import TestClient

from server import identity
from server.main import create

URL = "http://localhost:8000"
AUTH = {"name": "player", "password": "synthetic test password"}


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("DEVICE_PORT", raising=False)
    (tmp_path / "roms").mkdir()
    return tmp_path / "data"


def test_identity_is_created_once_and_kept_private(tmp_path):
    key, cert = identity.ensure(tmp_path)
    assert (key.stat().st_mode & 0o777, cert.stat().st_mode & 0o777) == (0o600, 0o600)
    assert key.parent.stat().st_mode & 0o777 == 0o700
    pin = identity.fingerprint(cert.read_bytes())
    assert identity.ensure(tmp_path) == (key, cert)
    assert identity.fingerprint(cert.read_bytes()) == pin
    cert.unlink()
    identity.ensure(tmp_path)
    assert identity.fingerprint(cert.read_bytes()) == pin, "rebuilt from the same key"
    key.unlink()
    with pytest.raises(RuntimeError, match="key missing"):
        identity.ensure(tmp_path)
    assert identity.fingerprint(cert.read_bytes()) == pin, "certificate kept"


def test_identity_rejects_shared_or_mismatched_files(tmp_path):
    key, cert = identity.ensure(tmp_path)
    key.parent.chmod(0o750)
    with pytest.raises(RuntimeError, match="private"):
        identity.ensure(tmp_path)
    key.parent.chmod(0o700)
    other = tmp_path / "other"
    other.mkdir()
    cert.write_bytes(identity.ensure(other)[1].read_bytes())
    with pytest.raises(RuntimeError, match="does not match"):
        identity.ensure(tmp_path)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def device_request(port, method, path, body=None, headers=None):
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # Trust comes from the pin, checked below.
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=5)
    try:
        conn.request(
            method,
            path,
            body=json.dumps(body) if body is not None else None,
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        response = conn.getresponse()
        der = conn.sock.getpeercert(binary_form=True)
        return response.status, json.loads(response.read() or b"null"), der
    finally:
        conn.close()


def spki_pin(der):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    spki = (
        x509.load_der_x509_certificate(der)
        .public_key()
        .public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return hashlib.sha256(spki).hexdigest()


def test_listener_serves_only_device_routes(data, monkeypatch, signer):
    port = free_port()
    monkeypatch.setenv("DEVICE_PORT", str(port))
    with TestClient(
        create(), base_url=URL, headers={"Origin": URL, "X-Requested-With": "web"}
    ) as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        shown = c.get("/api/v1/identity").json()
        assert shown["port"] == port

        status, body, der = device_request(port, "GET", "/health")
        assert (status, body) == (200, {"ok": True})
        assert spki_pin(der) == shown["fingerprint"]

        for path in ("/", "/api/v1/session", "/api/v1/identity", "/api/v1/devices"):
            assert device_request(port, "GET", path)[0] == 404
        manifest = "/api/v1/agent/manifest"
        assert device_request(port, "GET", manifest)[0] == 401
        for header in ({"Origin": "https://example.org"}, {"Cookie": "session=x"}):
            assert device_request(port, "GET", manifest, headers=header)[0] == 404

        # No PUBLIC_URL is configured, yet the listener's own TLS permits enrollment.
        code = c.post("/api/v1/pairing").json()["code"]
        device = signer()
        form = {"name": "Pocket", "code": code, "key": device.public}
        assert c.post("/api/v1/agent/enroll", json=form).status_code == 403
        status, body, _ = device_request(port, "POST", "/api/v1/agent/enroll", form)
        assert status == 200 and body["id"]
        device.device = body["id"]
        signed = {"Authorization": device.header("GET", manifest, b"")}
        assert device_request(port, "GET", manifest, headers=signed)[0] == 403
    with pytest.raises(OSError):
        device_request(port, "GET", "/health")


def test_listener_is_off_by_default_and_validated(data, monkeypatch):
    # The Swarm stack passes an empty value when the port is not configured.
    monkeypatch.setenv("DEVICE_PORT", "")
    with TestClient(create(), base_url=URL) as c:
        c.post(
            "/api/v1/auth/setup",
            json=AUTH,
            headers={"Origin": URL, "X-Requested-With": "web"},
        )
        shown = c.get("/api/v1/identity").json()
        assert shown["port"] is None and len(shown["fingerprint"]) == 64
    assert (data / "identity" / "key.pem").is_file()
    monkeypatch.setenv("DEVICE_PORT", "99999")
    with pytest.raises(ValueError, match="DEVICE_PORT"):
        create()
