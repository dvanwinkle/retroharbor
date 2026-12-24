import shutil
import sqlite3

from tests.test_api import AUTH, client, folder, view  # noqa: F401

API = "/api/v1"
URL = API + "/games/remove-missing"


def data(folder):  # noqa: F811
    return sqlite3.connect(folder.parents[1] / "data/app.db")


def scan(c):
    c.post(API + "/scan")
    return {g["title"]: g["id"] for g in view(c)["games"]}


def start(c, folder, *names):  # noqa: F811
    for name in names:
        (folder / f"{name}.gb").write_bytes(b"synthetic " + name.encode())
    c.post(API + "/auth/setup", json=AUTH)
    return scan(c)


def lose(c, folder, *names):  # noqa: F811
    for name in names:
        (folder / f"{name}.gb").unlink()
    return scan(c)


def test_removes_only_confirmed_missing_games(folder):  # noqa: F811
    with client() as c:
        assert c.post(URL, json={"count": 1}).status_code == 401
        ids = start(c, folder, "Star", "Moon", "Fog", "Saved")
        shelf = c.post(
            API + "/collections", json={"name": "All", "games": list(ids.values())}
        ).json()["id"]
        with data(folder) as db:
            db.execute(
                "insert into devices(id,name,token,state) values('d','Old','t','revoked')"
            )
            db.execute(
                "insert into saves(id,device,game,name,body) values('s','d',?,'a.srm',x'00')",
                (ids["Saved"],),
            )
            db.execute(
                "insert into screenshots values(?,'sc1',0,x'00')", (ids["Moon"],)
            )
            db.execute("insert into offers values(1,'Moon',?)", (ids["Moon"],))
            db.execute(
                "insert into wants(id,name,systems,folders,collection,sent) values(7,'Moon','[]','[\"gb\"]',?,?)",
                (shelf, ids["Moon"]),
            )
        assert c.post(URL, json={"count": 0}).status_code == 422
        one = {"games": [ids["Star"]], "count": 1}
        assert c.post(URL, json=one).status_code == 409, "a present game stays"
        lose(c, folder, "Moon", "Fog", "Saved")
        assert c.post(URL, json={"count": 2}).status_code == 409, "count changed"
        assert view(c)["total"] == 4
        one = {"games": [ids["Fog"]], "count": 1}
        assert c.post(URL, json=one).json() == {"removed": 1, "kept": []}
        reply = c.post(URL, json={"count": 2}).json()
        assert reply["removed"] == 1
        assert [k["title"] for k in reply["kept"]] == ["Saved"]
        after = view(c)
        assert {g["title"] for g in after["games"]} == {"Star", "Saved"}
        assert set(after["collections"][0]["games"]) == {ids["Star"], ids["Saved"]}
        assert c.get(API + "/wants").json()["items"][0]["state"] == "waiting"
        with data(folder) as db:
            assert db.execute("select title,game from offers").fetchall() == [
                ("Moon", None)
            ]
            assert db.execute("pragma foreign_key_check").fetchall() == []
            assert db.execute(
                "select count(*) from audit where event like 'missing game % removed'"
            ).fetchone() == (2,)
        (folder / "Moon.gb").write_bytes(b"synthetic Moon")
        assert scan(c)["Moon"] == ids["Moon"], "a returning file can be added again"


def test_unavailable_storage_removes_nothing(folder):  # noqa: F811
    with client() as c:
        start(c, folder, "Star", "Moon")
        lose(c, folder, "Moon")
        away = folder.parent.with_name("away")
        shutil.move(folder.parent, away)
        folder.parent.mkdir()
        assert "storage" in c.post(URL, json={"count": 1}).json()["detail"]
        folder.parent.rmdir()
        shutil.move(away, folder.parent)
        (folder / "Moon.gb").write_bytes(b"synthetic Moon")
        reply = c.post(URL, json={"count": 1}).json()
        assert reply["removed"] == 0 and "Rescan" in reply["kept"][0]["reason"]
        assert view(c)["total"] == 2


def test_handheld_collections_resync_or_keep_their_games(folder):  # noqa: F811
    with client() as c:
        ids = start(c, folder, "Star", "Moon", "Fog", "Loose")
        for name, games in (("Pocket", ["Star", "Moon"]), ("Solo", ["Fog"])):
            shelf = c.post(
                API + "/collections",
                json={"name": name, "games": [ids[g] for g in games]},
            ).json()["id"]
            with data(folder) as db:
                db.execute(
                    "insert into devices(id,name,token,state,revision) values(?,?,?,'approved',0)",
                    (name, name, name),
                )
            assert c.post(
                f"{API}/devices/{name}/assign", json={"collection": shelf}
            ).is_success
        lose(c, folder, "Moon", "Fog", "Loose")
        reply = c.post(URL, json={"count": 3}).json()
        assert reply["removed"] == 2
        assert [k["title"] for k in reply["kept"]] == ["Fog"]
        assert "at least one game" in reply["kept"][0]["reason"]
        with data(folder) as db:
            assert dict(db.execute("select id,revision from devices")) == {
                "Pocket": 2,
                "Solo": 1,
            }
            assert db.execute(
                "select game from desired where device='Pocket'"
            ).fetchall() == [(ids["Star"],)]
            assert db.execute("pragma foreign_key_check").fetchall() == []
