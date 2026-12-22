import hashlib
import sqlite3

import pytest

from server import inbox
from tests.test_api import AUTH, client, folder, view  # noqa: F401
from tests.test_find import KEYS, fake


def row(key, name, platforms=(33,)):
    return [{"id": key, "name": name, "platforms": list(platforms)}]


@pytest.fixture
def gb(request, monkeypatch):
    path = request.getfixturevalue("folder")
    (path.parent / "snes").mkdir()
    # Delivery runs when a test asks for it, not on the worker's timer.
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop: None)
    return path


def data(gb):
    return sqlite3.connect(gb.parents[1] / "data/app.db")


def setup(c):
    c.post("/api/v1/auth/setup", json=AUTH)
    c.post("/api/v1/igdb/credentials", json=KEYS)


def scan(c):
    c.post("/api/v1/scan")
    return {g["title"]: g for g in view(c)["games"]}


def states(c):
    return {w["name"]: w["state"] for w in c.get("/api/v1/wants").json()["items"]}


def test_wanted_game_is_ticked_off_and_sent_once(gb, monkeypatch):
    fake(monkeypatch, row(7, "The Moon"))
    (gb / "Star.gb").write_bytes(b"synthetic star")
    with client() as c:
        assert c.get("/api/v1/wants").status_code == 401
        setup(c)
        star = scan(c)["Star"]["id"]
        shelf = c.post(
            "/api/v1/collections", json={"name": "Pocket", "games": [star]}
        ).json()["id"]
        with data(gb) as db:
            db.execute(
                "insert into devices(id,name,token,state,collection,revision) "
                "values('d','Purple','t','approved',?,1)",
                (shelf,),
            )
        assert c.post("/api/v1/wants", json={"id": 7}).status_code == 201
        assert c.post("/api/v1/wants", json={"id": 7}).is_success, "twice is fine"
        assert c.get("/api/v1/find").json()["games"][0]["wanted"]
        arrival = "/api/v1/wants/7/arrival"
        assert c.post(arrival, json={"collection": 99}).status_code == 404
        assert c.post(arrival, json={"collection": shelf}).is_success
        listed = c.get("/api/v1/wants").json()
        assert listed["collections"][0]["devices"] == ["Purple"]
        assert states(c) == {"The Moon": "waiting"}

        (gb / "Moon, The (USA).gb").write_bytes(b"synthetic moon")
        moon = scan(c)["Moon, The (USA)"]["id"]
        assert states(c) == {"The Moon": "arrived"}
        c.post(arrival, json={"collection": shelf})  # delivers at once
        assert states(c) == {"The Moon": "sent"}
        assert set(view(c)["collections"][0]["games"]) == {star, moon}
        with data(gb) as db:
            assert db.execute("select revision from devices").fetchone() == (2,)
            files = {p for (p,) in db.execute("select path from desired")}
            assert files == {"gb/Star.gb", "gb/Moon, The (USA).gb"}
            assert db.execute(
                "select count(*) from audit where event like 'wanted game%'"
            ).fetchone() == (1,)

        c.post(f"/api/v1/collections/{shelf}", json={"remove": [moon]})
        assert c.post(arrival, json={"collection": shelf}).status_code == 404
        assert view(c)["collections"][0]["games"] == [star], "not put back"
        assert c.post("/api/v1/wants/7/remove", json={}).is_success
        assert states(c) == {}
        assert (gb / "Moon, The (USA).gb").exists()


def test_a_want_for_one_system_ignores_other_systems(gb, monkeypatch):
    fake(monkeypatch, row(7, "Moon", (33, 19)))
    (gb / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        setup(c)
        game = scan(c)["Moon"]["id"]
        with data(gb) as db:
            db.execute(
                "insert into igdb(game,state,match) values(?,'matched',7)", (game,)
            )
        bad = {"id": 7, "system": "nes"}
        assert c.post("/api/v1/wants", json=bad).status_code == 404
        c.post("/api/v1/wants", json={"id": 7, "system": "snes"})
        assert states(c) == {"Moon": "waiting"}, "only on Game Boy so far"
        (gb.parent / "snes" / "Moon.sfc").write_bytes(b"synthetic snes moon")
        scan(c)
        assert states(c) == {"Moon": "arrived"}
        fake(monkeypatch, row(8, "Fog", (6,)))
        assert c.post("/api/v1/wants", json={"id": 8}).status_code == 409


def test_waits_for_details_and_reports_refusals(gb, monkeypatch):
    fake(monkeypatch, row(7, "Moon"))
    (gb / "Moon.gb").write_bytes(b"synthetic moon")
    with client() as c:
        setup(c)
        game = scan(c)["Moon"]["id"]
        shelf = c.post("/api/v1/collections", json={"name": "Pocket", "games": []})
        shelf = shelf.json()["id"]
        with data(gb) as db:
            db.execute(
                "insert into inbox(name,stamp,size,sha,state) "
                "select 'Moon.gb','',1,sha,'filed' from files"
            )
        c.post("/api/v1/wants", json={"id": 7})
        choose = lambda: c.post(  # noqa: E731
            "/api/v1/wants/7/arrival", json={"collection": shelf}
        )
        choose()
        assert states(c) == {"Moon": "arrived"}, "its details are still coming"

        def refuse(*_):
            raise inbox.HTTPException(409, "Not allowed for this player")

        with data(gb) as db:
            db.execute("insert into igdb(game,state) values(?,'none')", (game,))
        with monkeypatch.context() as m:
            m.setattr("server.wants.devices.resync", refuse)
            choose()
        [want] = c.get("/api/v1/wants").json()["items"]
        assert want["state"] == "arrived"
        assert want["detail"] == "Not allowed for this player"
        assert view(c)["collections"][0]["games"] == [], "a refusal changes nothing"
        choose()
        [want] = c.get("/api/v1/wants").json()["items"]
        assert (want["state"], want["detail"]) == ("sent", "")


def test_a_token_reads_only_the_want_list(gb, monkeypatch):
    fake(monkeypatch, row(7, "Moon"))
    url = "/api/v1/integrations/wants"
    token = "w" * 48
    auth = {"Authorization": "Bearer " + token}
    with client() as c:
        setup(c)
        c.post("/api/v1/wants", json={"id": 7})
        assert c.get(url, headers=auth).status_code == 404, "off by default"
    origin = "https://games.example.org"
    monkeypatch.setenv("PUBLIC_URL", origin)
    monkeypatch.setenv("WANTS_TOKEN_SHA256", hashlib.sha256(token.encode()).hexdigest())
    with client(origin) as c:
        assert c.get(url).status_code == 401
        wrong = {"Authorization": "Bearer " + "x" * 48}
        assert c.get(url, headers=wrong).status_code == 401
        moon = {
            "id": 7,
            "name": "Moon",
            "year": None,
            "systems": ["Game Boy"],
            "state": "waiting",
        }
        assert c.get(url, headers=auth).json() == [moon]
        assert c.get(url + "?state=waiting", headers=auth).json() == [moon]
        assert c.get(url + "?state=sent", headers=auth).json() == []
        assert c.get(url + "?state=other", headers=auth).status_code == 422
        for path in ("wants", "library", "integrations/events"):
            reply = c.get("/api/v1/" + path, headers=auth)
            assert reply.status_code in (401, 404), path
        assert (
            c.post("/api/v1/wants/7/remove", json={}, headers=auth).status_code == 401
        )
