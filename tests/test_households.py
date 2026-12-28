"""Users, app sign-in, and global, personal and handheld collections."""

import hashlib
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event

from tests.test_api import AUTH, URL, client, folder, view  # noqa: F401

API = "/api/v1"


def data(folder):  # noqa: F811
    db = sqlite3.connect(folder.parents[1] / "data/app.db")
    db.execute("pragma foreign_keys=on")
    return db


def sign_in(c, name, password=AUTH["password"]):
    """Sign in the way a phone app does: no cookies and no web headers."""
    fresh = TestClient(c.app, base_url=URL)
    reply = fresh.post(
        API + "/auth/token", json={"name": name, "password": password, "app": "Phone"}
    )
    assert reply.is_success, reply.text
    fresh.headers["Authorization"] = "Bearer " + reply.json()["token"]
    fresh.cookies.clear()
    return fresh, reply.json()


def add_user(c, name, role="standard"):
    reply = c.post(API + "/people", json={**AUTH, "name": name, "role": role})
    return reply.json()["id"]


def add_device(c, folder, key, person=None):  # noqa: F811
    with data(folder) as db:
        db.execute(
            "insert into devices(id,name,token,state) values(?,?,?,'pending')",
            (key, key, key),
        )
    assert c.post(f"{API}/devices/{key}/access/approve").is_success
    assert c.post(f"{API}/devices/{key}/owner", json={"person": person}).is_success


def make(c, name, *games, follow=()):
    reply = c.post(
        API + "/collections",
        json={"name": name, "games": list(games), "follow": list(follow)},
    )
    assert reply.status_code == 201, reply.text
    return reply.json()["id"]


def shelf_of(c, device):
    return next(s for s in c.get(API + "/collections").json() if s["device"] == device)


def held(folder, device):  # noqa: F811
    with data(folder) as db:
        return {
            p.partition("/")[2].removesuffix(".gb")
            for (p,) in db.execute("select path from desired where device=?", (device,))
        }


def revision(folder, device):  # noqa: F811
    with data(folder) as db:
        return db.execute(
            "select revision from devices where id=?", (device,)
        ).fetchone()[0]


def confirm(folder, device):  # noqa: F811
    """What a handheld's report of a finished sync records."""
    with data(folder) as db:
        db.execute("update devices set applied=revision where id=?", (device,))
        db.execute("update desired set held=1 where device=?", (device,))


def eventually(check):
    for _ in range(100):
        if check():
            return
        time.sleep(0.04)
    raise AssertionError("timed out")


@pytest.fixture
def home(request):
    """An administrator, two users with handhelds, and four games."""
    path = request.getfixturevalue("folder")
    for name in ("Star", "Moon", "Fog", "Tide"):
        (path / f"{name}.gb").write_bytes(b"synthetic " + name.encode())
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        c.post(API + "/scan")
        ids = {g["title"]: g["id"] for g in view(c)["games"]}
        ann, bob = add_user(c, "Ann"), add_user(c, "Bob")
        add_device(c, path, "ann1", ann)
        add_device(c, path, "ann2", ann)
        add_device(c, path, "bob1", bob)
        yield c, path, ids, ann, bob


def test_app_sign_in(home):
    c, folder, _, ann, _ = home  # noqa: F811
    phone, reply = sign_in(c, "ann")
    assert (reply["role"], reply["person"], reply["name"]) == ("standard", ann, "Ann")
    session = phone.get(API + "/session").json()
    assert session["signed"] and session["person"] == {"id": ann, "name": "Ann"}
    assert phone.get(API + "/player").is_success
    for route in ("family", "tokens", "inbox", "saves", "policies"):
        assert phone.get(f"{API}/{route}").status_code == 403, route
    for route in ("scan", "tokens", "people", "devices/ann1/owner", "pairing"):
        assert phone.post(f"{API}/{route}", json={}).status_code == 403, route

    fresh = TestClient(c.app, base_url=URL)
    wrong = {"name": "ann", "password": "not the right password"}
    assert fresh.post(API + "/auth/token", json=wrong).status_code == 401
    web = {"Origin": "https://other.example"}
    good = {"name": "ann", "password": AUTH["password"]}
    assert fresh.post(API + "/auth/token", json=good, headers=web).status_code == 403

    [listed] = c.get(API + "/tokens").json()
    assert (listed["name"], listed["access"], listed["person"]) == (
        "Phone",
        "user",
        "Ann",
    )
    assert phone.post(API + "/logout").is_success
    assert phone.get(API + "/player").status_code == 401

    idle, _ = sign_in(c, "ann")
    with data(folder) as db:
        db.execute("update tokens set created=0,used=null")
    assert idle.get(API + "/player").status_code == 401, "unused for 90 days"
    phone, _ = sign_in(c, "ann")
    assert c.post(f"{API}/people/{ann}/disable").is_success
    assert phone.get(API + "/player").status_code == 401


def test_a_disabled_account_can_be_enabled_again(home):
    c, folder, ids, _, bob = home  # noqa: F811
    rules = {
        **AUTH,
        "name": "Zoë",
        "role": "child",
        "rules": {"daily": 60, "unknown": True},
    }
    zoe = c.post(API + "/people", json=rules).json()["id"]
    add_device(c, folder, "zoe1", zoe)
    phone, _ = sign_in(c, "Zoë")
    mine = make(phone, "Mine", ids["Star"])
    shelf = shelf_of(phone, "zoe1")["id"]
    path = f"{API}/collections/{shelf}"
    assert phone.post(path, json={"add": [ids["Star"]]}).is_success
    assert c.post(path, json={"add": [ids["Moon"]]}).is_success
    offer = c.post(API + "/share", json={"title": "Future", "people": [zoe]}).json()
    [future] = offer["offers"]
    assert phone.post(f"{API}/player/{future}/request").is_success
    approve = f"{API}/requests/{zoe}/{future}/approved"
    assert c.post(approve, json={"device": "zoe1"}).is_success
    before = c.get(API + "/family").json()
    assert before["disabled"] == [] and len(before["requests"]) == 3
    held_before = held(folder, "zoe1")

    disable, enable = (f"{API}/people/{zoe}/{x}" for x in ("disable", "enable"))
    assert c.post(disable).is_success
    family = c.get(API + "/family").json()
    assert family["disabled"] == [{"id": zoe, "name": "Zoë", "role": "child"}]
    assert zoe not in {p["id"] for p in family["people"]}
    assert family["requests"] == []

    # The name stays taken in any case, and the error says why.
    for name, words in (
        ("ZOË", "Zoë is a disabled account. Enable it"),
        ("BOB", "Username taken"),
        (AUTH["name"].upper(), "Username taken"),
    ):
        reply = c.post(API + "/people", json={**rules, "name": name})
        assert reply.status_code == 409 and words in reply.json()["detail"], name

    # A file linked meanwhile reaches no handheld.
    body = {"game": ids["Tide"]}
    assert c.post(f"{API}/fulfillment/{future}", json=body).json()["requests"] == []
    assert held(folder, "zoe1") == held_before

    # Only the administrator's own sign-in may enable it.
    script = c.post(API + "/tokens", json={"name": "S", "access": "manage"}).json()
    headers = {"Authorization": "Bearer " + script["token"]}
    fresh = TestClient(c.app, base_url=URL, headers=headers)
    assert fresh.post(enable).status_code == 403
    assert sign_in(c, "Bob")[0].post(enable).status_code == 403
    assert sign_in(c, AUTH["name"])[0].post(enable).status_code == 403
    assert TestClient(c.app, base_url=URL).post(enable).is_error
    login = {"name": "Zoë", "password": AUTH["password"]}
    web = TestClient(c.app, base_url=URL, headers=dict(c.headers))
    assert web.post(API + "/auth/login", json=login).status_code == 401
    assert c.post(f"{API}/people/99/enable").status_code == 404

    # Sign-ins that slipped in while it was being disabled.
    late = hashlib.sha256(b"late").hexdigest()
    with data(folder) as db:
        db.execute(
            "insert into sessions(token,expires,person) values(?,unixepoch()+999,?)",
            (late, zoe),
        )
        db.execute(
            "insert into tokens(name,hash,manage,person,login) values('Late',?,0,?,1)",
            (hashlib.sha256(b"rh_late").hexdigest(), zoe),
        )

    assert c.post(enable).json() == {"enabled": True}
    after = c.get(API + "/family").json()
    assert after["disabled"] == []
    assert {"id": zoe, "name": "Zoë", "role": "child"} in after["people"]
    assert phone.get(API + "/player").status_code == 401
    web.cookies.set("session", "late")
    assert web.get(API + "/player").status_code == 401
    stale = TestClient(c.app, base_url=URL, headers={"Authorization": "Bearer rh_late"})
    assert stale.get(API + "/player").status_code == 401

    # Everything but the handheld is back, and doing it again changes nothing.
    phone, reply = sign_in(c, "Zoë")
    assert c.post(enable).is_success
    assert phone.get(API + "/player").json()["daily"] == 60
    assert reply["person"] == zoe
    assert phone.get(f"{API}/collections/{mine}").json()["games"] == [ids["Star"]]
    assert {(r["title"], r["status"]) for r in after["requests"]} == {
        ("Star", "pending"),
        ("Moon", "approved"),
        ("Future", "approved"),
    }
    assert all(r["handhelds"] == [] for r in after["requests"])
    assert phone.get(API + "/devices").json() == []
    assert zoe not in {d["person"] for d in after["devices"]}
    assert c.post(f"{API}/devices/zoe1/access/approve").status_code == 409
    with data(folder) as db:
        events = [e for (e,) in db.execute("select event from audit")]
    assert events.count(f"enabled {zoe}") == 1

    # A handheld paired afterwards gets old approvals only once they are added.
    add_device(c, folder, "zoe2", zoe)
    assert held(folder, "zoe2") == set()
    add = {"add": [ids["Moon"], ids["Tide"]]}
    assert phone.post(f"{API}/collections/{shelf_of(phone, 'zoe2')['id']}", json=add)
    assert held(folder, "zoe2") == {"Moon", "Tide"}


def test_owner_app_sign_in(home):
    c, *_ = home
    phone, reply = sign_in(c, AUTH["name"])
    assert (reply["role"], reply["person"]) == ("admin", None)
    assert phone.get(API + "/session").json()["role"] == "admin"
    assert make(phone, "Everyone")
    assert phone.get(API + "/tokens").status_code == 403, "still limited like a token"
    assert phone.post(API + "/logout").is_success
    assert phone.get(API + "/library").status_code == 401


def test_passwords(home):
    c, _, _, ann, _ = home
    new = "a different synthetic password"
    phone, _ = sign_in(c, "ann")
    tablet, _ = sign_in(c, "ann")
    bob, _ = sign_in(c, "bob")
    change = lambda who, current: who.post(  # noqa: E731
        API + "/password", json={"current": current, "password": new}
    )
    assert change(phone, "not the right password").status_code == 401
    short = {"current": AUTH["password"], "password": "short"}
    assert phone.post(API + "/password", json=short).status_code == 422
    assert change(phone, AUTH["password"]).is_success
    assert phone.get(API + "/player").is_success, "this app stays signed in"
    assert tablet.get(API + "/player").status_code == 401
    assert bob.get(API + "/player").is_success
    sign_in(c, "ann", new)

    path = f"{API}/people/{ann}/password"
    assert phone.post(path, json={"password": new}).status_code == 403
    assert c.post(path, json={"password": "yet another synthetic one"}).is_success
    assert phone.get(API + "/player").status_code == 401
    sign_in(c, "ann", "yet another synthetic one")
    assert c.post(f"{API}/people/99/password", json={"password": new}).is_error

    owner, _ = sign_in(c, AUTH["name"])
    assert change(owner, AUTH["password"]).status_code == 403, "only in the web app"
    script = c.post(API + "/tokens", json={"name": "Script", "access": "read"})
    assert change(c, AUTH["password"]).is_success
    assert c.get(API + "/library").is_success
    assert owner.get(API + "/library").status_code == 401
    headers = {"Authorization": "Bearer " + script.json()["token"]}
    fresh = TestClient(c.app, base_url=URL, headers=headers)
    assert fresh.get(API + "/library").is_success, "scripts keep working"


def test_sign_in_attempts_are_limited(home):
    c, *_ = home
    fresh = TestClient(c.app, base_url=URL)
    wrong = {"name": "ann", "password": "not the right password"}
    codes = [fresh.post(API + "/auth/token", json=wrong).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]


def test_who_may_see_and_change_collections(home):
    c, _, ids, ann, bob = home
    shared = make(c, "Party", ids["Star"])
    a, _ = sign_in(c, "Ann")
    b, _ = sign_in(c, "Bob")

    mine = make(a, "Party", ids["Fog"], follow=[shared])  # the name is hers to use
    assert a.post(API + "/collections", json={"name": "party"}).status_code == 409
    seen = {s["id"]: s for s in a.get(API + "/collections").json()}
    assert (seen[shared]["kind"], seen[shared]["editable"]) == ("global", False)
    assert (seen[mine]["kind"], seen[mine]["editable"]) == ("personal", True)
    assert seen[mine]["games"] == [ids["Fog"]] and seen[mine]["total"] == 2
    assert seen[mine]["follows"] == [{"id": shared, "name": "Party", "kind": "global"}]
    assert {s["device"] for s in seen.values()} == {None, "ann1", "ann2"}
    detail = a.get(f"{API}/collections/{mine}").json()["contents"]
    assert {(g["title"], g["own"], tuple(g["from"])) for g in detail} == {
        ("Fog", True, ()),
        ("Star", False, (shared,)),
    }

    # Only the administrator changes global ones.
    for path, body in (
        (f"/collections/{shared}", {"add": [ids["Fog"]]}),
        (f"/collections/{shared}", {"name": "Mine now"}),
        (f"/collections/{shared}/remove", {}),
    ):
        assert a.post(API + path, json=body).status_code == 403
    # Another user's, and even the administrator's view, leave hers out.
    for other in (b, c):
        assert mine not in {s["id"] for s in other.get(API + "/collections").json()}
        assert other.get(f"{API}/collections/{mine}").status_code == 404
        assert other.post(f"{API}/collections/{mine}/remove").status_code == 404
        assert other.get(f"{API}/library?shelf={mine}").status_code == 404
    star = c.get(f"{API}/games/{ids['Fog']}").json()
    assert star["shelves"] == [], "membership does not reveal it either"

    # What can follow what.
    hers = shelf_of(a, "ann1")["id"]

    def edit(who, key, source):
        body = {"follow": [source]}
        return who.post(f"{API}/collections/{key}", json=body).status_code

    assert edit(a, hers, mine) == 200
    assert edit(a, hers, shared) == 200
    assert edit(a, mine, hers) == 404, "a handheld's cannot be followed"
    assert edit(b, shelf_of(b, "bob1")["id"], mine) == 404
    assert edit(c, shared, make(c, "Second")) == 409
    second = make(a, "Second")
    assert edit(a, second, mine) == 409, "personal ones follow global ones only"

    page = a.get(f"{API}/library?page=0&shelf={mine}").json()
    assert {g["title"] for g in page["games"]} == {"Fog", "Star"}
    assert page["total"] == 4, "the whole library is everyone's"
    assert a.post(f"{API}/collections/{mine}", json={"add": ["x"]}).status_code == 409


def test_handhelds_follow_and_add_single_games(home):
    c, folder, ids, ann, bob = home  # noqa: F811
    shared = make(c, "Everyone", ids["Star"])
    a, _ = sign_in(c, "Ann")
    b, _ = sign_in(c, "Bob")
    assert [d["id"] for d in a.get(API + "/devices").json()] == ["ann1", "ann2"]
    for path in ("sync", "assign"):
        reply = b.post(f"{API}/devices/ann1/{path}", json={"collection": None})
        assert reply.status_code == 404

    mine = make(a, "Mine", ids["Fog"], follow=[shared])
    one, two = (shelf_of(a, d) for d in ("ann1", "ann2"))
    edit = f"{API}/collections/{one['id']}"
    assert a.post(edit, json={"name": "New"}).status_code == 409
    assert a.post(edit + "/remove").status_code == 409
    assert a.post(edit, json={"follow": [mine], "add": [ids["Tide"]]}).is_success
    assert held(folder, "ann1") == {"Star", "Fog", "Tide"}
    assert held(folder, "ann2") == set() and two["total"] == 0

    # A change to a global collection reaches handhelds through a personal one.
    before = revision(folder, "ann1")
    c.post(f"{API}/collections/{shared}", json={"add": [ids["Moon"]]})
    assert held(folder, "ann1") == {"Star", "Moon", "Fog", "Tide"}
    assert revision(folder, "ann1") == before + 1
    # One that changes nothing on it does not make it sync again.
    c.post(f"{API}/collections/{shared}", json={"add": [ids["Tide"]]})
    assert revision(folder, "ann1") == before + 1
    states = a.get(edit).json()["contents"]
    assert {g["state"] for g in states} == {"queued"}
    confirm(folder, "ann1")
    states = a.get(edit).json()["contents"]
    assert {g["state"] for g in states} == {"installed"}

    # A missing file leaves an installed game alone and holds nothing up.
    (folder / "Moon.gb").unlink()
    c.post(API + "/scan")
    view(c)
    c.post(f"{API}/collections/{shared}", json={"remove": [ids["Star"]]})
    assert held(folder, "ann1") == {"Moon", "Fog", "Tide"}
    # Nor does a second change before the handheld has synced the first.
    c.post(f"{API}/collections/{shared}", json={"add": [ids["Star"]]})
    assert held(folder, "ann1") == {"Star", "Moon", "Fog", "Tide"}
    states = {g["title"]: g["state"] for g in a.get(edit).json()["contents"]}
    assert states.pop("Star") == "queued" and set(states.values()) == {"installed"}
    c.post(f"{API}/collections/{shared}", json={"remove": [ids["Star"]]})
    assert a.post(f"{API}/devices/ann2/assign", json={"collection": mine}).is_success
    assert held(folder, "ann2") == {"Fog", "Tide"}
    moon = next(
        g
        for g in a.get(f"{API}/collections/{two['id']}").json()["contents"]
        if g["title"] == "Moon"
    )
    assert moon["state"] == "missing"
    # It is sent once its file is back, without anyone asking.
    (folder / "Moon.gb").write_bytes(b"synthetic Moon")
    before = revision(folder, "ann1")
    c.post(API + "/scan")
    view(c)
    eventually(lambda: held(folder, "ann2") == {"Moon", "Fog", "Tide"})
    assert revision(folder, "ann1") == before, "nothing changed for this one"

    # Removing the global collection leaves the rest in place.
    assert c.post(f"{API}/collections/{shared}/remove").is_success
    assert held(folder, "ann1") == {"Fog", "Tide"}
    assert c.get(f"{API}/library").json()["total"] == 4, "games stay in the library"

    # A new owner does not inherit the old one's collections.
    assert c.post(f"{API}/devices/ann1/owner", json={"person": bob}).is_success
    assert held(folder, "ann1") == {"Tide"}
    assert {d["id"] for d in b.get(API + "/devices").json()} == {"ann1", "bob1"}
    assert c.post(f"{API}/devices/ann1/owner", json={"person": 99}).status_code == 404
    with data(folder) as db:
        assert db.execute("pragma foreign_key_check").fetchall() == []


def test_a_childs_handheld_needs_approval(home):
    c, folder, ids, *_ = home  # noqa: F811
    shared = make(c, "Everyone", ids["Star"], ids["Moon"])
    kid = add_user(c, "Kid", "child")
    add_device(c, folder, "kid1", kid)
    k, _ = sign_in(c, "Kid")
    for path in ("find", "find/systems", "wants"):
        assert k.get(f"{API}/{path}").status_code == 403
    assert k.post(API + "/wants", json={"id": 7}).status_code == 403

    shelf = shelf_of(k, "kid1")["id"]
    edit = f"{API}/collections/{shelf}"
    assert k.post(edit, json={"follow": [shared], "add": [ids["Fog"]]}).is_success
    assert held(folder, "kid1") == set()
    states = lambda: {  # noqa: E731
        g["title"]: g["state"] for g in k.get(edit).json()["contents"]
    }
    assert set(states().values()) == {"approval"}
    [asked] = c.get(API + "/family").json()["requests"]
    assert (asked["title"], asked["status"]) == ("Fog", "pending"), "only what it added"
    c.post(f"{API}/requests/{kid}/{asked['offer']}/approved")
    assert held(folder, "kid1") == {"Fog"}, "approval sends it"
    assert c.post(edit, json={"add": [ids["Star"]]}).is_success
    assert held(folder, "kid1") == {"Fog", "Star"}, "the owner adding it approves it"

    # Rules hide games from the library and take them off the handheld.
    rules = {"unknown": True, "deny": [ids["Fog"]]}
    c.post(f"{API}/policies/{kid}", json=rules)
    assert held(folder, "kid1") == {"Star"}
    assert "Fog" not in states()
    page = k.get(API + "/library?page=0").json()
    assert page["total"] == page["matched"] == 3
    assert k.get(f"{API}/games/{ids['Fog']}").status_code == 404
    assert k.post(edit, json={"add": [ids["Fog"]]}).status_code == 409


def test_decisions_can_change_and_be_asked_again(home):
    c, folder, ids, *_ = home  # noqa: F811
    kid = add_user(c, "Kid", "child")
    for key in ("kid1", "kid2"):
        add_device(c, folder, key, kid)
    k, _ = sign_in(c, "Kid")
    edit, other = (
        f"{API}/collections/{shelf_of(k, d)['id']}" for d in ("kid1", "kid2")
    )

    def requests():
        listed = c.get(API + "/family").json()["requests"]
        return [(r["title"], r["status"]) for r in listed]

    def decide(action, **body):
        path = f"{API}/requests/{kid}/{offer}/{action}"
        return c.post(path, json=body).status_code

    def seen():
        [game] = k.get(edit).json()["contents"]
        return game["state"], game.get("request")

    for path in (edit, other):
        assert k.post(path, json={"add": [ids["Fog"]]}).is_success
    assert requests() == [("Fog", "pending")], "one request for both"
    offer = c.get(API + "/family").json()["requests"][0]["offer"]
    asked = f"{API}/player/{offer}/request"
    assert seen() == ("approval", "pending")
    assert decide("declined") == 200
    assert seen() == ("approval", "declined")

    # Both ways of asking again reach the administrator, and only once.
    assert k.post(asked).is_success and k.post(asked).is_success
    assert requests() == [("Fog", "pending")]
    assert decide("declined") == 200
    assert k.post(edit, json={"add": [ids["Fog"]]}).is_success
    assert requests() == [("Fog", "pending")]

    # A decision applies only to the status it was made on.
    assert decide("approved", was="declined") == 409
    assert decide("declined") == 200
    assert decide("approved") == 409, "an older app cannot change a decision"
    assert decide("declined", was="declined") == 409
    assert decide("approved", was="cancelled") == 422
    assert requests() == [("Fog", "declined")]
    path = f"{API}/requests/{kid}/{offer}/approved"
    assert k.post(path, json={"was": "declined"}).status_code == 403
    assert held(folder, "kid1") == set()

    assert decide("approved", was="declined") == 200
    assert held(folder, "kid1") == held(folder, "kid2") == {"Fog"}
    assert k.post(asked).is_success
    assert requests() == [("Fog", "approved")], "asking keeps an approval"
    confirm(folder, "kid1")
    before = revision(folder, "kid1"), revision(folder, "kid2")
    assert decide("declined", was="approved") == 200
    assert held(folder, "kid1") == held(folder, "kid2") == set()
    after = revision(folder, "kid1"), revision(folder, "kid2")
    assert after == (before[0] + 1, before[1] + 1), "both are told to sync"
    assert decide("declined", was="approved") == 409
    assert decide("approved", was="declined") == 200
    # It can be taken back, but not given, while play rules block it.
    rules = {"unknown": True, "deny": [ids["Fog"]]}
    c.post(f"{API}/policies/{kid}", json=rules)
    assert decide("declined", was="approved") == 200
    assert decide("approved", was="declined") == 403

    told = [n["message"] for n in k.get(API + "/player").json()["notices"]]
    assert told[:3] == [
        "Fog · no longer approved",
        "Fog · approved",
        "Fog · no longer approved",
    ]
    with data(folder) as db:
        events = db.execute(
            "select event from audit where event like 'request %' order by rowid"
        ).fetchall()
    key = f"request {kid}/{offer} "
    assert [e.removeprefix(key) for (e,) in events] == [
        "declined",
        "declined",
        "declined",
        "approved, was declined",
        "declined, was approved",
        "approved, was declined",
        "declined, was approved",
    ]


def test_taking_back_an_approval_covers_every_title_linked_to_the_game(home):
    c, folder, ids, *_ = home  # noqa: F811
    kid = add_user(c, "Kid", "child")
    add_device(c, folder, "kid1", kid)
    k, _ = sign_in(c, "Kid")
    shelf = f"{API}/collections/{shelf_of(c, 'kid1')['id']}"
    assert c.post(shelf, json={"add": [ids["Fog"]]}).is_success
    c.post(API + "/share", json={"title": "Fog, the game", "people": [kid]})
    offers = {o["title"]: o["id"] for o in k.get(API + "/player").json()["choices"]}
    title = offers["Fog, the game"]
    k.post(f"{API}/player/{title}/request")
    assert c.post(f"{API}/requests/{kid}/{title}/approved").is_success
    link = {"game": ids["Fog"]}
    assert c.post(f"{API}/fulfillment/{title}", json=link).is_success
    assert held(folder, "kid1") == {"Fog"}

    back = f"{API}/requests/{kid}/{offers['Fog']}/declined"
    assert c.post(back, json={"was": "approved"}).is_success
    assert held(folder, "kid1") == set()
    listed = c.get(API + "/family").json()["requests"]
    assert {r["status"] for r in listed} == {"declined"}


def outcome(reply):
    """The handhelds an approval reached, and what became of the game there."""
    assert reply.is_success, reply.text
    return {h["name"]: h["state"] for h in reply.json()["handhelds"]}


def test_approving_a_game_can_put_it_on_a_handheld(home):
    c, folder, ids, *_ = home  # noqa: F811
    shared = make(c, "Everyone", ids["Star"], ids["Moon"], ids["Fog"], ids["Tide"])
    kid = add_user(c, "Kid", "child")
    c.post(API + "/share", json={"collection": shared, "people": [kid]})
    k, _ = sign_in(c, "Kid")
    offers = {o["title"]: o["id"] for o in k.get(API + "/player").json()["choices"]}

    def approve(title, **body):
        k.post(f"{API}/player/{offers[title]}/request")
        return c.post(f"{API}/requests/{kid}/{offers[title]}/approved", json=body)

    def status(title):
        listed = c.get(API + "/family").json()["requests"]
        return next(r["status"] for r in listed if r["title"] == title)

    assert outcome(approve("Star")) == {}, "no handheld to put it on"
    add_device(c, folder, "kid1", kid)
    add_device(c, folder, "kid2", kid)
    add_device(c, folder, "kid3", kid)
    c.post(f"{API}/devices/kid3/access/revoke")

    # Only an approved handheld of this child, and nothing changes otherwise.
    for wrong in ("ann1", "kid3", "unknown"):
        assert approve("Moon", device=wrong).status_code == 409
    assert status("Moon") == "pending"
    decline = f"{API}/requests/{kid}/{offers['Moon']}/declined"
    assert c.post(decline, json={"device": "kid1"}).status_code == 422
    rules = {"unknown": True, "deny": [ids["Moon"]]}
    c.post(f"{API}/policies/{kid}", json=rules)
    blocked = approve("Moon", device="kid1")
    assert blocked.status_code == 403 and "play rules" in blocked.json()["detail"]
    assert status("Moon") == "pending"
    c.post(f"{API}/policies/{kid}", json={"unknown": True})
    assert held(folder, "kid1") == set()

    assert outcome(approve("Moon", device="kid1")) == {"kid1": "queued"}
    assert held(folder, "kid1") == {"Moon"} and held(folder, "kid2") == set()
    assert shelf_of(c, "kid1")["games"] == [ids["Moon"]]
    confirm(folder, "kid1")
    [moon] = [
        r for r in c.get(API + "/family").json()["requests"] if r["title"] == "Moon"
    ]
    assert moon["handhelds"] == [{"id": "kid1", "name": "kid1", "state": "installed"}]
    with data(folder) as db:
        db.execute("insert into skips values('kid1',?,'space')", (ids["Moon"],))
    [moon] = [
        r for r in c.get(API + "/family").json()["requests"] if r["title"] == "Moon"
    ]
    assert moon["handhelds"][0]["state"] == "skipped"
    assert moon["handhelds"][0]["reason"] == "Not enough room on the card."
    # A stale second decision neither wins nor adds the game elsewhere.
    assert approve("Moon", device="kid2").status_code == 409
    assert held(folder, "kid2") == set()

    assert outcome(approve("Fog")) == {}, "approving alone adds nothing"
    assert held(folder, "kid1") == {"Moon"}
    (folder / "Tide.gb").unlink()
    c.post(API + "/scan")
    eventually(lambda: view(c)["missing"] == 1)
    assert outcome(approve("Tide", device="kid2")) == {"kid2": "missing"}


def test_linking_a_title_puts_it_on_the_handheld_it_was_approved_for(home):
    c, folder, ids, *_ = home  # noqa: F811
    kids = {n: add_user(c, n, "child") for n in ("Kid", "Lee", "Max", "Ned", "Oda")}
    for name, key in kids.items():
        add_device(c, folder, name.lower(), key)
    # Oda has the game listed already, through a followed collection.
    shared = make(c, "Everyone", ids["Fog"])
    shelf = shelf_of(c, "oda")["id"]
    c.post(f"{API}/collections/{shelf}", json={"follow": [shared]})
    body = {"title": "Future", "people": list(kids.values())}
    [offer] = c.post(API + "/share", json=body).json()["offers"]
    decide = lambda name, action, **body: c.post(  # noqa: E731
        f"{API}/requests/{kids[name]}/{offer}/{action}", json=body
    )
    for name in kids:
        k, _ = sign_in(c, name)
        k.post(f"{API}/player/{offer}/request")
        device = {} if name == "Oda" else {"device": name.lower()}
        expected = {} if name == "Oda" else {name.lower(): "missing"}
        assert outcome(decide(name, "approved", **device)) == expected

    # Lee's handheld goes to someone else, and Max's is revoked.
    c.post(f"{API}/devices/lee/owner", json={"person": kids["Kid"]})
    c.post(f"{API}/devices/max/access/revoke")
    # Ned's approval is taken back, then given again without a handheld.
    assert decide("Ned", "declined", was="approved").is_success
    assert outcome(decide("Ned", "approved", was="declined")) == {}
    listed = c.get(API + "/family").json()["requests"]
    assert {r["name"]: [h["id"] for h in r["handhelds"]] for r in listed} == {
        "Kid": ["kid"],
        "Lee": [],
        "Max": [],
        "Ned": [],
        "Oda": [],
    }

    assert held(folder, "oda") == set()
    reply = c.post(f"{API}/fulfillment/{offer}", json={"game": ids["Fog"]})
    assert {
        r["name"]: {h["id"]: h["state"] for h in r["handhelds"]}
        for r in reply.json()["requests"]
    } == {
        "Kid": {"kid": "queued"},
        "Lee": {},
        "Max": {},
        "Ned": {},
        "Oda": {"oda": "queued"},
    }
    got = {d: held(folder, d) for d in ("kid", "lee", "max", "ned", "oda")}
    assert got == {
        "kid": {"Fog"},
        "lee": set(),
        "max": set(),
        "ned": set(),
        "oda": {"Fog"},
    }
    with data(folder) as db:
        assert (
            db.execute("select 1 from requests where device is not null").fetchall()
            == []
        )
        assert db.execute("pragma foreign_key_check").fetchall() == []


def test_linking_a_game_that_cannot_be_sent_says_so(home):
    c, folder, ids, *_ = home  # noqa: F811
    kid, lee = add_user(c, "Kid", "child"), add_user(c, "Lee", "child")
    add_device(c, folder, "kid1", kid)
    add_device(c, folder, "lee1", lee)
    c.post(f"{API}/policies/{kid}", json={"unknown": True, "deny": [ids["Fog"]]})
    body = {"title": "Future", "people": [kid, lee]}
    [offer] = c.post(API + "/share", json=body).json()["offers"]
    signed = {}
    for name, person, device in (("Kid", kid, "kid1"), ("Lee", lee, "lee1")):
        signed[name], _ = sign_in(c, name)
        signed[name].post(f"{API}/player/{offer}/request")
        path = f"{API}/requests/{person}/{offer}/approved"
        assert c.post(path, json={"device": device}).is_success
    # An approval taken back before the file arrives adds nothing.
    back = f"{API}/requests/{lee}/{offer}/declined"
    assert c.post(back, json={"was": "approved"}).is_success

    reply = c.post(f"{API}/fulfillment/{offer}", json={"game": ids["Fog"]})
    [row] = reply.json()["requests"]
    assert (row["name"], row["handhelds"]) == (
        "Kid",
        [{"id": "kid1", "name": "kid1", "state": "blocked"}],
    )
    assert held(folder, "kid1") == held(folder, "lee1") == set()
    assert shelf_of(c, "lee1")["games"] == []
    told = signed["Kid"].get(API + "/player").json()["notices"]
    assert [n["message"] for n in told] == ["Future · approved"]


def test_adding_a_game_approves_it_on_every_handheld_of_the_child(home):
    c, folder, ids, *_ = home  # noqa: F811
    kid = add_user(c, "Kid", "child")
    add_device(c, folder, "kid1", kid)
    add_device(c, folder, "kid2", kid)
    shared = make(c, "Everyone", ids["Fog"])
    one, two = (f"{API}/collections/{shelf_of(c, d)['id']}" for d in ("kid1", "kid2"))
    assert c.post(two, json={"follow": [shared]}).is_success
    before = revision(folder, "kid1")
    assert held(folder, "kid2") == set()
    assert c.post(one, json={"add": [ids["Fog"]]}).is_success
    assert held(folder, "kid1") == held(folder, "kid2") == {"Fog"}
    assert revision(folder, "kid1") == before + 1


def test_racing_decisions_and_the_latest_request_first(home):
    c, folder, ids, ann, bob = home  # noqa: F811
    for title in ("First", "Second"):
        body = {"title": title, "people": [ann, bob]}
        assert c.post(API + "/share", json=body).is_success
    family = lambda: c.get(API + "/family").json()  # noqa: E731
    a, _ = sign_in(c, "Ann")
    b, _ = sign_in(c, "Bob")
    offers = {o["title"]: o["id"] for o in a.get(API + "/player").json()["choices"]}
    first, second = offers["First"], offers["Second"]
    for who, offer in ((a, first), (b, first), (a, second)):
        assert who.post(f"{API}/player/{offer}/request").is_success

    def decide(person, action, was="pending"):
        path = f"{API}/requests/{person}/{first}/{action}"
        return c.post(path, json={"was": was}).status_code

    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(lambda act: decide(ann, act), ("approved", "declined")))
    assert sorted(codes) == [200, 409]
    if codes[0] == 409:
        assert decide(ann, "approved", "declined") == 200
    assert decide(bob, "approved") == 200

    # A title waits for a file while anyone is approved for it.
    assert decide(ann, "declined", "approved") == 200
    assert [w["id"] for w in family()["waiting"]] == [first]
    assert decide(bob, "declined", "approved") == 200
    assert family()["waiting"] == []
    link = {"game": ids["Fog"]}
    assert c.post(f"{API}/fulfillment/{first}", json=link).status_code == 409

    assert a.post(f"{API}/player/{first}/request").is_success
    listed = [(r["person"], r["offer"], r["status"]) for r in family()["requests"]]
    assert listed == [
        (ann, first, "pending"),
        (bob, first, "declined"),
        (ann, second, "pending"),
    ]


def test_upgrade_keeps_collections_and_what_handhelds_hold(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/app.db")

    def upgrade(to):
        with engine.begin() as c:
            c.exec_driver_sql("pragma foreign_keys=on")
            cfg = Config()
            cfg.set_main_option("script_location", "server/migrations")
            cfg.attributes["connection"] = c
            command.upgrade(cfg, to)

    upgrade("018")
    with engine.begin() as c:
        for sql in (
            "insert into games values('g1','Star','GB'),('g2','Moon','GB')",
            "insert into collections values(3,'Pocket'),(5,'Spare')",
            "insert into members values(3,'g1'),(5,'g2')",
            "insert into devices(id,name,state,collection,revision,applied) values"
            "('d1','RG35XX','approved',3,4,4),('d2','Old','approved',null,1,1),"
            "('d3','Gone','revoked',3,1,1),('d4','New','pending',null,0,0)",
            "insert into desired values('d1','f1','gb/Star.gb','s',1,'g1'),('d2','f2','gb/Moon.gb','s',1,'g2')",
            "insert into wants(id,name,systems,folders,collection) values(7,'Fog','[]','[]',5)",
            "insert into tokens(name,hash,manage) values('Phone','h',1)",
            "insert into people(id,name,password,role) values(1,'Kid','h','child')",
            "insert into offers values(1,'Star','g1')",
            "insert into requests values(1,1,'approved')",
        ):
            c.exec_driver_sql(sql)
    upgrade("head")
    with engine.begin() as c:
        rows = lambda sql: [tuple(r) for r in c.exec_driver_sql(sql)]  # noqa: E731
        assert rows("select id,name from collections where device is null") == [
            (3, "Pocket"),
            (5, "Spare"),
        ]
        assert rows(
            "select d.id,s.name,f.source from devices d join collections s on s.id=d.collection left join follows f on f.collection=s.id order by d.id"
        ) == [("d1", "RG35XX", 3), ("d2", "Old", None)]
        assert rows(
            "select game from members m join collections s on s.id=m.collection where device='d2'"
        ) == [("g2",)]
        assert rows("select id,revision from devices order by id") == [
            ("d1", 4),
            ("d2", 1),
            ("d3", 1),
            ("d4", 0),
        ], "no handheld is told to sync"
        assert rows("select id,held from desired order by id") == [
            ("f1", 1),
            ("f2", 1),
        ]
        assert rows("select collection from wants") == [(5,)]
        assert rows("select * from requests") == [(1, 1, "approved", None)]
        assert rows("select login,person from tokens") == [(0, None)]
        assert rows("pragma foreign_key_check") == []


def test_a_game_that_comes_back_renamed_keeps_its_name_on_a_handheld(home):
    """The handheld still has it under the old name, and refuses a new one."""
    c, folder, ids, _, _ = home  # noqa: F811
    token = "a" * 64
    with data(folder) as db:
        db.execute(
            "update devices set token=? where id='ann1'",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
    headers = {"Origin": URL, "X-Requested-With": "web"}
    headers["Authorization"] = "Bearer " + token
    agent = TestClient(c.app, base_url=URL, headers=headers)

    def edit(**change):
        shelf = shelf_of(c, "ann1")["id"]
        assert c.post(f"{API}/collections/{shelf}", json=change).is_success

    def finish():
        body = {"revision": revision(folder, "ann1"), "status": "applied"}
        assert agent.post(API + "/agent/report", json=body).is_success

    edit(add=[ids["Star"], ids["Moon"]])
    finish()
    edit(remove=[ids["Star"]])  # while the handheld is off
    (folder / "Star.gb").rename(folder / "Star (USA).gb")
    c.post(API + "/scan")
    eventually(lambda: view(c)["job"]["state"] == "complete")
    edit(add=[ids["Star"]])
    assert held(folder, "ann1") == {"Star", "Moon"}
    [file] = [
        f
        for f in agent.get(API + "/agent/manifest").json()["files"]
        if f["game"] == ids["Star"]
    ]
    assert agent.get(API + "/agent/files/" + file["id"]).content == b"synthetic Star"
    edit(remove=[ids["Star"]])
    finish()  # the handheld no longer has it, so the new name is fine
    edit(add=[ids["Star"]])
    assert held(folder, "ann1") == {"Star (USA)", "Moon"}


def test_a_new_owners_rules_are_newer_than_the_last_owners(home):
    """A handheld refuses rules with a lower revision than its last ones."""
    c, folder, _, ann, bob = home  # noqa: F811
    for _ in range(4):
        assert c.post(f"{API}/policies/{ann}", json={"unknown": True}).is_success
    assert c.post(f"{API}/policies/{bob}", json={"unknown": True}).is_success

    def rules():
        return {p["person"]: p["revision"] for p in c.get(API + "/policies").json()}

    assert rules() == {ann: 4, bob: 1}
    last = 4
    for person in (bob, ann, None, bob):
        route = API + "/devices/ann1/owner"
        assert c.post(route, json={"person": person}).is_success
        if person:
            assert rules()[person] > last
            last = rules()[person]


def test_play_hours_keep_their_time_zone(home):
    c, folder, _, ann, _ = home  # noqa: F811
    token = "a" * 64
    with data(folder) as db:
        db.execute(
            "update devices set token=? where id='ann1'",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
    agent = TestClient(c.app, base_url=URL)
    agent.headers["Authorization"] = "Bearer " + token
    route = f"{API}/policies/{ann}"

    def fetch(query=""):
        reply = agent.get(API + "/agent/policy" + query)
        assert reply.status_code == 200, "an error would stop the whole sync"
        return reply.json()

    # Rules saved before zones existed have no zone, and mean UTC.
    assert c.post(route, json={"unknown": True}).is_success
    with data(folder) as db:
        db.execute("update policies set rules=json_remove(rules,'$.zone')")
    for query in ("", "?zone=1"):
        assert fetch(query)["revision"] == 1
        assert fetch(query)["rules"]["zone"] == "UTC"

    hours = {"start": 7, "school": 20, "weekend": 21, "zone": "America/New_York"}
    assert c.post(route, json=hours).is_success
    [saved] = c.get(API + "/policies").json()
    assert hours.items() <= saved["rules"].items()
    assert hours.items() <= fetch("?zone=1")["rules"].items()
    assert fetch() == {"revision": 0}, "an older agent would read these as UTC"

    for zone in ("", "Local", "localtime", "EST5", "america/new_york", "../UTC", None):
        assert c.post(route, json={**hours, "zone": zone}).status_code == 422, zone
    assert c.get(API + "/policies").json() == [saved]


def test_upgrade_frees_handhelds_stuck_on_a_former_owners_rules(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/app.db")
    config = Config()
    config.set_main_option("script_location", "server/migrations")
    with engine.begin() as c:
        config.attributes["connection"] = c
        command.upgrade(config, "022")
        for person, revision in ((1, 5), (2, 1), (3, 3)):
            c.exec_driver_sql("insert into people(id) values(?)", (person,))
            c.exec_driver_sql(
                "insert into policies values(?,'{}',?,0)", (person, revision)
            )
    with engine.begin() as c:
        config.attributes["connection"] = c
        command.upgrade(config, "023")
        found = c.exec_driver_sql("select revision from policies order by person")
        assert found.scalars().all() == [10, 6, 8]


def test_a_handheld_says_which_games_it_skipped_and_why(home):
    c, folder, ids, *_ = home  # noqa: F811
    kid = add_user(c, "Kid", "child")
    add_device(c, folder, "kid1", kid)
    add_device(c, folder, "kid2", kid)
    token = "b" * 64
    with data(folder) as db:
        db.execute(
            "update devices set token=? where id='kid1'",
            (hashlib.sha256(token.encode()).hexdigest(),),
        )
    headers = {"Origin": URL, "X-Requested-With": "web"}
    headers["Authorization"] = "Bearer " + token
    agent = TestClient(c.app, base_url=URL, headers=headers)
    k, _ = sign_in(c, "Kid")
    edit = f"{API}/collections/{shelf_of(c, 'kid1')['id']}"

    def report(status="applied", **skipped):
        body = {"revision": revision(folder, "kid1"), "status": status}
        if skipped:
            body["skipped"] = [
                {"game": ids.get(g, "f" * 64), "reason": r} for g, r in skipped.items()
            ]
        return agent.post(API + "/agent/report", json=body)

    def states():
        return {
            g["title"]: (g["state"], g.get("reason", ""))
            for g in c.get(edit).json()["contents"]
        }

    def player():
        return {
            g["title"]: g["status"] for g in k.get(API + "/player").json()["choices"]
        }

    def counts():
        device = next(d for d in c.get(API + "/devices").json() if d["id"] == "kid1")
        return device["skipped"], device["kept"]

    assert c.post(edit, json={"add": [ids["Star"], ids["Moon"], ids["Fog"]]}).is_success
    assert agent.get(API + "/agent/manifest").json()["skips"] is True
    assert report("failed", Moon="folder").is_success
    assert states()["Moon"] == ("queued", ""), "only a finished sync settles it"
    assert report(Moon="../x").status_code == 422
    assert report(Moon="folder", Fog="later", Unknown="space").is_success
    now = states()
    assert now["Star"] == ("installed", "")
    assert now["Moon"] == ("skipped", "The handheld has no folder for this system.")
    assert now["Fog"] == ("skipped", "The handheld could not install it.")
    assert counts() == (2, 0), "a game it was never sent is ignored"
    assert player() == {"Star": "ready", "Moon": "failed", "Fog": "failed"}

    # The reasons stay while the next sync waits, then follow its report. An
    # installed game changed on the handheld is not called installed.
    assert c.post(edit, json={"add": [ids["Tide"]]}).is_success
    assert states()["Moon"][0] == "skipped" and states()["Tide"][0] == "queued"
    assert report(Star="changed").is_success
    assert states()["Star"][0] == "skipped" and states()["Moon"][0] == "installed"
    assert player()["Star"] == "failed" and player()["Moon"] == "ready"

    # One that could not be removed is counted, and keeps the name it has there.
    assert c.post(edit, json={"remove": [ids["Star"]]}).is_success
    assert report(Star="changed").is_success
    assert counts() == (0, 1) and "Star" not in states()
    (folder / "Star.gb").rename(folder / "Star (USA).gb")
    c.post(API + "/scan")
    eventually(lambda: view(c)["job"]["state"] == "complete")
    assert c.post(edit, json={"add": [ids["Star"]]}).is_success
    assert "Star" in held(folder, "kid1")

    # An older agent names none, and installs everything or fails.
    assert report().is_success
    assert counts() == (0, 0)
    assert {s for s, _ in states().values()} == {"installed"}


def test_firmware_is_added_once_per_handheld(home):
    c, folder, ids, ann, _ = home  # noqa: F811
    bios = folder.parent / ".retroharbor" / "bios"
    bios.mkdir(parents=True)
    names = {f"b{i}.bin" for i in range(50)}
    for name in names:
        (bios / name).write_bytes(name.encode())
    c.post(API + "/scan")
    view(c)

    def firmware():
        with data(folder) as db:
            return db.execute(
                "select name,game from extras where device='ann1' and kind='bios'"
            ).fetchall()

    shelf = f"{API}/collections/{shelf_of(c, 'ann1')['id']}"
    statements = []

    def record(conn, cursor, statement, *_):
        if "extras" in statement or "firmware" in statement:
            statements.append(statement)

    event.listen(Engine, "before_cursor_execute", record)
    try:
        assert c.post(shelf, json={"add": list(ids.values())}).is_success
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert len(statements) < 2 * len(names), "not once for every game"
    rows = firmware()
    assert len(rows) == len(names) and {r[0] for r in rows} == names

    # The game stored with firmware is only a label: another one is no change.
    confirm(folder, "ann1")
    before = revision(folder, "ann1")
    with data(folder) as db:
        db.execute(
            "update extras set game=? where device='ann1' and kind='bios'",
            (max(ids.values()),),
        )
    c.post(API + "/scan")
    view(c)
    assert c.post(shelf, json={}).is_success
    assert revision(folder, "ann1") == before

    # Firmware outlives the game it was stored with, and leaves with the last.
    first, *rest = sorted(ids.values())
    assert c.post(shelf, json={"remove": [first]}).is_success
    assert sorted(firmware()) == sorted((name, rest[0]) for name in names)
    assert c.post(shelf, json={"remove": rest}).is_success
    assert firmware() == []


def test_saving_rules_keeps_extra_time(folder):  # noqa: F811
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        kid = {"name": "Wren", "password": AUTH["password"], "role": "child"}
        c.post(API + "/people", json={**kid, "rules": {"daily": 30}})
        entry = c.get(API + "/policies").json()[0]
        url = f"{API}/policies/{entry['person']}"
        assert entry["extension"] == 0
        assert c.post(url + "/extend").is_success
        given = c.get(API + "/policies").json()[0]
        assert given["extension"] > 0 and given["rules"] == entry["rules"]
        assert c.post(url, json={**entry["rules"], "daily": 45}).is_success
        saved = c.get(API + "/policies").json()[0]
        assert saved["extension"] == given["extension"]
        assert saved["rules"]["daily"] == 45
        assert saved["revision"] == given["revision"] + 1


def test_free_space_when_the_owner_asks(folder):  # noqa: F811
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        ann, bob = add_user(c, "Ann"), add_user(c, "Bob")
        add_device(c, folder, "ann1", ann)
        secret = "5" * 64
        with data(folder) as db:
            db.execute(
                "update devices set token=?",
                (hashlib.sha256(secret.encode()).hexdigest(),),
            )

        def beat(**more):
            reply = c.post(
                API + "/agent/heartbeat",
                headers={"Authorization": "Bearer " + secret},
                json={"version": "1", "free": 100, **more},
            )
            assert reply.is_success, reply.text
            return reply.json()["cleanup"]

        def card():
            [device] = c.get(API + "/devices").json()
            return [device[k] for k in ("total", "removed", "freeing", "cleanup_error")]

        def free(size, who=c):
            return who.post(f"{API}/devices/ann1/free", json={"removed": size})

        # An older agent says nothing about it, so there is nothing to free.
        assert beat() == 0
        assert card() == [None, None, 0, ""]
        assert free(5).status_code == 409 and free(0).status_code == 422
        assert beat(total=1000, removed=50) == 0
        assert card() == [1000, 50, 0, ""]
        assert free(49).status_code == 409, "not what the owner was shown"
        assert (
            sign_in(c, "Bob")[0]
            .post(f"{API}/devices/ann1/free", json={"removed": 50})
            .status_code
            == 404
        )
        token = c.post(API + "/tokens", json={"name": "S", "access": "manage"}).json()
        script = TestClient(
            c.app, base_url=URL, headers={"Authorization": "Bearer " + token["token"]}
        )
        assert free(50, script).status_code == 403
        assert bob

        # Asked once, repeated until the handheld says it is done.
        assert free(50, sign_in(c, "Ann")[0]).is_success
        assert free(50).is_success
        assert [beat(total=1000, removed=50) for _ in range(2)] == [1, 1]
        assert beat(total=1000, removed=50, cleaned=7) == 1, "not this request"
        assert card() == [1000, 50, 1, ""]
        assert beat(total=1000, removed=0, cleaned=1) == 0
        assert beat(total=1000, removed=0, cleaned=1) == 0, "said twice"
        assert card() == [1000, 0, 0, ""]

        # A failure ends the request, and asking again clears it.
        beat(total=1000, removed=20)
        assert free(20).is_success
        assert beat(removed=20, cleaned=2, cleanup_error="Some stayed.") == 0
        assert card() == [None, 20, 0, "Some stayed."]
        assert free(20).is_success
        assert card() == [None, 20, 1, ""]
