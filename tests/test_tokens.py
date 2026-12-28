import re
import sqlite3

from fastapi.testclient import TestClient

from server import tokens
from tests.test_api import AUTH, URL, client, folder, view  # noqa: F401

API = "/api/v1"


def issue(c, access):
    reply = c.post(API + "/tokens", json={"name": "Phone", "access": access})
    assert reply.status_code == 201
    return reply.json()["token"]


def app(c, token):
    """The same server as a native app sees it: no session and no web headers."""
    return TestClient(c.app, base_url=URL, headers={"Authorization": "Bearer " + token})


def test_tokens_read_or_manage_until_revoked(folder):  # noqa: F811
    (folder / "Star.gb").write_bytes(b"synthetic star")
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        c.post(API + "/scan")
        star = view(c)["games"][0]["id"]
        read, manage = (app(c, issue(c, a)) for a in ("read", "manage"))
        made = {"name": "Pocket", "games": [star]}

        assert read.get(API + "/library?page=0").json()["matched"] == 1
        assert read.post(API + "/collections", json=made).status_code == 403
        shelf = manage.post(API + "/collections", json=made).json()["id"]
        [listed] = read.get(API + "/collections").json()
        assert (listed["id"], listed["kind"]) == (shelf, "global")
        assert (listed["name"], listed["games"]) == ("Pocket", [star])
        game = read.get(API + "/games/" + star).json()
        assert (game["title"], game["shelves"]) == ("Star", [shelf])
        assert read.get(API + "/games/unknown").status_code == 404
        cookies = {"Cookie": "proxy=1"}
        edit = f"{API}/collections/{shelf}"
        assert manage.post(edit, json={"name": "Bag"}, headers=cookies).is_success

        listed = c.get(API + "/tokens").json()
        assert [t["access"] for t in listed] == ["read", "manage"]
        assert all(t["used"] for t in listed)
        assert "hash" not in listed[0]
        with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
            secret = manage.headers["authorization"].removeprefix("Bearer ")
            assert secret not in "\n".join(db.iterdump()), "only the hash is kept"
            assert db.execute(
                "select count(*) from audit where event='token 2 called /collections'"
            ).fetchone() == (1,)

        assert c.post(API + "/tokens/2/revoke").is_success
        assert manage.get(API + "/library").status_code == 401
        assert read.get(API + "/library").is_success
        # An invalid token is refused even beside a valid session.
        stale = {"Authorization": manage.headers["authorization"]}
        assert c.get(API + "/library", headers=stale).status_code == 401


def test_tokens_reach_only_listed_routes(folder):  # noqa: F811
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        manage = app(c, issue(c, "manage"))
        paths = c.get("/openapi.json").json()["paths"]
        seen = {"get": set(), "post": set()}
        for path, methods in paths.items():
            short = path.removeprefix(API)
            for method in methods:
                seen[method].add(short)
                allowed = tokens.READ if method == "get" else tokens.MANAGE
                if short in allowed or path == "/health" or short == "/session":
                    continue
                url = re.sub(r"\{\w+\}", "1", path)
                body = {} if method == "post" else None
                reply = manage.request(method, url, json=body)
                assert reply.status_code in (400, 401, 403, 404, 422), (method, path)
                assert reply.status_code != 404 or "integrations" in path, path
        assert tokens.READ <= seen["get"]
        assert tokens.MANAGE <= seen["post"]
        for path in ("/tokens", "/people", "/pairing", "/igdb/credentials"):
            assert manage.post(API + path, json={}).status_code == 403, path
        assert manage.get(API + "/tokens").status_code == 403
        assert manage.get(API + "/audit").status_code == 403
        # Another match can change an age rating, so apps can't pick one, not
        # even one the administrator signed in to.
        login = {**AUTH, "app": "Phone"}
        signed = app(c, c.post(API + "/auth/token", json=login).json()["token"])
        for one in (manage, signed):
            reply = one.post(API + "/igdb/games/1", json={"match": None})
            assert reply.status_code == 403
        reply = c.post(API + "/igdb/games/1", json={"match": None})
        assert reply.status_code != 403
        other = {"Origin": "https://example.org"}
        assert manage.post(API + "/scan", headers=other).status_code == 403
