import json
import sqlite3

from server import igdb
from tests.test_api import AUTH, client, folder, view  # noqa: F401
from tests.test_igdb import COVER

KEYS = {"client_id": "synthetic0id", "client_secret": "synthetic0secret"}
ROWS = [
    {
        "id": 1,
        "name": "Moon",
        "summary": "A synthetic test game.",
        "first_release_date": 646790400,
        "genres": [{"name": "Puzzle"}],
        "cover": {"image_id": "co1abc"},
        "platforms": [33, 19, 6],
        "involved_companies": [
            {"developer": True, "company": {"name": "Tide Works"}},
            {"developer": False, "company": {"name": "Harbor"}},
        ],
    },
    {"id": 2, "name": "The Star", "platforms": [33]},
    {"id": 3, "name": "Star", "platforms": [19]},
    {"id": 4, "name": "Fog", "platforms": [33]},
]


def fake(monkeypatch, rows=ROWS):
    asked = []

    def http(url, body=None, headers=None):
        if url.startswith(igdb.TOKEN_URL):
            asked.append("token")
            return b'{"access_token":"token","expires_in":3600}'
        if url.startswith("https://images.igdb.com/"):
            asked.append("cover")
            return COVER
        text = body.decode()
        asked.append(text)
        if url.endswith("/platforms"):
            return json.dumps(
                [
                    {"id": 33, "slug": "gb", "name": "Game Boy"},
                    {"id": 19, "slug": "snes", "name": "Super Nintendo"},
                ]
            ).encode()
        return json.dumps(rows).encode()

    monkeypatch.setattr(igdb, "http", http)
    monkeypatch.setattr(igdb, "PAUSE", 0)
    return asked


def test_browses_igdb_and_marks_games_in_the_library(folder, monkeypatch):  # noqa: F811
    asked = fake(monkeypatch)
    (folder.parent / "snes").mkdir()
    (folder.parent / "unknown").mkdir()
    for name in ("Lune.gb", "Star, The (USA).gb", "Fog.gb"):
        (folder / name).write_bytes(b"synthetic " + name.encode())
    with client() as c:
        assert c.get("/api/v1/find").status_code == 401
        c.post("/api/v1/auth/setup", json=AUTH)
        assert not c.get("/api/v1/find/systems").json()["configured"]
        assert c.get("/api/v1/find").status_code == 409 and not asked
        c.post("/api/v1/igdb/credentials", json=KEYS)
        c.post("/api/v1/scan")
        ids = {g["title"]: g["id"] for g in view(c)["games"]}
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            for title, match in (("Lune", 1), ("Fog", 99)):
                db.execute(
                    "insert into igdb(game,state,match) values(?,'matched',?)",
                    (ids[title], match),
                )
        assert c.get("/api/v1/find/systems").json()["systems"] == [
            {"folder": "gb", "name": "Game Boy", "until": 2003},
            {"folder": "snes", "name": "Super Nintendo", "until": 2000},
        ]
        result = c.get("/api/v1/find").json()
        assert not result["more"]
        owned = {g["id"]: g["owned"] for g in result["games"]}
        assert owned == {
            1: ["Game Boy"],  # by its IGDB match, under another title
            2: ["Game Boy"],  # by title
            3: [],  # the same title on another system
            4: [],  # the owner's Fog is matched to a different game
        }
        moon = result["games"][0]
        assert moon["systems"] == ["Game Boy", "Super Nintendo"]
        assert (moon["year"], moon["developer"]) == (1990, "Tide Works")
        assert "platforms = (19,33)" in asked[-1] and "sort name asc" in asked[-1]
        snes = c.get("/api/v1/find?system=snes").json()["games"]
        assert snes[0]["owned"] == [], "owned on Game Boy, not on this system"
        c.get('/api/v1/find?q=a";limit 500;&system=gb&page=2&sort=newest')
        assert asked[-1].startswith('search "a ;limit 500;"; fields')
        assert "platforms = (33)" in asked[-1] and "sort" not in asked[-1]
        assert asked[-1].endswith("limit 41; offset 80;")
        assert c.get("/api/v1/find?system=unknown").status_code == 404
        assert c.get("/api/v1/find?sort=id").status_code == 422
        assert sum(a.startswith("fields id,slug") for a in asked) == 1
        for _ in range(2):
            assert c.get("/api/v1/find/cover/co1abc").content == COVER
        assert asked.count("cover") == 1
        assert c.get("/api/v1/find/cover/a.b").status_code == 404


def test_shows_only_original_releases(folder, monkeypatch):  # noqa: F811
    asked = fake(monkeypatch)
    systems = {"gb": 33, "gbc": 22, "snes": 19, "megadrive": 29, "switch": 130}
    for name in systems:
        (folder.parent / name).mkdir(exist_ok=True)
    slugs = {"megadrive": "genesis-slash-megadrive"}
    answer = igdb.http

    def http(url, body=None, headers=None):
        if url.endswith("/platforms"):
            return json.dumps(
                [
                    {"id": key, "slug": slugs.get(name, name), "name": name.upper()}
                    for name, key in systems.items()
                ]
            ).encode()
        return answer(url, body, headers)

    monkeypatch.setattr(igdb, "http", http)
    # The first moment of the year after each system's last releases
    y2001, y2003, y2004 = 978307200, 1041379200, 1072915200

    def where(query):
        assert c.get("/api/v1/find?" + query).status_code == 200
        return asked[-1].partition("where ")[2].partition(";")[0]

    def group(ids, rest, end):
        return (
            f"(platforms = ({ids}) & version_parent = null{rest}"
            f" & first_release_date < {end} & game_type != (5,12))"
        )

    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/igdb/credentials", json=KEYS)
        found = c.get("/api/v1/find/systems").json()["systems"]
        assert {s["folder"]: s["until"] for s in found} == {
            "gb": 2003,
            "gbc": 2003,
            "megadrive": 2002,  # by IGDB's name for it, not the folder's
            "snes": 2000,
            "switch": None,
        }
        plain = "platforms = (19,22,29,33,130) & version_parent = null"
        assert where("") == where("original=false") == plain
        assert where("original=true&system=snes") == group("19", "", y2001)
        # Each system has its own end, and the Switch keeps everything.
        for sort, rest in (
            ("name", ""),
            ("popular", " & total_rating_count > 0"),
            ("newest", " & first_release_date != null"),
        ):
            assert set(where(f"original=true&sort={sort}").split(" | ")) == {
                group("22,33", rest, y2004),
                group("29", rest, y2003),
                group("19", rest, y2001),
                f"(platforms = (130) & version_parent = null{rest})",
            }
        assert where("original=true&system=switch") == (
            "(platforms = (130) & version_parent = null)"
        )
        # A text search is filtered too, still without a sort.
        assert where("original=true&system=gb&q=moon&sort=popular") == (
            group("33", "", y2004)
        )
        assert asked[-1].startswith('search "moon"; fields')
        assert "sort" not in asked[-1]
        assert c.get("/api/v1/find?original=maybe").status_code == 422


def test_reports_more_pages_and_igdb_failures(folder, monkeypatch):  # noqa: F811
    rows = [{"id": n, "name": f"Game {n}", "platforms": [33]} for n in range(1, 42)]
    fake(monkeypatch, rows)
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)
        c.post("/api/v1/igdb/credentials", json=KEYS)
        result = c.get("/api/v1/find").json()
        assert result["more"] and len(result["games"]) == 40

        def down(*_):
            raise igdb.Failed("Could not reach IGDB.")

        monkeypatch.setattr(igdb, "http", down)
        reply = c.get("/api/v1/find")
        assert (reply.status_code, reply.json()["detail"]) == (
            502,
            "Could not reach IGDB.",
        )
