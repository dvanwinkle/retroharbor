"""Slow storage must hold up only the upload that waits for it."""

import errno
import hashlib
import io
import os
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from server import inbox, saves
from tests.test_api import AUTH, client, folder, view  # noqa: F401

WAIT = 5  # far above a normal answer, far below the database's 15-second limit


def answers(c, path):
    pool = ThreadPoolExecutor(1)
    try:
        assert pool.submit(c.get, path).result(WAIT).is_success
    except TimeoutError:
        pytest.fail(path + " waited for the upload")
    finally:
        pool.shutdown(wait=False)


# 45 is more than the server's 40 worker threads.
@pytest.mark.parametrize("uploads", [1, 45])
def test_saves_waiting_for_the_database(folder, monkeypatch, uploads):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"synthetic moon")
    token, body = secrets.token_hex(), b"synthetic save"
    checked, assigned = Event(), saves.assigned

    def check(*args):
        assigned(*args)
        checked.set()

    monkeypatch.setattr(saves, "assigned", check)
    with client() as c, ThreadPoolExecutor(uploads) as pool:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        game = view(c)["games"][0]["id"]
        db = sqlite3.connect(folder.parents[1] / "data/app.db", isolation_level=None)
        db.execute(
            "insert into devices(id,token,state) values('handheld',?,'approved')",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
        db.execute(
            "insert into desired(device,id,game) values('handheld','file',?)", (game,)
        )

        def upload(_):
            return c.post(
                f"/api/v1/agent/saves/{game}/{secrets.token_hex()}?name=Moon.sav",
                headers={
                    "Authorization": "Bearer " + token,
                    "x-content-sha256": hashlib.sha256(body).hexdigest(),
                },
                content=body,
            )

        db.execute("begin immediate")
        try:
            sent = [pool.submit(upload, i) for i in range(uploads)]
            assert checked.wait(WAIT)
            time.sleep(0.5)  # let them reach the lock
            answers(c, "/health")
            if uploads == 1:
                answers(c, "/api/v1/session")
            assert not any(s.done() for s in sent)
        finally:
            db.execute("rollback")
            db.close()
        assert all(s.result().is_success for s in sent)
        versions = c.get("/api/v1/saves").json()["versions"]
        assert [v["size"] for v in versions] == [len(body)] * uploads


@pytest.fixture
def box(folder):  # noqa: F811
    path = folder.parent / ".retroharbor" / "inbox"
    path.mkdir(parents=True)
    return path


def ready(c):
    c.post("/api/v1/auth/setup", json=AUTH)
    c.post("/api/v1/scan")
    view(c)
    assert c.post("/api/v1/inbox/check").json()["writable"]


def send(c, body, name="Sun.gb"):
    return c.post("/api/v1/inbox/upload", params={"name": name}, content=body)


def writer(monkeypatch, before):
    """Run `before` each time part of an upload goes to storage."""

    class File(io.FileIO):
        def write(self, data):
            before()
            return super().write(data)

    real = os.fdopen
    monkeypatch.setattr(
        inbox.os,
        "fdopen",
        lambda fd, mode: (
            io.BufferedWriter(File(fd, mode)) if mode == "wb" else real(fd, mode)
        ),
    )


@pytest.mark.parametrize("step", ["open", "write", "link"])
def test_inbox_uploads_waiting_for_the_share(box, monkeypatch, step):
    reached, released = Event(), Event()

    def stall():
        reached.set()
        released.wait(15)

    with client() as c, ThreadPoolExecutor(1) as pool:
        ready(c)
        if step == "write":
            writer(monkeypatch, stall)
        else:
            real = getattr(os, step)

            def slow(path, *args, **kwargs):
                if str(path).startswith(".upload-"):
                    stall()
                return real(path, *args, **kwargs)

            monkeypatch.setattr(inbox.os, step, slow)
        try:
            sent = pool.submit(send, c, b"synthetic sun")
            assert reached.wait(WAIT)
            answers(c, "/health")
            answers(c, "/api/v1/session")
            assert not sent.done()
        finally:
            released.set()
        assert sent.result().status_code == 201


def test_large_inbox_upload_arrives_whole(box):
    body = secrets.token_bytes(3 * 1024 * 1024 + 7)
    with client() as c:
        ready(c)
        parts = (body[i : i + 65536] for i in range(0, len(body), 65536))
        assert send(c, parts).status_code == 201
        c.post("/api/v1/inbox/check")
        assert (box.parents[1] / "gb/Sun.gb").read_bytes() == body


def test_failed_inbox_uploads_leave_nothing_behind(box, monkeypatch):
    def full():
        raise OSError(errno.ENOSPC, "No space left on device")

    with client() as c:
        ready(c)
        with monkeypatch.context() as m:
            m.setattr(inbox, "UPLOAD_LIMIT", 4)
            assert send(c, b"too long").status_code == 413
        assert not list(box.iterdir())
        with monkeypatch.context() as m:
            writer(m, full)
            with pytest.raises(OSError, match="No space left"):
                send(c, b"synthetic sun")
        assert not list(box.iterdir())
        assert send(c, b"synthetic sun").status_code == 201


def test_an_upload_never_replaces_a_file_that_arrived_meanwhile(box, monkeypatch):
    real = inbox.place

    def place(fd, temp, name):
        (box / name).write_bytes(b"copied by hand")
        real(fd, temp, name)

    monkeypatch.setattr(inbox, "SETTLE", 3600)
    monkeypatch.setattr(inbox, "place", place)
    with client() as c:
        ready(c)
        assert send(c, b"synthetic sun").status_code == 409
        assert (box / "Sun.gb").read_bytes() == b"copied by hand"
        assert [p.name for p in box.iterdir()] == ["Sun.gb"]


def test_an_upload_in_progress_is_not_cleaned_up(box, monkeypatch):
    monkeypatch.setattr(inbox, "STALE", -3600)  # everything looks abandoned
    left = box / (".upload-" + "0" * 16)
    with client() as c:
        ready(c)
        left.write_bytes(b"synthetic")

        def parts():
            yield b"synthetic "
            c.app.state.archive.box.process()
            yield b"sun"

        assert send(c, parts()).status_code == 201
        assert not left.exists()
        c.post("/api/v1/inbox/check")
    assert (box.parents[1] / "gb/Sun.gb").read_bytes() == b"synthetic sun"
