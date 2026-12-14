import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from server.main import create

URL = "http://localhost:8000"
AUTH = {"name": "player", "password": "synthetic test password"}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    monkeypatch.setenv("PLATFORMS", '{"gb":"Game Boy"}')
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    folder = tmp_path / "roms" / "gb"
    folder.mkdir(parents=True)
    return folder


def client(url=URL):
    return TestClient(
        create(), base_url=url, headers={"Origin": url, "X-Requested-With": "web"}
    )


def view(c):
    for _ in range(100):
        data = c.get("/api/v1/library").json()
        if data["job"]["state"] in ("complete", "failed"):
            return data
        time.sleep(0.04)
    raise AssertionError("scan timed out")


def test_access(folder):
    with client() as c:
        assert c.get("/api/v1/library").status_code == 401
        assert c.post("/api/v1/scan").status_code == 401
        assert (
            c.post(
                "/api/v1/auth/setup",
                json=AUTH,
                headers={"Origin": "https://example.org"},
            ).status_code
            == 403
        )
        assert c.post("/api/v1/auth/setup", json=AUTH).is_success
        assert c.post("/api/v1/auth/setup", json=AUTH).status_code == 409
        c.post("/api/v1/logout")
        assert c.get("/api/v1/library").status_code == 401
        for _ in range(8):
            assert (
                c.post("/api/v1/auth/login", json={**AUTH, "name": "wrong"}).status_code
                == 401
            )
        assert c.post("/api/v1/auth/login", json=AUTH).status_code == 429


def test_library(folder):
    rom = folder / "Moon.gb"
    rom.write_bytes(b"synthetic")
    (folder / "Other.gb").write_bytes(rom.read_bytes())
    (folder / "link.gb").symlink_to(rom)
    (folder / "loop").symlink_to(folder)
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        games = view(c)["games"]
        assert (
            len(games) == 1
            and games[0]["copies"] == 2
            and games[0]["platform"] == "Game Boy"
        )
        body = {"name": "Weekend", "games": [games[0]["id"]]}
        assert (
            c.post(
                "/api/v1/collections", json={**body, "games": ["unknown"]}
            ).status_code
            == 409
        )
        assert c.post("/api/v1/collections", json=body).status_code == 201
        assert rom.read_bytes() == b"synthetic"
    with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
        assert db.execute("select version_num from alembic_version").fetchone() == (
            "001",
        )
        db.execute("insert into jobs(state,attempts) values('running',1)")
    with client() as c:
        assert c.post("/api/v1/auth/login", json=AUTH).is_success
        data = view(c)
        assert data["job"]["attempts"] == 2 and data["games"] == games
        assert data["collections"][0]["games"] == body["games"]
        rom.write_bytes(b"changed")
        c.post("/api/v1/scan")
        assert len(view(c)["games"]) == 2
        rom.unlink()
        c.post("/api/v1/scan")
        assert sorted(g["copies"] for g in view(c)["games"]) == [0, 1]
        folder.rename(folder.parent / "moved")
        folder.parent.rename(folder.parent.with_name("disconnected"))
        c.post("/api/v1/scan")
        assert view(c)["job"]["state"] == "failed"
        assert len(view(c)["games"]) == 2


def test_proxy(folder, monkeypatch):
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
    url = "https://games.example.org"
    monkeypatch.setenv("PUBLIC_URL", url)
    with client(url) as c:
        res = c.post("/api/v1/auth/login", json=AUTH)
        assert "secure" in res.headers["set-cookie"].lower()
        assert c.get("/api/v1/library").is_success
        assert (
            c.get("/api/v1/library", headers={"host": "bad.example.org"}).status_code
            == 403
        )
