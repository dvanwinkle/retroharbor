"""Wanted games filled from the owner's own folder of zips. All synthetic."""

import io
import sqlite3
import time
import zipfile

import pytest

from server import inbox
from server.archive import rank, system
from tests.test_api import AUTH, client, folder, view  # noqa: F401
from tests.test_find import KEYS, fake
from tests.test_households import API, add_device, add_user, held, shelf_of, sign_in


def packed(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name.replace("__", "."), body)
    return out.getvalue()


@pytest.fixture
def stock(request, monkeypatch):
    path = request.getfixturevalue("folder")
    (path.parent / "snes").mkdir()
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop, fill: None)
    archive = path.parent / ".retroharbor" / "archive" / "Nintendo - Game Boy"
    archive.mkdir(parents=True)
    return archive


def start(c, monkeypatch, *names):
    rows = [{"id": n, "name": x, "platforms": [33]} for n, x in enumerate(names, 7)]
    fake(monkeypatch, rows)  # before anything could reach the real service
    c.post(API + "/auth/setup", json=AUTH)
    c.post(API + "/igdb/credentials", json=KEYS)
    c.post(API + "/scan")
    view(c)
    return rows


def want(who, monkeypatch, row):
    fake(monkeypatch, [row])
    assert who.post(API + "/wants", json={"id": row["id"]}).status_code == 201


def settle(c):
    """One pass of what the background worker repeats."""
    c.app.state.archive.run()
    c.post(API + "/inbox/check")
    for _ in range(100):
        job = view(c)["job"]
        if job["state"] not in ("queued", "running"):
            return
        time.sleep(0.05)


def listed(c):
    return {w["name"]: w for w in c.get(API + "/wants").json()["items"]}


def test_a_users_want_is_filed_for_everyone(stock, monkeypatch):
    before = packed(**{"Moon, The (USA)__gb": b"usa", "readme__txt": b"hi"})
    (stock / "Moon, The (USA).zip").write_bytes(before)
    (stock / "Moon, The (Japan).zip").write_bytes(packed(Moon__gb=b"japan"))
    (stock / "Moon, The (USA) (Beta).zip").write_bytes(packed(Moon__gb=b"beta"))
    gb = stock.parents[2] / "gb"
    with client() as c:
        [moon] = start(c, monkeypatch, "The Moon")
        ann = add_user(c, "Ann")
        add_user(c, "Bob")
        add_device(c, gb, "ann1", ann)
        a, _ = sign_in(c, "Ann")
        b, _ = sign_in(c, "Bob")
        want(a, monkeypatch, moon)
        shelf = shelf_of(a, "ann1")["id"]
        arrival = API + "/wants/7/arrival"
        assert b.post(arrival, json={"collection": None}).status_code == 403
        assert b.post(API + "/wants/7/remove").status_code == 403
        assert a.post(arrival, json={"collection": shelf}).is_success
        c.app.state.archive.run()
        assert listed(b)["The Moon"]["state"] == "importing"
        settle(c)
        assert (gb / "Moon, The (USA).gb").read_bytes() == b"usa"
        assert (stock / "Moon, The (USA).zip").read_bytes() == before, "untouched"
        assert listed(b)["The Moon"]["state"] == "arrived"
        assert listed(b)["The Moon"]["by"] == "Ann"
        for who in (a, b, c):
            assert [g["title"] for g in view(who)["games"]] == ["Moon, The (USA)"]
        with sqlite3.connect(gb.parents[1] / "data/app.db") as db:
            db.execute("insert into igdb(game,state) select id,'none' from games")
        a.post(arrival, json={"collection": shelf})
        assert listed(a)["The Moon"]["state"] == "sent"
        assert held(gb, "ann1") == {"Moon, The (USA)"}, "queued for her handheld"
        box = gb.parent / ".retroharbor" / "inbox"
        assert list(box.iterdir()) == []


def test_says_why_a_game_cannot_be_used(stock, monkeypatch):
    bad = packed(Rust__gb=b"synthetic rust" * 50)
    files = {
        "Disc": packed(disc__cue=b"x", disc__bin=b"y"),
        "Pair": packed(a__gb=b"a", b__gb=b"b"),
        "Rust": bad[:40] + b"\xff" * 12 + bad[52:],
        "Junk": b"not a zip",
    }
    for name, body in files.items():
        (stock / f"{name}.zip").write_bytes(body)
    (stock / "Seven.7z").write_bytes(b"7z")
    outside = stock.parents[3] / "outside.gb"
    outside.write_bytes(b"outside")
    (stock / "Link.gb").symlink_to(outside)
    reasons = {
        "Disc": "several files",
        "Pair": "exactly one",
        "Rust": "damaged",
        "Junk": "damaged",
        "Seven": ".7z",
        "Link": "couldn’t be copied",
        "Fog": "isn’t in your archive",
    }
    with client() as c:
        for row in start(c, monkeypatch, *reasons):
            want(c, monkeypatch, row)
        c.app.state.archive.run()
        c.app.state.archive.run()
        for name, reason in reasons.items():
            assert listed(c)[name]["state"] == "waiting", name
            assert reason in listed(c)[name]["detail"], name
        box = stock.parents[1] / "inbox"
        assert list(box.iterdir()) == [], "nothing half-copied is left"
        # A repaired file is tried again.
        (stock / "Rust.zip").write_bytes(packed(Rust__gb=b"fixed"))
        settle(c)
        assert listed(c)["Rust"]["state"] == "arrived"


def test_read_only_library(stock, monkeypatch):
    (stock / "Moon.zip").write_bytes(packed(Moon__gb=b"moon"))
    root = stock.parents[2]
    with client() as c:
        [moon] = start(c, monkeypatch, "Moon")
        want(c, monkeypatch, moon)
        root.chmod(0o555)
        try:
            c.app.state.archive.run()
        finally:
            root.chmod(0o755)
        assert listed(c)["Moon"]["state"] == "waiting"
        assert "read-only" in listed(c)["Moon"]["detail"]
        settle(c)
        assert listed(c)["Moon"]["state"] == "arrived"


def test_paths_inside_a_zip_cannot_escape(stock, monkeypatch):
    (stock / "Moon.zip").write_bytes(packed(**{"../../../../evil__gb": b"moon"}))
    with client() as c:
        [moon] = start(c, monkeypatch, "Moon")
        want(c, monkeypatch, moon)
        settle(c)
        assert listed(c)["Moon"]["state"] == "arrived"
        assert (stock.parents[2] / "gb" / "evil.gb").read_bytes() == b"moon"
        assert not list(stock.parents[4].glob("evil.gb"))


def test_a_game_already_here_under_another_name_counts(stock, monkeypatch):
    gb = stock.parents[2] / "gb"
    (gb / "Lune.gb").write_bytes(b"moon")
    (stock / "Moon.zip").write_bytes(packed(Moon__gb=b"moon"))
    with client() as c:
        [moon] = start(c, monkeypatch, "Moon")
        want(c, monkeypatch, moon)
        c.app.state.archive.run()
        assert listed(c)["Moon"]["state"] == "arrived"
        assert listed(c)["Moon"]["file"] == "Lune.gb"
        assert view(c)["total"] == 1


def test_a_wanted_game_gets_the_details_of_what_was_wanted(stock, monkeypatch):
    (stock / "Moon.zip").write_bytes(packed(Lune__gb=b"moon"))
    with client() as c:
        [moon] = start(c, monkeypatch, "Moon")
        want(c, monkeypatch, moon)
        c.app.state.archive.run()
        c.post(API + "/inbox/check")
        view(c)
        # The file's own name would find a different game.
        fake(monkeypatch, [{**moon, "summary": "Synthetic."}])
        c.post(API + "/igdb/match")
        for _ in range(100):
            [game] = view(c)["games"]
            if game["title"] == "Moon":
                break
            time.sleep(0.04)
        assert (game["title"], game["description"]) == ("Moon", "Synthetic.")
        assert c.get(API + "/igdb").json()["counts"] == {"matched": 1}


def test_folder_names_and_versions():
    library = ["gb", "gba", "megadrive", "snes"]
    for name, folder_ in {  # noqa: F811
        "gb": "gb",
        "GBA": "gba",
        "Nintendo - Game Boy Advance (20260101)": "gba",
        "Super Nintendo": "snes",
        "Genesis": "megadrive",
        "Sega - Mega Drive - Genesis": "megadrive",
        "Vacation photos": "",
        "nes": "",
    }.items():
        assert system(name, library) == folder_, name
    versions = [
        "Moon (Japan)",
        "Moon (USA) (Beta)",
        "Moon (Europe)",
        "Moon (USA)",
        "Moon (USA) (Rev 1)",
        "Moon (World) (Proto)",
    ]
    assert sorted(versions, key=rank)[:4] == [
        "Moon (USA) (Rev 1)",
        "Moon (USA)",
        "Moon (Europe)",
        "Moon (Japan)",
    ]


@pytest.mark.parametrize(
    "error,why",
    [(FileExistsError, "already has a different"), (inbox.Unmovable, "safely")],
)
def test_a_copy_that_cannot_get_its_name_changes_nothing(
    stock, monkeypatch, error, why
):
    (stock / "Moon.zip").write_bytes(packed(Moon__gb=b"moon"))
    box = stock.parents[1] / "inbox"

    def place(fd, temp, name):
        raise error

    with client() as c:
        [moon] = start(c, monkeypatch, "Moon")
        want(c, monkeypatch, moon)
        monkeypatch.setattr("server.archive.place", place)
        c.app.state.archive.run()
        assert why in listed(c)["Moon"]["detail"]
        assert c.get(API + "/inbox").json()["items"] == []
        assert list(box.iterdir()) == []
