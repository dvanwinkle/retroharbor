import json
import time
from pathlib import Path

from server import igdb
from tests.test_api import AUTH, client, folder, view  # noqa: F401

COVER = (Path(__file__).parents[1] / "web/public/icon192.png").read_bytes()
GAMES = {
    "Moon": [{"id": 1, "name": "Moon", "first_release_date": 646790400}],
    "Star": [
        {"id": 2, "name": "Star Quest", "first_release_date": 678326400},
        {"id": 3, "name": "Star Run"},
    ],
}
DETAILS = {
    "name": "Moon",
    "summary": "A synthetic test game.",
    "first_release_date": 646790400,
    "genres": [{"name": "Puzzle"}],
    "cover": {"image_id": "co1abc"},
    "involved_companies": [
        {"developer": True, "publisher": False, "company": {"name": "Tide Works"}},
        {"developer": False, "publisher": True, "company": {"name": "Harbor"}},
    ],
    "multiplayer_modes": [{"offlinemax": 2}],
}


def fake(monkeypatch):
    searches = []

    def http(url, body=None, headers=None):
        if url.startswith(igdb.TOKEN_URL):
            assert "client_secret=synthetic0secret" in url
            return b'{"access_token":"token","expires_in":3600}'
        if url.startswith("https://images.igdb.com/"):
            assert url.endswith("/t_cover_big/co1abc.png")
            return COVER
        assert headers["Authorization"] == "Bearer token"
        text = body.decode()
        if url.endswith("/platforms"):
            return b'[{"id":33,"slug":"gb"}]'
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
    for name in ("Moon.gb", "Star (USA).gb", "Lamp.gb", "Fog.gb"):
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
        assert sorted(searches) == ["Fog", "Moon", "Star"], "sidecars win; tags dropped"
        assert state["counts"] == {"matched": 1, "none": 1, "review": 1}
        [review] = state["review"]
        assert [x["name"] for x in review["candidates"]] == ["Star Quest", "Star Run"]
        target = "/api/v1/igdb/review/" + review["game"]
        assert c.post(target, json={"match": 9}).status_code == 400
        assert c.post(target, json={"match": 2}).json() == {"state": "matched"}
        games = {g["title"]: g for g in view(c)["games"]}
        assert set(games) == {"Moon", "My Lamp", "Fog"}, "Star now reads Moon too"
        assert games["Moon"]["cover"] and not games["My Lamp"]["cover"]
        c.post("/api/v1/igdb/match")
        assert wait(c)["counts"]["matched"] == 2, "answered games are not looked up"
        assert len(searches) == 3
        (folder / "Moon.gb.json").write_text('{"title": "Moon, Edited"}')
        c.post("/api/v1/scan")
        titles = {g["title"] for g in view(c)["games"]}
        assert "Moon, Edited" in titles, "a sidecar added later replaces IGDB data"
        assert c.post("/api/v1/igdb/forget").is_success
        assert not c.get("/api/v1/igdb").json()["configured"]
