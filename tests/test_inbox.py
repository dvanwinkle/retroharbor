import errno
import hashlib
import io
import os
import signal
import sqlite3
import subprocess
import sys
from threading import Event
from types import SimpleNamespace

import pytest

from server import inbox, main
from tests.test_api import AUTH, check_inbox, client, folder, view  # noqa: F401


@pytest.fixture
def box(request, monkeypatch):
    monkeypatch.setattr(inbox, "SETTLE", 0)
    path = request.getfixturevalue("folder").parent / ".retroharbor" / "inbox"
    path.mkdir(parents=True)
    return path


def check(c):
    view(c)  # the inbox waits for a current library index
    data = check_inbox(c)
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


def test_a_duplicate_needs_its_copy_in_the_library(box, monkeypatch):
    by_hand(monkeypatch)
    gb = box.parents[1] / "gb"
    for name in ("Moon.gb", "Sun.gb", "Star.gb", "Fog.gb"):
        (gb / name).write_bytes(f"synthetic {name}".encode())
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        view(c)

        def add(name, copy):
            (box / copy).write_bytes(f"synthetic {name}".encode())

        def remove(item):
            return c.post(f"/api/v1/inbox/{item['id']}", json={"action": "remove"})

        # Gone since the scan before the first look: filed, not a duplicate.
        (gb / "Moon.gb").unlink()
        add("Moon.gb", "Moon copy.gb")
        # Changed since the scan, to something else.
        (gb / "Star.gb").write_bytes(b"something else entirely")
        add("Star.gb", "Star copy.gb")
        add("Sun.gb", "Sun copy.gb")
        add("Fog.gb", "Fog copy.gb")
        found = {i["name"]: i for i in check_inbox(c)["items"]}
        assert found["Moon copy.gb"]["state"] == "filed"
        assert found["Star copy.gb"]["state"] == "filed"
        sun, fog = found["Sun copy.gb"], found["Fog copy.gb"]
        assert (sun["state"], sun["target"]) == ("duplicate", "gb/Sun.gb")
        view(c)

        # Gone after it was called a duplicate: removing it is refused.
        (gb / "Sun.gb").unlink()
        reply = remove(sun)
        assert reply.status_code == 409 and "gone" in reply.json()["detail"]
        assert (box / "Sun copy.gb").exists()

        # Storage that can't say is no reason to delete, or to file it again.
        def broken(root, path):
            raise OSError(errno.EIO, "synthetic")

        monkeypatch.setattr(inbox, "open_regular", broken)
        reply = remove(fog)
        assert reply.status_code == 409 and "can’t read" in reply.json()["detail"]
        found = {i["name"]: i for i in check_inbox(c)["items"]}
        assert found["Fog copy.gb"]["state"] == "held"
        assert found["Fog copy.gb"]["detail"].endswith("It will be tried again.")
        assert (box / "Fog copy.gb").exists()
        monkeypatch.undo()
        by_hand(monkeypatch)
        monkeypatch.setattr(inbox, "SETTLE", 0)

        # The next check files the one whose copy is gone and settles the other.
        found = {i["name"]: i for i in check_inbox(c)["items"]}
        assert found["Sun copy.gb"]["state"] == "filed"
        assert (gb / "Sun copy.gb").read_bytes() == b"synthetic Sun.gb"
        fog = found["Fog copy.gb"]
        assert fog["state"] == "duplicate"
        view(c)

        # A copy that was replaced by a link or folder is not a copy either.
        (gb / "Fog.gb").rename(box.parent / "elsewhere")
        (gb / "Fog.gb").symlink_to(box / "Fog copy.gb")
        assert remove(fog).status_code == 409
        (gb / "Fog.gb").unlink()
        (gb / "Fog.gb").mkdir()
        assert remove(fog).status_code == 409
        (gb / "Fog.gb").rmdir()
        (box.parent / "elsewhere").rename(gb / "Fog.gb")
        assert remove(fog).is_success
        assert not (box / "Fog copy.gb").exists() and (gb / "Fog.gb").exists()


def test_a_waiting_duplicate_is_not_read_again(box, monkeypatch):
    by_hand(monkeypatch)
    gb, reads, real = box.parents[1] / "gb", [], inbox.contents

    def counted(fd, name):
        reads.append(name)
        return real(fd, name)

    (gb / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        view(c)
        # Put there by hand, so no scan knows it yet.
        (gb / "Added.gb").write_bytes(b"synthetic added")
        (box / "Moon copy.gb").write_bytes(b"synthetic moon")
        (box / "Added copy.gb").write_bytes(b"synthetic added")
        monkeypatch.setattr(inbox, "contents", counted)
        for _ in range(3):
            found = {i["name"]: i for i in check_inbox(c)["items"]}
            assert {i["state"] for i in found.values()} == {"duplicate"}
        assert found["Added copy.gb"]["target"] == "gb/Added.gb"
        assert sorted(reads) == ["Added copy.gb", "Moon copy.gb"]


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


def by_hand(monkeypatch):
    """Passes over the inbox run only when a test asks for one."""
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop, fill: None)


def test_library_files_are_read_for_duplicates_only_if_new_or_changed(box, monkeypatch):
    by_hand(monkeypatch)
    gb, reads, real = box.parents[1] / "gb", [], os.open

    def counted(path, flags, *args, **kwargs):
        # The scan opens files with O_NONBLOCK, the inbox does not.
        writing = flags & (os.O_WRONLY | os.O_NONBLOCK | os.O_DIRECTORY)
        fd = real(path, flags, *args, **kwargs)
        if not writing and os.path.exists(gb / path):
            reads.append(path)
        return fd

    for name in ("One.gb", "Two.gb", "Edited.gb", "Gone.gb"):
        (gb / name).write_bytes(f"{name:9}".encode())
    with client() as c:
        start(c)
        before = (gb / "Edited.gb").stat()
        (gb / "Edited.gb").write_bytes(b"edited 01")
        os.utime(gb / "Edited.gb", ns=(before.st_atime_ns, before.st_mtime_ns))
        (gb / "Added.gb").write_bytes(b"added  01")
        (gb / "Gone.gb").unlink()
        monkeypatch.setattr(inbox.os, "open", counted)
        (box / "New.gb").write_bytes(b"new    01")
        (box / "Copy of edited.gb").write_bytes(b"edited 01")
        (box / "Copy of added.gb").write_bytes(b"added  01")
        (box / "Copy of one.gb").write_bytes(b"One.gb   ")
        found, _ = check(c)
        monkeypatch.undo()
    assert {n: i["state"] for n, i in found.items()} == {
        "New.gb": "filed",
        "Copy of edited.gb": "duplicate",
        "Copy of added.gb": "duplicate",
        "Copy of one.gb": "duplicate",
    }
    assert "gb/Edited.gb" in found["Copy of edited.gb"]["detail"]
    assert "gb/Added.gb" in found["Copy of added.gb"]["detail"]
    # Once each, however many files are checked, and New.gb after it was filed.
    assert reads.count("Edited.gb") == reads.count("Added.gb") == 1
    assert not {"One.gb", "Two.gb"} & set(reads) and reads.count("New.gb") <= 2
    assert len(list(box.iterdir())) == 3, "duplicates stay for the owner"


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
    box = inbox.Inbox(None, tmp_path, None)  # type: ignore[arg-type]
    root, fd = box.open()
    try:
        (tmp_path / ".retroharbor" / "inbox" / "Sun.gb").write_bytes(b"sun")
        sha = hashlib.sha256(b"sun").hexdigest()
        box.file(root, fd, "Sun.gb", "gb", "Sun.gb", sha, 3)
    finally:
        os.close(fd)
        os.close(root)
    perms = lambda p: (tmp_path / p).stat().st_mode & 0o777  # noqa: E731
    assert perms(".retroharbor") == perms(".retroharbor/inbox") == 0o777
    assert perms("gb") == 0o777 and perms("gb/Sun.gb") == 0o666


needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="permissions do not stop root"
)


def start(c):
    c.post("/api/v1/auth/setup", json=AUTH)
    c.post("/api/v1/scan")
    view(c)


@needs_permissions
def test_an_unreadable_file_is_listed_and_the_rest_are_filed(box):
    names = [f"Game {n}.gb" for n in range(6)]
    for name in [*names, "Bad.gb"]:
        (box / name).write_bytes(b"synthetic " + name.encode())
    (box / "Bad.gb").chmod(0)
    with client() as c:
        start(c)
        found, _ = check(c)
        assert {found[n]["state"] for n in names} == {"filed"}
        bad = found["Bad.gb"]
        assert bad["state"] == "held" and "can’t read this file" in bad["detail"]
        assert (box / "Bad.gb").exists()
        # Fixing the permissions changes neither its size nor its date.
        (box / "Bad.gb").chmod(0o600)
        found, _ = check(c)
        assert found["Bad.gb"]["state"] == "filed" and not found["Bad.gb"]["detail"]


@needs_permissions
def test_a_closed_system_folder_holds_only_its_own_games(box, monkeypatch):
    # RetroHarbor opens up folders of its own, so this one is someone else's.
    monkeypatch.setattr(inbox.os, "geteuid", lambda: -1)
    gb, snes = box.parents[1] / "gb", box.parents[1] / "snes"
    snes.mkdir()
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    (box / "Star.sfc").write_bytes(b"synthetic star")
    gb.chmod(0o555)
    try:
        with client() as c:
            start(c)
            found, _ = check(c)
            assert found["Star.sfc"]["state"] == "filed"
            moon = found["Moon.gb"]
            assert moon["state"] == "held" and moon["system"] == "gb"
            assert "can’t write to gb" in moon["detail"] and not moon["target"]
            gb.chmod(0o755)
            found, _ = check(c)
            assert found["Moon.gb"]["state"] == "filed"
    finally:
        gb.chmod(0o755)


def test_a_full_disk_is_explained_and_leaves_nothing_behind(box, monkeypatch):
    gb = box.parents[1] / "gb"
    full, real = [True], os.fdopen

    class Disk(io.FileIO):
        def write(self, data):
            if full and b"large" in bytes(data):
                raise OSError(errno.ENOSPC, "No space left on device")
            return super().write(data)

    monkeypatch.setattr(
        inbox.os,
        "fdopen",
        lambda fd, mode="r": (
            io.BufferedWriter(Disk(fd, mode)) if mode == "wb" else real(fd, mode)
        ),
    )
    (box / "Large.gb").write_bytes(b"synthetic large game")
    (box / "Small.gb").write_bytes(b"synthetic")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Small.gb"]["state"] == "filed"
        large = found["Large.gb"]
        assert large["state"] == "held" and "storage is full" in large["detail"]
        assert [p.name for p in gb.iterdir()] == ["Small.gb"]
        full.clear()
        found, _ = check(c)
        assert found["Large.gb"]["state"] == "filed"


@needs_permissions
def test_trouble_is_tried_again_now_and_then_even_after_a_restart(box, monkeypatch):
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    (box / "Moon.gb").chmod(0)
    tries, real = [], inbox.Inbox.check
    monkeypatch.setattr(
        inbox.Inbox, "check", lambda *args: tries.append(1) or real(*args)
    )
    with client() as c:
        start(c)
        found, _ = check(c)
        since = found["Moon.gb"]["changed"]
        before = len(tries)
        for _ in range(3):
            c.app.state.archive.box.process()
        assert len(tries) == before, "the background check leaves it for later"
    db = sqlite3.connect(box.parents[2] / "data" / "app.db")
    with db:
        db.execute("update inbox set retry=1,changed=changed-60")
    with client() as c:
        c.post("/api/v1/auth/login", json=AUTH)
        c.app.state.archive.box.process()
        assert len(tries) == before + 1
        [moon] = c.get("/api/v1/inbox").json()["items"]
        assert moon["state"] == "held" and moon["changed"] == since - 60
        (box / "Moon.gb").chmod(0o600)
        with db:
            db.execute("update inbox set retry=1")
        c.app.state.archive.box.process()
        [moon] = c.get("/api/v1/inbox").json()["items"]
        assert moon["state"] == "filed"


@needs_permissions
def test_a_wanted_game_keeps_its_link_while_it_cannot_be_read(box):
    moon = box / "Moon.gb"
    moon.write_bytes(b"synthetic moon")
    moon.chmod(0)
    info = moon.stat()
    with client() as c:
        start(c)
        db = sqlite3.connect(box.parents[2] / "data" / "app.db")
        with db:
            db.execute("delete from inbox")
            db.execute(
                "insert into inbox(name,stamp,size,sha,state,choice,accept) values(?,?,?,'known','ready','gb',1)",
                (
                    "Moon.gb",
                    f"{info.st_ino}/{info.st_size}/{info.st_mtime_ns}",
                    info.st_size,
                ),
            )
        check(c)
        row = db.execute("select sha,state,choice,accept from inbox").fetchone()
        assert row == ("known", "held", "gb", 1)


def test_a_filed_game_that_stays_in_the_inbox_does_not_stop_the_rest(box, monkeypatch):
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if path == "Moon.gb":
            raise PermissionError(errno.EPERM, "Operation not permitted")
        real(path, *args, **kwargs)

    monkeypatch.setattr(inbox.os, "unlink", unlink)
    for name in ("Moon", "Star", "Sun"):
        (box / (name + ".gb")).write_bytes(b"synthetic " + name.encode())
    with client() as c:
        start(c)
        found, _ = check(c)
        assert {i["state"] for i in found.values()} == {"filed"} and len(found) == 3
        assert (box.parents[1] / "gb/Moon.gb").read_bytes() == b"synthetic Moon"


def test_a_name_that_is_not_text_is_listed_and_the_rest_are_filed(box, monkeypatch):
    # Such names cannot be created on every system, so one is made up here.
    odd, names, info = "Odd \udcff.gb", os.listdir, os.stat
    monkeypatch.setattr(
        inbox.os,
        "listdir",
        lambda path: [odd if n == "odd.gb" else n for n in sorted(names(path))],
    )
    monkeypatch.setattr(
        inbox.os,
        "stat",
        lambda path, **kwargs: info("odd.gb" if path == odd else path, **kwargs),
    )
    for name in ("Moon.gb", "odd.gb", "zebra.gb"):
        (box / name).write_bytes(b"synthetic " + name.encode())
    with client() as c:
        start(c)
        for _ in range(2):
            found, _ = check(c)
        assert found["Moon.gb"]["state"] == found["zebra.gb"]["state"] == "filed"
        assert found["Odd \ufffd.gb"]["state"] == "ignored"
        assert "Rename" in found["Odd \ufffd.gb"]["detail"]


def test_a_game_too_large_for_the_storage_is_not_copied(box, monkeypatch):
    space = SimpleNamespace(f_blocks=100, f_bavail=0, f_frsize=4096)
    monkeypatch.setattr(inbox.os, "fstatvfs", lambda fd: space)
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "held"
        assert "storage is full" in found["Moon.gb"]["detail"]
        assert not list((box.parents[1] / "gb").iterdir())
        space.f_blocks = 0  # unknown, so the only way to find out is to try
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "filed"


def test_a_linked_system_folder_is_explained(box, tmp_path_factory):
    other = tmp_path_factory.mktemp("elsewhere")
    (box.parents[1] / "snes").symlink_to(other)
    (box / "Star.sfc").write_bytes(b"synthetic star")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Star.sfc"]["state"] == "held"
        assert "snes in your library is a link" in found["Star.sfc"]["detail"]
        assert not list(other.iterdir())


def test_a_file_moved_away_during_the_check_is_forgotten(box, monkeypatch):
    real = inbox.contents

    def contents(fd, name):
        if name == "Moon.gb":
            (box / name).unlink(missing_ok=True)
        return real(fd, name)

    monkeypatch.setattr(inbox, "contents", contents)
    for name in ("Moon.gb", "Star.gb"):
        (box / name).write_bytes(b"synthetic " + name.encode())
    with client() as c:
        start(c)
        check(c)
        found, _ = check(c)
        assert list(found) == ["Star.gb"] and found["Star.gb"]["state"] == "filed"


KILLED = """
import hashlib, os, signal, sys
from pathlib import Path
from server import inbox

def contents(fd, name):
    yield b"x" * (1 << 20)
    yield b"x" * (1 << 20)
    os.kill(os.getpid(), signal.SIGKILL)

inbox.contents = contents
box = inbox.Inbox(None, Path(sys.argv[1]), None)
root, fd = box.open()
box.file(root, fd, "Moon.gb", "gb", "Moon.gb", "0" * 64, 3 << 20)
"""


def test_a_kill_during_the_copy_leaves_no_game_behind(box):
    gb, body = box.parents[1] / "gb", b"x" * (3 << 20)
    (box / "Moon.gb").write_bytes(body)
    done = subprocess.run([sys.executable, "-c", KILLED, str(box.parents[1])])
    assert done.returncode == -signal.SIGKILL
    [left] = gb.iterdir()
    assert left.name.startswith(inbox.FILING) and (box / "Moon.gb").exists()
    os.utime(left, (0, 0))
    with client() as c:
        start(c)
        assert view(c)["games"] == []
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "filed"
        assert [g["title"] for g in view(c)["games"]] == ["Moon"]
    assert [p.name for p in gb.iterdir()] == ["Moon.gb"]
    assert (gb / "Moon.gb").read_bytes() == body


def without_links(monkeypatch):
    def link(*args, **kwargs):
        raise OSError(errno.EOPNOTSUPP, "Operation not supported")

    monkeypatch.setattr(inbox.os, "link", link)


@pytest.mark.parametrize("links", [True, False])
def test_a_name_taken_during_the_copy_is_left_alone(box, monkeypatch, links):
    gb, real = box.parents[1] / "gb", inbox.place

    def place(fd, temp, name):
        (gb / name).write_bytes(b"owner copy")
        real(fd, temp, name)

    if not links:
        without_links(monkeypatch)
    monkeypatch.setattr(inbox, "place", place)
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "held"
        assert "different file" in found["Moon.gb"]["detail"]
    assert (gb / "Moon.gb").read_bytes() == b"owner copy"
    assert (box / "Moon.gb").read_bytes() == b"synthetic moon"
    assert [p.name for p in gb.iterdir()] == ["Moon.gb"]


def test_files_games_on_storage_without_hard_links(box, monkeypatch):
    without_links(monkeypatch)
    gb = box.parents[1] / "gb"
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "filed"
        assert (gb / "Moon.gb").read_bytes() == b"synthetic moon"
        # Storage that offers no safe move at all gets nothing.
        monkeypatch.setattr(inbox, "RENAMES", {})
        (box / "Sun.gb").write_bytes(b"synthetic sun")
        found, _ = check(c)
        assert found["Sun.gb"]["state"] == "held"
        assert "without risking" in found["Sun.gb"]["detail"]
        upload = c.post(
            "/api/v1/inbox/upload", params={"name": "Star.gb"}, content=b"x"
        )
        assert upload.status_code == 409 and "safely" in upload.json()["detail"]
    assert [p.name for p in gb.iterdir()] == ["Moon.gb"]
    assert [p.name for p in box.iterdir()] == ["Sun.gb"]


def test_only_its_own_abandoned_temporary_files_are_removed(box, monkeypatch):
    gb, digits = box.parents[1] / "gb", "0123456789abcdef"
    gone = [box / (".upload-" + digits), box / (".import-" + digits)]
    gone.append(gb / (inbox.FILING + digits))
    busy = gb / (inbox.FILING + "f" * 16)
    recent = box / (".upload-" + "f" * 16)
    kept = [
        busy,
        recent,
        box / ".upload-notes",
        box / (".upload-" + digits + ".gb"),
        gb / (".upload-" + digits),
        gb / ".hidden",
    ]
    for path in gone + kept:
        path.write_bytes(b"synthetic")
        if path != recent:
            os.utime(path, (0, 0))
    linked = gb / (inbox.FILING + "a" * 16)
    linked.symlink_to(kept[-1])
    os.utime(linked, (0, 0), follow_symlinks=False)
    monkeypatch.setattr(inbox, "working", {busy.name})
    with client() as c:
        start(c)
        check(c)
    assert not [p for p in gone if p.exists()]
    assert all(p.exists() for p in kept) and linked.is_symlink()


def test_a_finished_copy_left_under_its_temporary_name_is_no_duplicate(box):
    left = box.parents[1] / "gb" / (inbox.FILING + "0" * 16)
    left.write_bytes(b"synthetic moon")
    (box / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        start(c)
        found, _ = check(c)
        assert found["Moon.gb"]["state"] == "filed"
    assert left.exists(), "it may belong to another server until it is old"


def test_check_now_answers_while_the_check_runs(box, monkeypatch):
    reached, released, real = Event(), Event(), inbox.Inbox.check

    def slow(*args):
        reached.set()
        assert released.wait(15)
        return real(*args)

    with client() as c:
        start(c)
        check(c)
        monkeypatch.setattr(inbox.Inbox, "check", slow)
        (box / "Moon.gb").write_bytes(b"synthetic moon")
        try:
            assert c.post("/api/v1/inbox/check").json()["checking"]
            assert reached.wait(15), "asking starts the check"
            data = c.post("/api/v1/inbox/check").json()
            assert data["checking"] and data["items"] == []
        finally:
            released.set()
        for _ in range(100):  # a second check waits for the scan
            found, data = check(c)
            if not data["checking"]:
                break
        assert found["Moon.gb"]["state"] == "filed" and not data["checking"]


def test_a_check_asked_for_during_a_scan_comes_after_it(box, monkeypatch):
    by_hand(monkeypatch)
    monkeypatch.setattr(main, "worker", lambda *args: None)
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        assert check_inbox(c)["checking"], "the library index is not ready"
        with sqlite3.connect(box.parents[2] / "data" / "app.db") as db:
            db.execute("update jobs set state='complete'")
        c.app.state.archive.box.process()
        assert not c.get("/api/v1/inbox").json()["checking"]


def test_formats_of_one_system_are_filed_and_shared_ones_wait(box):
    (box.parents[1] / "neo-geo-pocket").mkdir()
    ours = {
        "ngp": "neo-geo-pocket",
        "wsc": "wswanc",
        "32x": "sega32x",
        "col": "colecovision",
    }
    shared = ("pbp", "cso", "cdi", "rvz", "rom")
    parts = ("gdi", "raw")
    for kind in (*ours, *shared, *parts):
        (box / f"Game.{kind}").write_bytes(kind.encode())
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        found, _ = check(c)
        for kind, system in ours.items():
            assert found[f"Game.{kind}"]["target"] == f"{system}/Game.{kind}"
        for kind in shared:
            assert found[f"Game.{kind}"]["state"] == "held"
            assert "Choose which system" in found[f"Game.{kind}"]["detail"]
        for kind in parts:
            assert found[f"Game.{kind}"]["state"] == "held"
            assert "several files" in found[f"Game.{kind}"]["detail"]
        pick = {"action": "add", "system": "psp"}
        assert c.post(f"/api/v1/inbox/{found['Game.pbp']['id']}", json=pick).is_success
        found, _ = check(c)
        assert found["Game.pbp"]["target"] == "psp/Game.pbp"


def test_every_filed_extension_is_one_the_scan_knows():
    assert set(inbox.EXTENSIONS) <= inbox.FORMATS
