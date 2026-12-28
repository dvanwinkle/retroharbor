"""Games the household wants, ticked off when a matching file joins the library.
server/archive.py may copy one from the owner's own files. Nothing here or there
looks for game files online."""

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine

from . import devices, family, igdb, shelves
from .accounts import Caller, adult

DETAILS = 600  # seconds a new game may wait for IGDB details before it is sent
log = logging.getLogger(__name__)


class Owned:
    """Present library games by IGDB match, and by normalized title."""

    def __init__(self, c: Connection) -> None:
        self.matches: dict[int, list[Any]] = {}
        self.titles: dict[str, list[Any]] = {}
        self.copies: dict[str, Any] = {}
        for row in c.exec_driver_sql(
            "select g.id,g.title file,"
            "json_extract(cast(m.body as text),'$.title') title,i.match,"
            "(select min(path) from files f where f.game=g.id and f.present=1) path "
            "from games g left join media m on m.game=g.id and m.kind='json' "
            "left join igdb i on i.game=g.id order by path"
        ):
            if not row.path:
                continue
            if row.match:
                self.matches.setdefault(row.match, []).append(row)
                continue  # its match decides, not its title
            for title in {row.title or "", igdb.clean(row.file)}:
                if key := igdb.normal(title):
                    self.titles.setdefault(key, []).append(row)
        for row in c.exec_driver_sql(
            "select game id,path,sha from files where present=1 and game is not null"
        ):
            self.copies[row.sha] = row

    def find(self, key: int, name: str, folders: list[str], only: bool) -> list[Any]:
        """Games that are this IGDB game. A title alone counts only in folders
        for its systems; an IGDB match counts anywhere unless `only` is set."""

        def inside(row: Any) -> bool:
            return Path(row.path).parts[0] in folders

        found = [r for r in self.matches.get(key, []) if not only or inside(r)]
        found += [r for r in self.titles.get(igdb.normal(name), []) if inside(r)]
        return found


def arrived(owned: Owned, want: Any) -> Any:
    if want.sha in owned.copies:  # the file copied for it, whatever its name
        return owned.copies[want.sha]
    found = owned.find(
        want.id, want.name, json.loads(want.folders), only=bool(want.system)
    )
    return found[0] if found else None


def listing(c: Connection, who: Caller) -> list[dict[str, Any]]:
    owned = Owned(c)
    filing = {
        r.sha: r for r in c.exec_driver_sql("select sha,state,detail from inbox").all()
    }
    items = []
    for want in c.exec_driver_sql(
        "select w.*,p.name by from wants w left join people p on p.id=w.person order by at desc,w.id"
    ):
        game = arrived(owned, want)
        detail = want.note
        if want.sent or game:
            detail = ""
        elif want.sha:
            row = filing.get(want.sha)
            if row is None:
                detail = "Its file was removed. Take it off the list and want it again."
            elif row.state not in ("ready", "filed"):
                detail = row.detail
        items.append(
            {
                "id": want.id,
                "name": want.name,
                "year": want.year,
                "cover": want.cover,
                "systems": json.loads(want.systems),
                "collection": want.collection if own(want, who) else None,
                "state": "sent"
                if want.sent
                else "arrived"
                if game
                else "importing"
                if want.sha
                else "waiting",
                "file": Path(game.path).name if game else "",
                "detail": detail,
                "by": want.by,
                "editable": own(want, who),
            }
        )
    return items


def own(want: Any, who: Caller) -> bool:
    return who.admin or want.person == who.person


def deliver(db: Engine) -> None:
    """Add arrived games to the collections the owner chose for them."""
    with db.connect() as c:
        wants = c.exec_driver_sql(
            "select * from wants where collection is not null and sent is null"
        ).all()
        if not wants:
            return
        owned = Owned(c)
        configured = igdb.credentials(c) is not None
    for want in wants:
        game = arrived(owned, want)
        if not game:
            continue
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if configured and pending(c, game.id):
                continue
            # It may have been changed or removed meanwhile.
            if not c.exec_driver_sql(
                "update wants set sent=? where id=? and collection=? and sent is null",
                (game.id, want.id, want.collection),
            ).rowcount:
                continue
            row = c.exec_driver_sql(
                "select s.id,d.person from collections s left join devices d on d.id=s.device where s.id=?",
                (want.collection,),
            ).one()
            c.exec_driver_sql(
                "insert or ignore into members values(?,?)", (row.id, game.id)
            )
            family.ask(c, row.person, game.id, approve=want.person is None)
            devices.resync(c, row.id)
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"wanted game added to collection {row.id}",),
            )


def pending(c: Connection, game: str) -> bool:
    """A game just filed by the inbox whose details or age rating are still being
    fetched."""
    return bool(
        c.exec_driver_sql(
            """select 1 from inbox i join files f on f.sha=i.sha
            where f.game=? and i.state='filed' and i.changed>unixepoch()-?
            and not exists(select 1 from igdb where game=f.game and (state!='matched' or rating is not null))
            and not exists(select 1 from media where game=f.game and kind='json' and name not like 'igdb.%')""",
            (game, DETAILS),
        ).first()
    )


class Arrival(BaseModel):
    collection: int | None = Field(default=None, gt=0)


def register(members: APIRouter, db: Engine) -> None:
    @members.get("/wants")
    def wants(req: Request) -> dict[str, Any]:
        """Everyone's list, and the collections the caller may send games to."""
        who = adult(req)
        with db.connect() as c:
            c.exec_driver_sql("begin")
            return {
                "items": listing(c, who),
                "collections": [
                    {
                        "id": r.id,
                        "name": r.name,
                        "kind": r.kind,
                        "devices": [d.name for d in shelves.users(c, r.id)],
                    }
                    for r in shelves.visible(c, who)
                    if shelves.editable(r, who)
                ],
            }

    def mine(c: Connection, who: Caller, key: int) -> Any:
        want = c.exec_driver_sql("select * from wants where id=?", (key,)).first()
        if not want:
            raise HTTPException(404, "That game is not on the list.")
        if not own(want, who):
            raise HTTPException(403, "Someone else wants this game.")
        return want

    @members.post("/wants/{key}/arrival")
    def arrival(req: Request, key: int, form: Arrival) -> dict[str, bool]:
        who = adult(req)
        with db.begin() as c:
            if form.collection:
                shelves.find(c, who, form.collection, edit=True)
            if mine(c, who, key).sent:
                raise HTTPException(404, "That game is not waiting on the list.")
            c.exec_driver_sql(
                "update wants set collection=? where id=?", (form.collection, key)
            )
        try:
            deliver(db)
        except Exception:
            log.exception("Sending wanted games failed")
        return {"ok": True}

    @members.post("/wants/{key}/remove")
    def remove(req: Request, key: int) -> dict[str, bool]:
        with db.begin() as c:
            mine(c, adult(req), key)
            c.exec_driver_sql("delete from wants where id=?", (key,))
        return {"ok": True}
