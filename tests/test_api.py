import json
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


def check_inbox(c):
    """Ask for a check, and take part in it so that it is over on return."""
    assert c.post("/api/v1/inbox/check").is_success
    c.app.state.archive.box.process()
    return c.get("/api/v1/inbox").json()


def reasons(data):
    return {f["path"]: f["reason"] for f in data["job"]["skipped"]["files"]}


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


def test_usernames_ignore_case(folder):
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        child = {"name": "Junior", "password": "synthetic child pass", "role": "child"}
        assert c.post("/api/v1/people", json=child).is_success
        for name in ("JUNIOR", "Player"):
            taken = c.post("/api/v1/people", json={**child, "name": name})
            assert taken.status_code == 409, name

        def login(name, password):
            c.cookies.clear()
            form = {"name": name, "password": password}
            c.post("/api/v1/auth/login", json=form)
            return c.get("/api/v1/session").json()["role"]

        assert login("PLAYER", AUTH["password"]) == "admin"
        assert login("jUNIOR", child["password"]) == "child"
        assert login("Player", AUTH["password"].upper()) is None
        assert login("junior", AUTH["password"]) is None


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
        edit = "/api/v1/collections/1"
        assert c.post("/api/v1/collections/9", json={"name": "x"}).status_code == 404
        assert c.post(edit, json={"add": ["unknown"]}).status_code == 409
        assert c.post(
            edit, json={"name": "Saturday", "remove": body["games"]}
        ).is_success
        shelf = view(c)["collections"][0]
        assert shelf["name"] == "Saturday" and shelf["games"] == []
        assert c.post(edit, json={"name": "Weekend", "add": body["games"]}).is_success
        assert rom.read_bytes() == b"synthetic"
    with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
        assert db.execute("select version_num from alembic_version").fetchone() == (
            "028",
        )
        db.execute("insert into jobs(state,attempts) values('running',1)")
    with client() as c:
        assert c.post("/api/v1/auth/login", json=AUTH).is_success
        data = view(c)
        assert data["job"]["attempts"] == 2
        assert data["games"] == [{**g, "shelves": [1]} for g in games]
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


def test_disc_sets(folder):
    (folder / "Voyage.m3u").write_text("#EXTM3U\nDisc 1.cue\nDisc 2.chd")
    (folder / "Disc 1.cue").write_text(
        'FILE "Track one.bin" BINARY\n  TRACK 01 MODE2/2352'
    )
    (folder / "Track one.bin").write_bytes(b"a")
    (folder / "Disc 2.chd").write_bytes(b"b")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        games = view(c)["games"]
        assert (
            len(games) == 1
            and games[0]["title"] == "Voyage"
            and games[0]["copies"] == 1
        )
        (folder / "Track one.bin").unlink()
        c.post("/api/v1/scan")
        data = view(c)
        assert data["games"] == games and data["job"]["state"] == "complete"
        assert list(reasons(data)) == ["gb/Disc 1.cue", "gb/Voyage.m3u"]
        (folder / "Track one.bin").write_bytes(b"new")
        c.post("/api/v1/scan")
        assert sorted(g["copies"] for g in view(c)["games"]) == [0, 1]


@pytest.mark.parametrize(
    "entry",
    [
        "../secret.chd",
        "/root.iso",
        "nested.m3u",
        "https://example.org/a.iso",
        "a.chd\n" * 129,
        "x" * 131073,
    ],
)
def test_reject_descriptors(folder, entry):
    from server.discs import InvalidDisc, references

    with pytest.raises(InvalidDisc):
        references(folder / "set.m3u", entry.encode())


def test_move_and_concurrent_scans(folder, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from server import library

    resume = Event()
    scan = library.scan

    def paused(*args):
        assert resume.wait(5)
        scan(*args)

    rom = folder / "Original.gb"
    rom.write_bytes(b"stays the same")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        original = view(c)["games"][0]
        c.post("/api/v1/collections", json={"name": "Keep", "games": [original["id"]]})
        rom.rename(folder / "Renamed.gb")
        monkeypatch.setattr(library, "scan", paused)
        with ThreadPoolExecutor(4) as pool:
            jobs = list(
                pool.map(lambda _: c.post("/api/v1/scan").json()["id"], range(4))
            )
        resume.set()
        result = view(c)
        assert result["games"] == [{**original, "shelves": [1]}]
        assert result["collections"][0]["games"] == [original["id"]]
        assert len(set(jobs)) == 1


def test_a_scan_reads_details_without_locking_the_database(folder, monkeypatch):
    from server import assets

    load = assets.Local.load
    seen = []

    def slow(self, path):
        with sqlite3.connect(folder.parents[1] / "data/app.db", timeout=0) as db:
            db.execute("insert into audit(event) values('edited during a scan')")
        seen.append(path.name)
        return load(self, path)

    monkeypatch.setattr(assets.Local, "load", slow)
    for name in ("Moon", "Star"):
        (folder / f"{name}.gb").write_bytes(name.encode())
    (folder / "Star.gb.json").write_text('{"title":"Starlight"}')
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        result = view(c)
        assert result["job"]["state"] == "complete", result["job"]
        assert seen == ["Moon.gb", "Star.gb"]
        assert [g["title"] for g in result["games"]] == ["Moon", "Starlight"]


def test_copies_of_a_game_keep_the_same_details_on_every_scan(folder):
    for name in ("One", "Two"):
        (folder / f"{name}.gb").write_bytes(b"identical")
        (folder / f"{name}.gb.json").write_text(f'{{"title":"{name}"}}')
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        for _ in range(3):
            c.post("/api/v1/scan")
            assert [g["title"] for g in view(c)["games"]] == ["Two"]
        (folder / "Two.gb.json").write_text('{"title":"New"}')
        c.post("/api/v1/scan")
        assert [g["title"] for g in view(c)["games"]] == ["New"]


def test_scans_continue_after_a_database_error(folder, monkeypatch):
    from server import library

    monkeypatch.setattr(library, "RETRY", 0.05)
    (folder / "Moon.gb").write_bytes(b"moon")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            for state in ("running", "complete"):
                db.execute(
                    f"create trigger broken before update on jobs when new.state='{state}' begin select raise(abort,'disk full'); end"
                )
                db.commit()
                c.post("/api/v1/scan")
                time.sleep(0.5)
                job = c.get("/api/v1/library").json()["job"]
                assert job["state"] in ("queued", "failed"), job
                db.execute("drop trigger broken")
                db.commit()
                c.post("/api/v1/scan")
                assert view(c)["job"]["state"] == "complete"


def test_validation_redacts_password(folder):
    with client() as c:
        response = c.post(
            "/api/v1/auth/setup", json={"name": "test", "password": "short"}
        )
        assert response.status_code == 422 and "short" not in response.text


def test_paging_and_mapping(folder):
    for i in range(45):
        (folder / f"Game {i:02d}.gb").write_text(str(i))
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        games = view(c)["games"]
        assert len(games) == 45
        assert len(c.get("/api/v1/library?page=1").json()["games"]) == 5
        assert c.post(
            "/api/v1/platforms", json={"source": "Game Boy", "label": "Pocket"}
        ).is_success
        page = c.get("/api/v1/library?page=0&q=game%200&platform=Pocket").json()
        assert (
            page["total"] == 45
            and page["matched"] == 10
            and page["games"][0]["id"] == games[0]["id"]
            and page["platforms"] == {"Pocket": 45}
        )
        assert c.get("/api/v1/library?page=0&sort=platform").is_success
        assert c.get("/api/v1/library?sort=size").status_code == 422
        (folder / "Set.m3u").write_text("Lost.chd")
        c.post("/api/v1/scan")
        result = view(c)
        assert result["job"]["message"] == "45 files indexed, 1 skipped"
        assert reasons(result) == {
            "gb/Set.m3u": "Lost.chd is missing or can't be used."
        }
        assert result["total"] == 45


def test_search_ignores_accents_and_case(folder):
    titles = [
        "Pokémon Red",
        "Pokemon Blue",
        "Poke\u0301mon Gold",  # decomposed, as macOS names files
        "Smørrebrød Æon",
        "Łódź Straße",
        "ガンバ",
        "カンハ",
        "각시",
        "Ёлка",
        "ΟΔΟΣ",
        "Ab & C-3: It's",
        "100%_Fun",
    ]
    for i, title in enumerate(titles):
        (folder / f"{i}.gb").write_text(str(i))
        (folder / f"{i}.gb.json").write_text(json.dumps({"title": title}))
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        assert {g["title"] for g in view(c)["games"]} == set(titles)

        def found(q):
            page = c.get("/api/v1/library", params={"page": 0, "q": q}).json()
            assert page["matched"] == len(page["games"])
            assert page["total"] == len(titles)
            return {titles.index(g["title"]) for g in page["games"]}

        for q in ("pokemon", "POKÉMON", "Pokémon", "poke\u0301mon"):
            assert found(q) == {0, 1, 2}
        for q in ("smorrebrod", "SMØRREBRØD", "aeon", "æon"):
            assert found(q) == {3}
        for q in ("lodz", "ŁÓDŹ", "strasse", "STRAẞE", "straße"):
            assert found(q) == {4}
        # Marks that make another letter still count, however they are encoded.
        assert found("ガンバ") == found("カ\u3099") == {5}
        assert found("カ") == {6}
        assert found("각") == {7} and found("가") == set()
        assert found("елка") == found("ЁЛКА") == {8}
        assert found("οδος") == {9}
        # Punctuation is compared as typed, and wildcards are plain text.
        assert found("b & c-3: it's") == {10}
        assert found("ab c") == found("ab and c") == set()
        assert found("%_") == {11}
        assert found("pokémons") == set()
        assert found("") == set(range(len(titles)))


def test_search_pages_with_accents(folder):
    for i in range(45):
        (folder / f"Pok{'é' if i % 2 else 'e'}mon {i:02d}.gb").write_text(str(i))
    (folder / "Other.gb").write_text("other")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        assert view(c)["total"] == 46
        pages = [
            c.get("/api/v1/library", params={"page": n, "q": "POKÉMON"}).json()
            for n in range(3)
        ]
        assert [len(p["games"]) for p in pages] == [40, 5, 0]
        assert {p["matched"] for p in pages} == {45}
        assert len({g["id"] for p in pages for g in p["games"]}) == 45


def test_accented_titles_sort_with_their_plain_letter(folder):
    titles = ["apple", "Éclair", "eclipse", "Étoile", "Fog", "Øre", "Zebra"]
    # Enough to fill a page, all between the accented ones and Z.
    titles[5:5] = [f"Moon {i:02d}" for i in range(40)]
    for i, title in enumerate(reversed(titles)):
        (folder / f"{i}.gb").write_text(title)
        (folder / f"{i}.gb.json").write_text(json.dumps({"title": title}))
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        games = view(c)["games"]
        assert [g["title"] for g in games] == titles
        for sort in ("title", "platform"):
            pages = [
                c.get("/api/v1/library", params={"page": n, "sort": sort}).json()
                for n in (0, 1)
            ]
            assert [g["title"] for p in pages for g in p["games"]] == titles
        made = {"name": "All", "games": [g["id"] for g in games]}
        shelf = c.post("/api/v1/collections", json=made).json()["id"]
        contents = c.get(f"/api/v1/collections/{shelf}").json()["contents"]
        assert [g["title"] for g in contents] == titles


def test_device_lifecycle(folder, monkeypatch, signer):
    import secrets

    rom = folder / "Moon.gb"
    rom.write_bytes(b"0123456789")
    bios = folder.parent / ".retroharbor" / "bios"
    (bios / "dc").mkdir(parents=True)
    (bios / "dc" / "boot.bin").write_bytes(b"synthetic firmware")
    (bios / "bad.bin").write_bytes(b"not what the owner listed")
    (bios.parent / "checksums.json").write_text('{"bad.bin": "%s"}' % ("0" * 64))
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        game = view(c)["games"][0]["id"]
        collection = c.post(
            "/api/v1/collections", json={"name": "Handheld", "games": [game]}
        ).json()["id"]
    url = "https://games.example.org"
    monkeypatch.setenv("PUBLIC_URL", url)
    with client(url) as c:
        c.post("/api/v1/auth/login", json=AUTH)

        def pair():
            return c.post("/api/v1/pairing").json()["code"]

        device_key = signer()

        def enroll(code):
            return c.post(
                "/api/v1/agent/enroll",
                json={"name": "Pocket", "code": code, "key": device_key.public},
            )

        code = pair()
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            db.execute("update pairing set expires=0")
        assert enroll(code).status_code == 403
        code = pair()
        key = enroll(code).json()["id"]
        device_key.device = key
        assert enroll(code).json()["id"] == key, "retry returns the pending device"
        agent = "/api/v1/agent/"
        device = "/api/v1/devices/" + key + "/"
        assert c.get(agent + "manifest", auth=device_key).status_code == 403
        assert c.post(device + "access/approve").is_success
        assert (
            c.post(
                agent + "heartbeat",
                auth=device_key,
                json={"version": "1", "free": 1000},
            ).json()["id"]
            == key
        )
        assert (
            c.post(device + "assign", json={"collection": collection}).json()[
                "revision"
            ]
            == 1
        )
        manifest = c.get(agent + "manifest", auth=device_key)
        assert (
            c.get(
                agent + "manifest",
                headers={"If-None-Match": manifest.headers["etag"]},
                auth=device_key,
            ).status_code
            == 304
        )
        firmware = [a for a in manifest.json()["assets"] if a["kind"] == "bios"]
        assert [a["name"] for a in firmware] == ["dc/boot.bin"], "conflicts stay home"
        assert firmware[0]["game"] == game, "agents refuse assets without a game"
        body = c.get(agent + "assets/" + firmware[0]["id"], auth=device_key).content
        assert body == b"synthetic firmware"
        target = agent + "files/" + manifest.json()["files"][0]["id"]
        assert c.get(target).status_code == 401
        assert c.get(agent + "files/unknown", auth=device_key).status_code == 404
        data = c.get(target, headers={"Range": "bytes=3-6"}, auth=device_key)
        assert data.status_code == 206 and data.content == b"3456"
        assert (
            c.get(target, headers={"Range": "bytes=30-"}, auth=device_key).status_code
            == 416
        )
        assert c.get("/api/v1/devices").json()[0]["applied"] == 0
        reason = "native platform directory is missing\x1b[31m" + "!" * 300
        assert c.post(
            agent + "report",
            auth=device_key,
            json={"revision": 1, "status": "failed", "detail": reason},
        ).is_success
        shown = c.get("/api/v1/devices").json()[0]["report_detail"]
        assert shown.startswith("native platform directory is missing[31m!")
        assert len(shown) == 240, "printable and short"
        for _ in range(2):
            assert c.post(
                agent + "report",
                auth=device_key,
                json={"revision": 1, "status": "applied"},
            ).is_success
        assert c.get("/api/v1/devices").json()[0]["report_detail"] == ""
        assert c.get("/api/v1/devices").json()[0]["applied"] == 1
        (folder / "Star.gb").write_bytes(b"another synthetic game")
        c.post("/api/v1/scan")
        star = next(g["id"] for g in view(c)["games"] if g["title"] == "Star")
        edit = f"/api/v1/collections/{collection}"
        assert c.post(edit, json={"name": "Renamed"}).is_success
        assert c.get("/api/v1/devices").json()[0]["revision"] == 1, "a rename alone"
        assert c.post(edit, json={"add": [star]}).is_success
        device_row = c.get("/api/v1/devices").json()[0]
        assert (device_row["revision"], device_row["report"]) == (2, "queued")
        paths = [
            f["path"]
            for f in c.get(agent + "manifest", auth=device_key).json()["files"]
        ]
        assert paths == ["gb/Moon.gb", "gb/Star.gb"], "the edit reached the device"
        # Renaming a file in the library must not change what a handheld has.
        (folder / "Star.gb").rename(folder / "Star (USA).gb")
        c.post("/api/v1/scan")
        view(c)
        assert c.post(edit, json={"name": "Again", "add": [star]}).is_success
        listed = c.get(agent + "manifest", auth=device_key).json()
        assert [f["path"] for f in listed["files"]] == ["gb/Moon.gb", "gb/Star.gb"]
        assert listed["revision"] == 2
        moved = c.get(agent + "files/" + listed["files"][1]["id"], auth=device_key)
        assert moved.content == b"another synthetic game"
        emptied = c.post(edit, json={"remove": [game, star]})
        assert emptied.is_success, "a handheld may be left without games"
        assert c.get(agent + "manifest", auth=device_key).json()["files"] == []
        assert c.post(edit, json={"add": [game, star]}).is_success
        c.post(device + "assign", json={"collection": collection})
        moon = c.get(agent + "manifest", auth=device_key).json()["files"][0]
        assert moon["path"] == "gb/Moon.gb"
        target = agent + "files/" + moon["id"]  # assignments issue new file IDs
        import hashlib

        upload = agent + "saves/" + game + "/" + secrets.token_hex() + "?name=Moon.sav"
        headers = {"x-content-sha256": hashlib.sha256(b"good").hexdigest()}
        assert (
            c.post(upload, headers=headers, auth=device_key, content=b"go").status_code
            == 422
        )
        assert not c.get("/api/v1/saves").json()["versions"]
        for _ in range(2):
            assert c.post(
                upload, headers=headers, auth=device_key, content=b"good"
            ).is_success
        assert len(c.get("/api/v1/saves").json()["versions"]) == 1
        assert (
            c.post(upload, headers=headers, auth=device_key, content=b"bad").status_code
            == 422
        )
        assert c.get("/api/v1/saves").json()["versions"][0]["size"] == 4
        snapshot = c.get("/api/v1/saves").json()["versions"][0]["id"]
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            db.execute("insert into people(id,name,role) values(1,'test','child')")
            db.execute(
                "insert into devices(id,person,state) values('different',1,'approved')"
            )
            db.execute(
                "insert into desired(device,id,game) values('different','file',?)",
                (game,),
            )
        assert c.post(f"/api/v1/saves/{snapshot}/restore/different").status_code == 403
        restore_url = f"/api/v1/saves/{snapshot}/restore/{key}"
        first = c.post(restore_url).json()["id"]
        for _ in range(2):
            assert c.post(agent + f"restores/{first}/ack", auth=device_key).is_success
        pending = c.post(restore_url).json()["id"]
        rom.unlink()
        rom.symlink_to(folder.parents[1] / "data/app.db")
        assert c.get(target, auth=device_key).status_code == 409
        assert c.post(device + "assign", json={"collection": None}).is_success
        assert c.get(target, auth=device_key).status_code == 404
        assert (
            c.post(agent + f"restores/{pending}/ack", auth=device_key).status_code
            == 404
        )
        assert c.get("/api/v1/saves").json()["restores"][0]["state"] == "queued"
        assert (
            c.post(
                agent + "report",
                auth=device_key,
                json={"revision": 1, "status": "applied"},
            ).status_code
            == 409
        )
        new = signer()
        new.device = key
        legacy = {"token": secrets.token_hex()}
        assert c.post(agent + "rotate", auth=device_key, json=legacy).status_code == 422
        assert c.post(
            agent + "rotate", auth=device_key, json={"key": new.public}
        ).is_success
        assert c.get(agent + "manifest", auth=device_key).status_code == 401
        assert c.get(agent + "manifest", auth=new).is_success
        assert c.post(device + "access/revoke").is_success
        assert c.get(agent + "manifest", auth=new).status_code == 401
        assert c.post(device + "access/approve").status_code == 409


def test_sidecars_and_firmware(folder):
    import json

    rom = folder / "File.gb"
    rom.write_bytes(b"synthetic")
    sidecar = folder / "File.gb.json"
    sidecar.write_text('{"title":"My title","genre":"Puzzle"}')
    bios = folder.parent / ".retroharbor" / "bios" / "gb"
    bios.mkdir(parents=True)
    (bios / "a.bin").write_bytes(b"unexpected")
    (bios.parent / "scph.bin").write_bytes(b"unlisted")
    (bios.parents[1] / "checksums.json").write_text(
        json.dumps({"gb/a.bin": "0" * 64, "gb/b.bin": "1" * 64})
    )
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        result = view(c)
        assert [(v["name"], v["state"]) for v in result["firmware"]] == [
            ("gb/a.bin", "conflict"),
            ("gb/b.bin", "missing"),
            ("scph.bin", "available"),
        ]
        assert result["total"] == 1 and result["games"][0]["title"] == "My title"
        assert result["games"][0]["genre"] == "Puzzle"
        assert result["games"][0]["shelves"] == []
        sidecar.write_text("invalid")
        (bios.parents[1] / "checksums.json").write_text("invalid")
        c.post("/api/v1/scan")
        kept = view(c)
        assert kept["job"]["state"] == "complete"
        assert list(reasons(kept)) == [".retroharbor/checksums.json", "gb/File.gb.json"]
        assert kept["games"] == result["games"]
        assert kept["firmware"] == result["firmware"]


def test_family_boundaries(folder):
    (folder / "Shared.gb").write_bytes(b"game")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        admin = c.cookies.get("session")
        c.post("/api/v1/scan")
        game = view(c)["games"][0]["id"]
        shelf = c.post(
            "/api/v1/collections", json={"name": "Everyone", "games": [game]}
        ).json()["id"]

        def login(name):
            assert c.post("/api/v1/auth/login", json={**AUTH, "name": name}).is_success

        def parent():
            c.cookies.clear()
            c.cookies.set("session", admin)

        ids = [
            c.post("/api/v1/people", json={**AUTH, "name": name, "role": role}).json()[
                "id"
            ]
            for name, role in [("small", "child"), ("big", "standard")]
        ]
        a, b = ids
        shared = c.post(
            "/api/v1/share", json={"people": ids, "title": "Future"}
        ).json()["offers"][0]
        other = c.post(
            "/api/v1/share", json={"people": [b], "title": "Unshared"}
        ).json()["offers"][0]
        owned = c.post(
            "/api/v1/share", json={"people": [a], "collection": shelf}
        ).json()["offers"][0]
        c.cookies.clear()
        login("small")
        child = c.cookies.get("session")
        assert c.get("/api/v1/session").json()["role"] == "child"
        for route in ["family", "saves", "firmware", "find", "wants", "inbox"]:
            assert c.get("/api/v1/" + route).status_code == 403
        for route in ["scan", "pairing", f"requests/{a}/{shared}/approved"]:
            assert c.post("/api/v1/" + route).status_code == 403
        assert c.post(f"/api/v1/player/{other}/request").status_code == 403
        assert c.get(f"/api/v1/player/{other}/cover").status_code == 403
        assert c.get(f"/api/v1/player/{owned}/cover").status_code == 404
        mine = c.get("/api/v1/player").json()
        assert mine["daily"] is None and not mine["extended"]
        assert {x["cover"] for x in mine["choices"]} == {0}
        assert c.post(
            f"/api/v1/player/{owned}/favorite", json={"name": "Mine"}
        ).is_success
        for offer in [shared, owned, shared]:
            assert c.post(f"/api/v1/player/{offer}/request").is_success
        login("big")
        assert c.get("/api/v1/player").json()["favorites"] == []
        assert c.post(f"/api/v1/player/{shared}/request").is_success
        parent()
        assert len(c.get("/api/v1/family").json()["requests"]) == 3
        for offer in [shared, owned]:
            assert c.post(f"/api/v1/requests/{a}/{offer}/approved").is_success
        c.cookies.clear()
        login("big")
        assert (
            next(
                x
                for x in c.get("/api/v1/player").json()["choices"]
                if x["id"] == shared
            )["status"]
            == "pending"
        )
        parent()
        assert c.post(f"/api/v1/requests/{b}/{shared}/approved").is_success
        assert len(c.get("/api/v1/family").json()["waiting"]) == 1
        assert c.post(f"/api/v1/fulfillment/{shared}", json={"game": game}).is_success
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            db.execute(
                "insert into devices(id,name,state) values('pocket','Pocket','pending')"
            )
        assert c.post("/api/v1/devices/pocket/access/approve").is_success
        assert c.post("/api/v1/devices/pocket/owner", json={"person": a}).is_success
        assert c.post(
            "/api/v1/devices/pocket/assign", json={"collection": shelf}
        ).is_success
        assert c.post(f"/api/v1/people/{a}/disable").is_success
        assert c.get("/api/v1/devices").json()[0]["state"] == "revoked"
        c.cookies.clear()
        c.cookies.set("session", child)
        assert c.get("/api/v1/player").status_code == 401


def test_rating_policy(folder):
    (folder / "Test.gb").write_bytes(b"test")
    (folder / "Test.gb.json").write_text('{"title":"Test","rating":"T"}')
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        game = view(c)["games"][0]["id"]
        shelf = c.post(
            "/api/v1/collections", json={"name": "Test", "games": [game]}
        ).json()["id"]
        account = {**AUTH, "name": "kid"}
        person = c.post("/api/v1/people", json={**account, "role": "child"}).json()[
            "id"
        ]
        offer = c.post(
            "/api/v1/share", json={"people": [person], "collection": shelf}
        ).json()["offers"][0]
        for rules, visible in [
            ({}, False),
            ({"esrb": "T"}, True),
            ({"allow": [game]}, True),
            ({"allow": [game], "deny": [game]}, False),
        ]:
            assert c.post(f"/api/v1/policies/{person}", json=rules).is_success
            c.post("/api/v1/auth/login", json=account)
            assert bool(c.get("/api/v1/player").json()["choices"]) == visible
            assert c.post(f"/api/v1/player/{offer}/request").is_success == visible
            assert c.post(f"/api/v1/policies/{person}/extend").status_code == 403
            c.post("/api/v1/auth/login", json=AUTH)


def test_integrations(folder, monkeypatch, tmp_path):
    import hashlib

    from scripts import notify

    origin = "https://games.example.org"
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        assert c.get("/api/v1/integrations/events").status_code == 404
    monkeypatch.setenv("PUBLIC_URL", origin)
    event = "e" * 48
    importer = "i" * 48
    for name, value in [("EVENT", event), ("IMPORT", importer)]:
        monkeypatch.setenv(
            name + "_TOKEN_SHA256", hashlib.sha256(value.encode()).hexdigest()
        )
    with client(origin) as c:
        prefix = "/api/v1/integrations/"
        auth = {"Authorization": "Bearer " + event}
        other = {"Authorization": "Bearer " + importer}
        assert c.post(prefix + "rescan", headers=auth).status_code == 401
        assert c.post(prefix + "rescan", headers=other).status_code == 202
        assert c.post(prefix + "rescan", headers=other).status_code == 429
        assert c.get(prefix + "waiting", headers=auth).status_code == 401
        assert c.get(prefix + "events", headers=other).status_code == 401
        assert c.get("/api/v1/library", headers=other).status_code == 401
        c.post("/api/v1/auth/login", json=AUTH)
        view(c)
        entries = c.get(prefix + "events", headers=auth).json()
        assert set(entries[0]) == {"id", "kind", "created"}
        assert (
            c.get(
                prefix + "events?after=" + str(entries[-1]["id"]), headers=auth
            ).json()
            == []
        )
    cursor = tmp_path / "cursor"

    def fake(url, method, headers, body=None):
        if method == "GET":
            return b'[{"id":1,"kind":"save.verified","created":1,"private":"secret"}]'
        assert "Authorization" not in headers and b"secret" not in body
        raise RuntimeError("outage")

    monkeypatch.setattr(notify, "exchange", fake)
    with pytest.raises(RuntimeError):
        notify.deliver(cursor, origin, event, "https://example.org")
    assert not cursor.exists()


def test_household_theme(folder):
    with client() as c:
        assert c.get("/api/v1/session").json()["theme"] == "harbor"
        assert c.post("/api/v1/theme", json={"theme": "cartridge"}).status_code == 401
        c.post("/api/v1/auth/setup", json=AUTH)
        assert c.post("/api/v1/theme", json={"theme": "neon"}).status_code == 422
        assert c.post("/api/v1/theme", json={"theme": "cartridge"}).json() == {
            "theme": "cartridge"
        }
        c.post("/api/v1/people", json={**AUTH, "name": "kid", "role": "child"})
        c.cookies.clear()
        assert c.get("/api/v1/session").json()["theme"] == "cartridge"
        c.post("/api/v1/auth/login", json={**AUTH, "name": "kid"})
        assert c.get("/api/v1/session").json()["theme"] == "cartridge"
        assert c.post("/api/v1/theme", json={"theme": "harbor"}).status_code == 403
    with sqlite3.connect(folder.parent.parent / "data" / "app.db") as db:
        assert db.execute(
            "select 1 from audit where event='theme cartridge'"
        ).fetchone()
