import io
import json
import sqlite3
import time
from http.client import RemoteDisconnected
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from server import igdb, inbox
from tests.test_api import AUTH, check_inbox, client, folder, view  # noqa: F401

COVER = (Path(__file__).parents[1] / "web/public/icon192.png").read_bytes()
GAMES = {
    "Moon": [
        {"id": 4, "name": "Moon", "first_release_date": 1704067200},
        {"id": 1, "name": "Moon", "first_release_date": 646790400},
    ],
    "Ocean - Blue Version": [{"id": 5, "name": "Océan Blue Version"}],
    "Bay, The - Lights": [{"id": 6, "name": "The Bay: Lights"}],
    "Star": [
        {"id": 2, "name": "Star Quest", "first_release_date": 678326400},
        {"id": 3, "name": "Star Run"},
    ],
}
SHOT = b"\xff\xd8\xff synthetic jpeg "
DETAILS = {
    "name": "Moon",
    "summary": "A synthetic test game.",
    "first_release_date": 646790400,
    "genres": [{"name": "Puzzle"}, {"name": "Adventure"}, {"name": "Arcade"}],
    "cover": {"image_id": "co1abc"},
    "involved_companies": [
        {"id": 9, "publisher": True, "company": {"name": "Regional Co"}},
        {"id": 3, "developer": True, "company": {"name": "Tide Works"}},
        {"id": 4, "publisher": True, "company": {"name": "Harbor"}},
    ],
    "multiplayer_modes": [{"offlinemax": 2}],
}


def rated(organization, name):
    return {
        "organization": {"name": organization},
        "rating_category": {"rating": name},
    }


RATED = {
    "1": [rated("PEGI", "Seven"), rated("ESRB", "T"), rated("CERO", "A")],
    "5": [rated("PEGI", "12"), {"id": 4}],
}


def fake(monkeypatch, shots=(), broken=()):
    searches = []

    def http(url, body=None, headers=None):
        if url.startswith(igdb.TOKEN_URL):
            assert "client_secret=synthetic0secret" in url
            return b'{"access_token":"token","expires_in":3600}'
        if "/t_720p/" in url:
            image = url.rsplit("/", 1)[1].removesuffix(".jpg")
            if image in broken:
                raise igdb.Failed("IGDB answered 404.")
            return b"<html>" if image == "scpage" else SHOT + image.encode()
        if url.startswith("https://images.igdb.com/"):
            assert url.endswith("/t_cover_big/co1abc.png")
            return COVER
        assert headers["Authorization"] == "Bearer token"
        text = body.decode()
        if url.endswith("/platforms"):
            return b'[{"id":33,"slug":"gb"}]'
        if text.startswith("fields age_ratings"):
            ids = text.split("(")[1].split(")")[0].split(",")
            return json.dumps(
                [{"id": int(x), "age_ratings": RATED.get(x, [])} for x in ids]
            ).encode()
        if text.startswith("fields screenshots.image_id;"):
            ids = text.split("(")[1].split(")")[0].split(",")
            images = [{"id": 1, "image_id": x} for x in shots]
            return json.dumps(
                [{"id": int(x), "screenshots": images} for x in ids]
            ).encode()
        if "where id =" in text:
            game = int(text.rsplit("=", 1)[1].strip(" ;"))
            return json.dumps([dict(DETAILS, id=game)]).encode()
        title = text.split('"')[1]
        searches.append(title)
        assert "where platforms = (33)" in text
        return json.dumps(GAMES.get(title, [])).encode()

    monkeypatch.setattr(igdb, "http", http)
    monkeypatch.setattr(igdb, "PAUSE", 0)
    return searches


def wait(c):
    for _ in range(100):
        state = c.get("/api/v1/igdb").json()
        if not state["running"]:
            return state
        time.sleep(0.05)
    raise AssertionError("IGDB lookup did not finish")


def test_matches_games_and_keeps_the_owners_metadata(folder, monkeypatch):  # noqa: F811
    searches = fake(monkeypatch)
    names = ["Moon.gb", "Star (USA).gb", "Lamp.gb", "Fog.gb"]
    names += ["Ocean - Blue Version (USA).gb", "Bay, The - Lights (USA).gb"]
    for name in names:
        (folder / name).write_bytes(b"synthetic rom " + name.encode())
    (folder / "Lamp.gb.json").write_text('{"title": "My Lamp"}')
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        view(c)
        assert c.post("/api/v1/igdb/match").status_code == 409, "needs credentials"
        bad = {"client_id": "synthetic0id", "client_secret": "x"}
        assert c.post("/api/v1/igdb/credentials", json=bad).status_code == 422
        form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
        assert c.post("/api/v1/igdb/credentials", json=form).is_success
        assert c.post("/api/v1/igdb/match").status_code == 202
        state = wait(c)
        assert state["error"] == ""
        assert sorted(searches) == [
            "Bay, The - Lights",
            "Fog",
            "Moon",
            "Ocean - Blue Version",
            "Star",
        ], "sidecars win; tags dropped"
        assert state["counts"] == {"matched": 3, "none": 1, "review": 1}
        [review] = state["review"]
        assert [x["name"] for x in review["candidates"]] == ["Star Quest", "Star Run"]
        target = "/api/v1/igdb/review/" + review["game"]
        assert c.post(target, json={"match": 9}).status_code == 400
        assert c.post(target, json={"match": 2}).json() == {"state": "matched"}
        games = {g["title"]: g for g in view(c)["games"]}
        assert set(games) == {"Moon", "My Lamp", "Fog"}, "Star now reads Moon too"
        assert games["Moon"]["cover"] and not games["My Lamp"]["cover"]
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            matched = dict(db.execute("select match,count(*) from igdb group by match"))
            meta = json.loads(
                db.execute("select body from media where name='igdb.json'").fetchone()[
                    0
                ]
            )
        assert matched[1] == 1 and 4 not in matched, "the earliest of two exact names"
        assert matched[5] == matched[6] == 1, "accents and moved articles match"
        assert meta["genre"] == "Puzzle, Adventure"
        assert (meta["developer"], meta["publisher"]) == (
            "Tide Works",
            "Harbor, Regional Co",
        )
        wait(c)
        c.post("/api/v1/igdb/match")
        assert wait(c)["counts"]["matched"] == 4, "answered games are not looked up"
        assert len(searches) == 5
        (folder / "Moon.gb.json").write_text('{"title": "Moon, Edited"}')
        c.post("/api/v1/scan")
        titles = {g["title"] for g in view(c)["games"]}
        assert "Moon, Edited" in titles, "a sidecar added later replaces IGDB data"
        assert c.post("/api/v1/igdb/forget").is_success
        assert not c.get("/api/v1/igdb").json()["configured"]


def test_age_ratings_decide_what_a_child_sees(folder, monkeypatch):  # noqa: F811
    fake(monkeypatch)
    for name in ("Moon.gb", "Ocean - Blue Version.gb", "Fog.gb", "Lamp.gb"):
        (folder / name).write_bytes(b"synthetic " + name.encode())
    (folder / "Lamp.gb.json").write_text('{"title": "Lamp", "rating": "E"}')
    form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
    limits = {"esrb": "T", "pegi": "7", "unknown": False}
    kids = {
        "open": (None, {"Moon", "Lamp", "Fog", "Ocean"}),
        "strict": ({"esrb": "E", "pegi": "3"}, {"Lamp"}),
        "teen": (limits, {"Moon", "Lamp"}),
        "unrated": ({**limits, "unknown": True}, {"Moon", "Lamp", "Fog"}),
    }

    def seen(c):
        return {"Ocean" if g["id"] == ocean else g["title"] for g in view(c)["games"]}

    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        ocean = next(g["id"] for g in view(c)["games"] if "Ocean" in g["title"])
        c.post("/api/v1/igdb/credentials", json=form)
        c.post("/api/v1/igdb/match")
        assert wait(c)["error"] == ""
        family = c.get("/api/v1/family").json()
        assert (family["games"], family["unrated"]) == (4, 1)
        # A database from before ratings were kept fills them at the next lookup.
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            db.execute("update igdb set rating=null")
        assert c.get("/api/v1/family").json()["unrated"] == 3
        c.post("/api/v1/igdb/match")
        wait(c)
        ratings = {g["title"]: g["rating"] for g in view(c)["games"]}
        assert ratings["Lamp"] == "E" and ratings["Fog"] == ""
        assert sorted(g["rating"] for g in view(c)["games"]) == ["", "12", "E", "T"]
        bad = {**AUTH, "name": "bad", "role": "child", "rules": {"esrb": "X"}}
        assert c.post("/api/v1/people", json=bad).status_code == 422
        for name, (rules, _) in kids.items():
            body = {**AUTH, "name": name, "role": "child", "rules": rules}
            assert c.post("/api/v1/people", json=body).is_success
        assert len(c.get("/api/v1/policies").json()) == 3, "open needs no rules"
        for name, (_, expected) in kids.items():
            c.post("/api/v1/auth/login", json={**AUTH, "name": name})
            assert seen(c) == expected, name


def test_screenshots_are_kept_and_fetched_for_earlier_matches(folder, monkeypatch):  # noqa: F811
    broken = ["sc2"]
    shots = ["sc3", "sc1", "sc2", "../bad", "scpage", *(f"x{i}" for i in range(20))]
    fake(monkeypatch, shots, broken)
    (folder / "Moon.gb").write_bytes(b"synthetic moon")
    form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/scan")
        game = view(c)["games"][0]
        assert game["screenshots"] == []
        c.post("/api/v1/igdb/credentials", json=form)
        c.post("/api/v1/igdb/match")
        state = wait(c)
        assert state["error"] == "" and state["screenshots_waiting"] == 1
        url = "/api/v1/games/" + game["id"]
        names = c.get(url).json()["screenshots"]
        assert names[:2] == ["sc3", "sc1"], "in IGDB's order, without the broken one"
        assert "../bad" not in names and "scpage" not in names
        broken.clear()
        c.post("/api/v1/igdb/match")
        assert wait(c)["screenshots_waiting"] == 0
        names = view(c)["games"][0]["screenshots"]
        assert names[:3] == ["sc3", "sc1", "sc2"]
        assert len(names) == igdb.SHOTS - 1, "a page that is not a picture is skipped"
        reply = c.get(url + "/screenshots/sc1")
        assert reply.content == SHOT + b"sc1"
        assert reply.headers["content-type"] == "image/jpeg"
        assert c.get(url + "/screenshots/nope").status_code == 404
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            kinds = db.execute("select kind from media order by kind").fetchall()
        assert kinds == [("json",), ("png",)], "handhelds are not sent screenshots"
        c.cookies.clear()
        assert c.get(url + "/screenshots/sc1").status_code == 401


def test_all_clients_share_one_request_rate(monkeypatch):
    sent = []

    def http(url, body=None, headers=None):
        if url.startswith(igdb.TOKEN_URL):
            return b'{"access_token":"token","expires_in":3600}'
        sent.append(time.monotonic())
        return b"[]"

    monkeypatch.setattr(igdb, "http", http)
    monkeypatch.setattr(igdb, "PAUSE", 0.05)

    def work():
        client = igdb.Client("synthetic0id", "synthetic0secret")
        for _ in range(4):
            client.query("games", "fields id;")

    threads = [Thread(target=work) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(sent) == 8
    assert max(sent) - min(sent) >= 0.3, "two clients together keep the pace"


def test_environment_credentials_win(folder, monkeypatch):  # noqa: F811
    monkeypatch.setenv("IGDB_CLIENT_ID", " synthetic-env-id ")
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        status = c.get("/api/v1/igdb").json()
        assert not status["configured"] and not status["managed"], "both are needed"
        monkeypatch.setenv("IGDB_CLIENT_SECRET", "synthetic-env-secret")
        text = c.get("/api/v1/igdb").text
        assert '"configured":true,"managed":true' in text
        assert "synthetic-env" not in text
        assert c.post("/api/v1/igdb/forget").status_code == 409
        form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
        assert c.post("/api/v1/igdb/credentials", json=form).status_code == 409


def network(monkeypatch, trouble):
    """The scripted IGDB behind the real HTTP code. `trouble` gets each request's
    address and text, and returns an HTTP status, an error or an answer to give
    in its place, or None. Returns the titles searched for."""
    real = igdb.http
    searches = fake(monkeypatch)
    scripted = igdb.http

    def urlopen(request, timeout):
        url, text = request.full_url, (request.data or b"").decode()
        found = trouble(url, text)
        if isinstance(found, int):
            raise HTTPError(url, found, "synthetic", None, None)
        if isinstance(found, Exception):
            raise found
        if found is None:
            found = scripted(url, request.data, request.headers)
        return io.BytesIO(found)

    monkeypatch.setattr(igdb, "http", real)
    monkeypatch.setattr(igdb.urllib.request, "urlopen", urlopen)
    return searches


def library(c, folder, names):  # noqa: F811
    for name in names:
        (folder / (name + ".gb")).write_bytes(b"synthetic " + name.encode())
    c.post("/api/v1/auth/setup", json=AUTH)
    c.post("/api/v1/scan")
    view(c)
    form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
    assert c.post("/api/v1/igdb/credentials", json=form).is_success


def look_up(c):
    assert c.post("/api/v1/igdb/match").status_code == 202
    return wait(c)


def kept(folder):  # noqa: F811
    """The kinds of IGDB data stored for each matched game."""
    with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
        rows = db.execute(
            "select match,group_concat(kind) from igdb join media using(game) group by match"
        )
        return {match: set(kinds.split(",")) for match, kinds in rows}


THREE = ["Bay, The - Lights", "Moon", "Ocean - Blue Version"]  # IGDB games 6, 1, 5
FULL = {"json", "png"}


def test_a_missing_cover_keeps_the_details(folder, monkeypatch):  # noqa: F811
    covers = []

    def trouble(url, text):
        if "/t_cover_big/" in url:
            covers.append(url)
            return 404 if len(covers) == 1 else None

    network(monkeypatch, trouble)
    with client() as c:
        library(c, folder, THREE)
        state = look_up(c)
        assert state["error"] == "" and state["counts"] == {"matched": 3}
        assert kept(folder) == {6: {"json"}, 1: FULL, 5: FULL}


FIRST = {
    "cover server error": ("/t_cover_big/", 500),
    "deleted from IGDB": ("where id = 6;", b"[]"),
    "odd title": ('search "Bay, The - Lights"', 400),
    "server error": ('search "Bay, The - Lights"', 500),
    "timeout": ('search "Bay, The - Lights"', TimeoutError()),
    "dropped connection": ('search "Bay, The - Lights"', RemoteDisconnected()),
    "not JSON": ('search "Bay, The - Lights"', b"<html>"),
    "bad data": ("where id = 6;", b'[{"id": 6, "genres": 7}]'),
}


@pytest.mark.parametrize("case", FIRST)
def test_a_failed_game_is_skipped_and_tried_again(folder, monkeypatch, case):  # noqa: F811
    part, answer = FIRST[case]
    broken = [True]

    def trouble(url, text):
        if broken and part in url + text:
            if url.startswith("https://images."):
                broken.clear()  # every game here has the same cover
            return answer

    network(monkeypatch, trouble)
    with client() as c:
        library(c, folder, THREE)
        state = look_up(c)
        assert state["counts"] == {"matched": 2}
        assert "Bay, The - Lights" in state["error"]
        assert "Moon" not in state["error"]
        assert kept(folder) == {1: FULL, 5: FULL}
        broken.clear()
        state = look_up(c)
        assert state["error"] == "" and state["counts"] == {"matched": 3}
        assert kept(folder) == {6: FULL, 1: FULL, 5: FULL}


def test_many_games_gone_from_igdb_do_not_hide_the_rest(folder, monkeypatch):  # noqa: F811
    monkeypatch.setitem(GAMES, "Zebra", [{"id": 9, "name": "Zebra"}])
    gone = [f"Gone {n}" for n in range(12)]
    network(monkeypatch, lambda url, text: 400 if 'search "Gone' in text else None)
    with client() as c:
        library(c, folder, [*gone, "Zebra"])
        state = look_up(c)
        assert state["counts"] == {"matched": 1}
        assert "12 games" in state["error"] and len(state["error"]) < 200


@pytest.mark.parametrize(
    "answer,searches,error",
    [
        (401, 1, "IGDB refused the credentials."),
        (429, 1, "IGDB is busy. Try again later."),
        (503, 6, "IGDB answered 503."),
        (TimeoutError(), 6, "Could not reach IGDB."),
    ],
)
def test_trouble_with_igdb_itself_stops_the_lookup(
    folder,  # noqa: F811
    monkeypatch,
    answer,
    searches,
    error,
):
    asked = set()

    def trouble(url, text):
        if "search " in text:
            asked.add(text)
            return answer

    network(monkeypatch, trouble)
    waited = []
    with client() as c:
        library(c, folder, [f"Game {n}" for n in range(9)])
        clock = SimpleNamespace(
            time=time.time, monotonic=time.monotonic, sleep=waited.append
        )
        monkeypatch.setattr(igdb, "time", clock)
        state = look_up(c)
        assert state["error"] == error and state["counts"] == {}
        assert len(asked) == searches
        assert [w for w in waited if w] == ([1, 2] if answer == 429 else [])


def test_the_inbox_does_not_ask_for_a_failed_game_over_and_over(folder, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inbox, "SETTLE", 0)
    box = folder.parent / ".retroharbor" / "inbox"
    box.mkdir(parents=True)
    asked = []

    def trouble(url, text):
        if 'search "Bay' in text:
            asked.append(text)
            return 400

    network(monkeypatch, trouble)

    def drop(c, name):
        (box / (name + ".gb")).write_bytes(b"synthetic " + name.encode())
        for _ in range(100):
            check_inbox(c)
            view(c)
            if any(g["title"].startswith(name[:3]) for g in view(c)["games"]):
                break
        for _ in range(3):
            check_inbox(c)
            c.app.state.archive.box.lookup()
            wait(c)

    with client() as c:
        library(c, folder, [])
        drop(c, "Bay, The - Lights")
        assert len(asked) == 1
        drop(c, "Moon")
        assert len(asked) == 2, "tried again when a lookup is due anyway"
        assert c.get("/api/v1/igdb").json()["counts"] == {"matched": 1}


@pytest.mark.parametrize("stamp", [None, "soon", 10**30, 10**11, -(10**11)])
def test_implausible_release_dates_are_left_out(stamp):
    assert igdb.year(stamp) is None
    assert igdb.year(646790400) == 1990


def test_signing_in_with_an_unknown_client_is_explained(folder, monkeypatch):  # noqa: F811
    network(monkeypatch, lambda url, text: 400 if igdb.TOKEN_URL in url else None)
    form = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        reply = c.post("/api/v1/igdb/credentials", json=form)
        assert reply.status_code == 400
        assert reply.json()["detail"] == "IGDB refused the credentials."


@pytest.fixture
def slow(request, monkeypatch):
    """An inbox, and an IGDB that does not answer for screenshots until released."""
    monkeypatch.setattr(inbox, "SETTLE", 0)
    box = request.getfixturevalue("folder").parent / ".retroharbor" / "inbox"
    box.mkdir(parents=True)
    fake(monkeypatch, shots=("sc1",))
    answer, reached, released, answered = igdb.http, Event(), Event(), []

    def http(url, body=None, headers=None):
        if "/t_720p/" in url:
            reached.set()
            released.wait(15)
            answered.append(url)
        return answer(url, body, headers)

    monkeypatch.setattr(igdb, "http", http)
    yield SimpleNamespace(
        box=box, reached=reached, released=released, answered=answered
    )
    released.set()


def until(check):
    for _ in range(200):
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("it did not happen")


def counts(c):
    return c.get("/api/v1/igdb").json()["counts"]


def test_games_are_filed_while_a_lookup_runs(folder, slow):  # noqa: F811
    with client() as c:
        library(c, folder, [])
        (slow.box / "Moon.gb").write_bytes(b"synthetic moon")
        c.post("/api/v1/inbox/check")
        assert slow.reached.wait(15)
        name = {"name": "Ocean - Blue Version.gb"}
        c.post("/api/v1/inbox/upload", params=name, content=b"synthetic ocean")
        until(lambda: view(c)["total"] == 2)
        assert not slow.answered and counts(c) == {"matched": 1}
        slow.released.set()
        until(lambda: counts(c) == {"matched": 2})


def test_a_game_filed_during_a_lookup_is_looked_up_after_it(folder, slow, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop, fill: None)
    slow.released.set()
    ended = Event()
    with client() as c:
        library(c, folder, [])
        box = c.app.state.archive.box
        assert box.lookups.start(lambda stop: ended.wait(15) and None)
        (slow.box / "Moon.gb").write_bytes(b"synthetic moon")
        assert box.process()
        view(c)
        assert box.process(), "it comes back soon while the game waits"
        assert counts(c) == {}
        ended.set()
        wait(c)
        assert box.process()
        wait(c)
        assert counts(c) == {"matched": 1} and not box.process()


def test_a_lookup_that_just_ended_is_not_repeated(folder, slow, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop, fill: None)
    asked = []
    monkeypatch.setattr(igdb, "match", lambda *args: asked.append(args) or {})
    with client() as c:
        library(c, folder, [])
        box = c.app.state.archive.box
        (slow.box / "Moon.gb").write_bytes(b"synthetic moon")
        box.process()
        game = view(c)["games"][0]["id"]
        begin = box.lookups.start

        def late(work):
            # Another lookup ends between the check and the start of this one.
            box.unanswered = {game}
            return begin(work)

        monkeypatch.setattr(box.lookups, "start", late)
        assert box.lookup()
        wait(c)
        assert not asked
        box.unanswered = set()
        monkeypatch.setattr(box.lookups, "start", begin)
        assert box.lookup()
        wait(c)
        assert len(asked) == 1


def test_a_failed_lookup_is_not_repeated_at_once(folder, slow, monkeypatch):  # noqa: F811
    monkeypatch.setattr(inbox.Inbox, "worker", lambda self, stop, fill: None)
    working = igdb.http

    def down(*args):
        raise igdb.Failed("Could not reach IGDB.")

    with client() as c:
        library(c, folder, [])
        box = c.app.state.archive.box
        (slow.box / "Moon.gb").write_bytes(b"synthetic moon")
        box.process()
        view(c)
        monkeypatch.setattr(igdb, "http", down)
        assert box.process()
        wait(c)
        assert not box.process() and not c.get("/api/v1/igdb").json()["running"]
        monkeypatch.setattr(igdb, "http", working)
        slow.released.set()
        box.lookup_due = 0
        assert box.process()
        wait(c)
        assert counts(c) == {"matched": 1}


@pytest.mark.parametrize("by_owner", [True, False])
def test_the_server_stops_without_waiting_for_a_slow_lookup(
    folder,  # noqa: F811
    slow,
    monkeypatch,
    caplog,
    by_owner,
):
    monkeypatch.setattr(igdb, "CLOSING", 0.1)
    with client() as c:
        library(c, folder, ["Moon"] if by_owner else [])
        if by_owner:
            assert c.post("/api/v1/igdb/match").status_code == 202
        else:
            (slow.box / "Moon.gb").write_bytes(b"synthetic moon")
            c.post("/api/v1/inbox/check")
        assert slow.reached.wait(15)
        lookups = c.app.state.archive.box.lookups
        stopping = time.monotonic()
    assert time.monotonic() - stopping < 5 and lookups.busy.locked()
    slow.released.set()
    lookups.thread.join(5)
    assert not lookups.busy.locked()
    with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
        assert db.execute("select match,shots from igdb").fetchall() == [(1, None)]
        assert db.execute("select count(*) from screenshots").fetchone() == (0,)
    assert "failed" not in caplog.text
