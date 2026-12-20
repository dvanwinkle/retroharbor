import hashlib
import os
import sqlite3

import pytest

from server import inbox
from tests.test_api import AUTH, client, folder, view  # noqa: F401


@pytest.fixture
def box(request, monkeypatch):
    monkeypatch.setattr(inbox, "SETTLE", 0)
    path = request.getfixturevalue("folder").parent / ".retroharbor" / "inbox"
    path.mkdir(parents=True)
    return path


def check(c):
    view(c)  # the inbox waits for a current library index
    data = c.post("/api/v1/inbox/check").json()
    return {i["name"]: i for i in data["items"]}, data


def dat(box, name, rom, body):
    dats = box.parent / "dats"
    dats.mkdir(exist_ok=True)
    sha1 = hashlib.sha1(body).hexdigest()
    (dats / name).write_text(
        f'<?xml version="1.0"?><datafile><header><name>Nintendo - Super Nintendo Entertainment System (Parent-Clone)</name></header>'
        f'<game name="{rom}"><rom name="{rom}.sfc" size="{len(body)}" sha1="{sha1}"/></game></datafile>'
    )


def test_files_a_game_and_adds_it_to_the_library(box):
    gb = box.parents[1] / "gb"
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    (box / "notes.txt").write_text("not a game")
    (box / "disc.cue").write_text('FILE "disc.bin" BINARY')
    (box / "link.gb").symlink_to(box / "Moon.gb")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        found, data = check(c)
        assert data["writable"]
        moon = found["Moon.gb"]
        assert moon["state"] == "filed" and moon["target"] == "gb/Moon.gb"
        assert moon["source"] == "extension" and moon["dump"] == "unchecked"
        assert (gb / "Moon.gb").read_bytes() == b"synthetic moon"
        assert not (box / "Moon.gb").exists()
        assert found["notes.txt"]["state"] == "ignored"
        assert found["disc.cue"]["state"] == "held"
        assert "link.gb" not in found
        games = view(c)["games"]
        assert [g["title"] for g in games] == ["Moon"]
        found, _ = check(c)
        assert found["Moon.gb"]["game"] == games[0]["id"]


def test_dat_names_the_system_and_holds_unknown_dumps(box):
    good, odd = b"synthetic star", b"synthetic hack"
    dat(box, "No-Intro snes.dat", "Star (USA)", good)
    (box / "star.sfc").write_bytes(good)
    (box / "hack.sfc").write_bytes(odd)
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        found, data = check(c)
        assert data["dats"] == [{"system": "snes", "games": 1}]
        star = found["star.sfc"]
        assert star["state"] == "filed" and star["source"] == "checksum"
        assert star["dump"] == "good" and star["target"] == "snes/Star (USA).sfc"
        assert (box.parents[1] / "snes" / "Star (USA).sfc").read_bytes() == good
        hack = found["hack.sfc"]
        assert hack["state"] == "held" and hack["dump"] == "unknown"
        assert c.post(f"/api/v1/inbox/{hack['id']}", json={"action": "add"}).is_success
        found, _ = check(c)
        assert found["hack.sfc"]["state"] == "filed"
        assert (box.parents[1] / "snes" / "hack.sfc").read_bytes() == odd


def test_owner_picks_the_system_for_an_ambiguous_file(box):
    (box / "disc.iso").write_bytes(b"synthetic disc")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        found, _ = check(c)
        disc = found["disc.iso"]
        assert disc["state"] == "held" and not disc["system"]
        url = f"/api/v1/inbox/{disc['id']}"
        assert c.post(url, json={"action": "add", "system": "../gb"}).status_code == 422
        assert c.post(url, json={"action": "add", "system": "psx"}).is_success
        found, _ = check(c)
        assert found["disc.iso"]["state"] == "filed"
        assert (box.parents[1] / "psx" / "disc.iso").exists()


def test_never_replaces_or_duplicates_library_files(box):
    gb = box.parents[1] / "gb"
    (gb / "Moon.gb").write_bytes(b"owner copy")
    (gb / "Sun.gb").write_bytes(b"owner sun")
    (box / "Moon.gb").write_bytes(b"different bytes")
    (box / "Sun copy.gb").write_bytes(b"owner sun")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "held"
        assert "different file" in found["Moon.gb"]["detail"]
        assert (gb / "Moon.gb").read_bytes() == b"owner copy"
        sun = found["Sun copy.gb"]
        assert sun["state"] == "duplicate" and "gb/Sun.gb" in sun["detail"]
        assert c.post(
            f"/api/v1/inbox/{sun['id']}", json={"action": "remove"}
        ).is_success
        assert not (box / "Sun copy.gb").exists()
        assert (gb / "Sun.gb").exists()
        found, _ = check(c)
        assert "Sun copy.gb" not in found


def test_upload(box):
    gb = box.parents[1] / "gb"
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        check(c)
        for bad in ("../x.gb", ".hidden.gb", "a/b.gb", ""):
            assert c.post(
                "/api/v1/inbox/upload", params={"name": bad}, content=b"x"
            ).status_code in (400, 422)
        r = c.post(
            "/api/v1/inbox/upload", params={"name": "Sun.gb"}, content=b"synthetic sun"
        )
        assert r.status_code == 201
        (box / "notes.txt").write_text("stays in the inbox")
        assert (
            c.post(
                "/api/v1/inbox/upload", params={"name": "notes.txt"}, content=b"x"
            ).status_code
            == 409
        )
        assert not [p for p in box.iterdir() if p.name.startswith(".upload-")]
        found, _ = check(c)
        assert found["Sun.gb"]["state"] == "filed"
        assert (gb / "Sun.gb").read_bytes() == b"synthetic sun"


def test_waits_for_files_still_being_copied(box, monkeypatch):
    monkeypatch.setattr(inbox, "SETTLE", 3600)
    (box / "Moon.gb").write_bytes(b"half copied")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        found, _ = check(c)
        assert "Moon.gb" not in found and (box / "Moon.gb").exists()


def test_read_only_library(box, monkeypatch):
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        monkeypatch.setattr(
            inbox.Inbox, "open", lambda self: (_ for _ in ()).throw(PermissionError())
        )
        _, data = check(c)
        assert data["writable"] is False
        assert (
            c.post(
                "/api/v1/inbox/upload", params={"name": "Sun.gb"}, content=b"x"
            ).status_code
            == 409
        )


def test_players_cannot_use_the_inbox(box):
    with client() as c:
        assert c.get("/api/v1/inbox").status_code == 401
        assert c.post("/api/v1/inbox/check").status_code == 401


def test_finds_copies_added_since_the_last_scan(tmp_path):
    (tmp_path / "gb").mkdir()
    (tmp_path / "gb" / "Star.gb").write_bytes(b"added by hand")
    (tmp_path / "gb" / "Other.gb").write_bytes(b"same size, not it")
    sha = hashlib.sha256(b"added by hand").hexdigest()
    root = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        box = inbox.Inbox(None, tmp_path)  # type: ignore[arg-type]
        assert box.present(root, "gb", 13, sha) == "gb/Star.gb"
        assert box.present(root, "gb", 13, "0" * 64) == ""
        assert box.present(root, "snes", 13, sha) == ""
    finally:
        os.close(root)


def test_decisions_on_fresh_uploads_apply_at_once(box, monkeypatch):
    monkeypatch.setattr(inbox, "SETTLE", 3600)
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        check(c)
        c.post("/api/v1/inbox/upload", params={"name": "disc.iso"}, content=b"new")
        found, _ = check(c)
        disc = found["disc.iso"]
        assert disc["state"] == "held"
        c.post(f"/api/v1/inbox/{disc['id']}", json={"action": "add", "system": "gb"})
        found, _ = check(c)
        assert found["disc.iso"]["state"] == "filed"
        db = sqlite3.connect(box.parents[2] / "data" / "app.db")
        events = [r[0] for r in db.execute("select event from audit")]
        assert "inbox filed gb/disc.iso" in events


def test_new_folders_and_games_share_the_library_access(tmp_path):
    tmp_path.chmod(0o777)
    old = tmp_path / ".retroharbor"
    old.mkdir(mode=0o755)  # made by an earlier version
    old.chmod(0o755)
    box = inbox.Inbox(None, tmp_path)  # type: ignore[arg-type]
    root, fd = box.open()
    try:
        (tmp_path / ".retroharbor" / "inbox" / "Sun.gb").write_bytes(b"sun")
        sha = hashlib.sha256(b"sun").hexdigest()
        box.file(root, fd, "Sun.gb", "gb", "Sun.gb", sha)
    finally:
        os.close(fd)
        os.close(root)
    perms = lambda p: (tmp_path / p).stat().st_mode & 0o777  # noqa: E731
    assert perms(".retroharbor") == perms(".retroharbor/inbox") == 0o777
    assert perms("gb") == 0o777 and perms("gb/Sun.gb") == 0o666
