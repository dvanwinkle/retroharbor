import re
import sqlite3
from pathlib import Path

from sqlalchemy import create_engine

from server import audit
from tests.test_api import AUTH, client, folder  # noqa: F401

API = "/api/v1"
YEAR = 365 * 86400


def database(folder):  # noqa: F811
    return folder.parents[1] / "data/app.db"


def test_activity_is_in_plain_words(folder):  # noqa: F811
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
        kid = {"name": "Wren", "password": AUTH["password"], "role": "child"}
        wren = c.post(API + "/people", json=kid).json()["id"]
        c.post(f"{API}/policies/{wren}", json={})
        c.post(f"{API}/policies/{wren}/extend")
        shelf = c.post(API + "/collections", json={"name": "Picks"}).json()["id"]
        c.post(f"{API}/collections/{shelf}", json={"name": "Best"})
        c.post(API + "/auth/login", json={**AUTH, "password": "not the right one"})
        c.post(API + "/auth/login", json=kid)
        assert c.get(API + "/audit").status_code == 403
        c.post(API + "/auth/login", json=AUTH)
        page = c.get(API + "/audit").json()
        assert not page["more"]
        assert [e["text"] for e in page["entries"]] == [
            "The administrator signed in",
            "Wren signed in",
            "Someone entered a wrong username or password",
            "Best was changed in Collections",
            "A collection was created",
            "Wren got 15 minutes of extra time",
            "Play rules were saved for Wren",
            "An account was created for Wren",
            "The administrator account was created",
            "Collections were updated for this version",
        ]
        # What is gone or unknown still says something.
        c.post(f"{API}/collections/{shelf}/remove")
        with sqlite3.connect(database(folder)) as db:
            db.execute("insert into audit(event) values('something new')")
            for state in ("running", "ok", "failed"):
                event = f"provision abc connect {state}"
                db.execute("insert into audit(event) values(?)", (event,))
        texts = [e["text"] for e in c.get(API + "/audit").json()["entries"]]
        assert texts[:3] == [
            "Setup of a handheld failed at the connect step",
            "something new",
            "A collection was deleted",
        ]
        assert "A deleted collection was changed in Collections" in texts

        with sqlite3.connect(database(folder)) as db:
            db.executemany(
                "insert into audit(event) values(?)", [("theme harbor",)] * 60
            )
        first = c.get(API + "/audit").json()
        assert first["more"] and len(first["entries"]) == audit.PAGE
        last = first["entries"][-1]["id"]
        older = c.get(f"{API}/audit?before={last}").json()
        assert not older["more"]
        assert all(e["id"] < last for e in older["entries"])
        assert len(older["entries"]) == 60 + len(texts) - audit.PAGE


def test_every_kind_of_entry_has_words():
    """Each entry written in the server's code, with its blanks filled in."""
    kinds = set()
    for path in Path("server").glob("*.py"):
        code = path.read_text()
        kinds |= set(re.findall(r"into audit\(event\) values\('([^']+)'\)", code))
        for found in re.finditer(r"into audit\(event\) values\(\?\)\"", code):
            text = re.search(r"f?\"([^\"]+)\"", code[found.end() :])
            assert text, path
            kinds.add(re.sub(r"\{.*?\}", "7", text[1]))
    kinds |= {"approved 7", "revoked 7", "setup", "login administrator", "login 7"}
    kinds |= {
        "device 7 given to administrator",
        "IGDB match of 7 changed from 7 to none",
    }
    kinds |= {"request 7/7 approved, was declined, for handheld 7"}
    # Built from variables, so spelled out above instead.
    kinds -= {" ", "session"}
    kinds = {k + "7" if k.endswith(" ") else k for k in kinds}
    kinds = {
        k.replace("request 7/7 7", "request 7/7 declined").replace(
            "7 7 7", "7 a failed"
        )
        for k in kinds
    }
    assert len(kinds) > 35
    missing = [
        k for k in sorted(kinds) if not any(p.fullmatch(k) for p, _ in audit.WORDS)
    ]
    assert missing == []


def test_only_entries_over_a_year_old_are_deleted(folder):  # noqa: F811
    with client() as c:
        c.post(API + "/auth/setup", json=AUTH)
    engine = create_engine(f"sqlite:///{database(folder)}")

    def left(table, column):
        with sqlite3.connect(database(folder)) as db:
            return [
                r[0] for r in db.execute(f"select {column} from {table} order by 1")
            ]

    with sqlite3.connect(database(folder)) as db:
        db.execute("delete from audit")
        db.execute("delete from events")
        for name, age in (("old", YEAR + 60), ("kept", YEAR - 60)):
            db.execute("insert into audit values(unixepoch()-?,?)", (age, name))
        for key in (1, 2, 3):
            values = (key, "save.verified", YEAR + 60)
            db.execute("insert into events values(?,?,unixepoch()-?)", values)
            values = (key, "Moon", YEAR + 60)
            db.execute(
                "insert into notices(id,message,created) values(?,?,unixepoch()-?)",
                values,
            )
    audit.trim(engine)
    audit.trim(engine)
    engine.dispose()
    assert left("audit", "event") == ["kept"]
    assert left("events", "id") == [3], "the next event must not reuse a number"
    assert left("notices", "id") == [3]
    with sqlite3.connect(database(folder)) as db:
        db.execute("insert into events(kind) values('save.verified')")
    assert left("events", "id") == [3, 4]
