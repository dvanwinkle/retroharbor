"""Games the owner wants, ticked off when a matching file joins the library.
It only watches the library: nothing here looks for or fetches game files."""

import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine

from . import devices, igdb

DETAILS = 600  # seconds a new game may wait for IGDB details before it is sent
log = logging.getLogger(__name__)


class Owned:
    """Present library games by IGDB match, and by normalized title."""

    def __init__(self, c: Connection) -> None:
        self.matches: dict[int, list[Any]] = {}
        self.titles: dict[str, list[Any]] = {}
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

    def find(self, key: int, name: str, folders: list[str], only: bool) -> list[Any]:
        """Games that are this IGDB game. A title alone counts only in folders
        for its systems; an IGDB match counts anywhere unless `only` is set."""

        def inside(row: Any) -> bool:
            return Path(row.path).parts[0] in folders

        found = [r for r in self.matches.get(key, []) if not only or inside(r)]
        found += [r for r in self.titles.get(igdb.normal(name), []) if inside(r)]
        return found


def arrived(owned: Owned, want: Any) -> Any:
    found = owned.find(
        want.id, want.name, json.loads(want.folders), only=bool(want.system)
    )
    return found[0] if found else None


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
        try:
            with db.begin() as c:
                c.exec_driver_sql("begin immediate")
                if configured and pending(c, game.id):
                    continue
                # The owner may have changed or removed it meanwhile.
                if not c.exec_driver_sql(
                    "update wants set sent=?,detail='' where id=? and collection=? and sent is null",
                    (game.id, want.id, want.collection),
                ).rowcount:
                    continue
                c.exec_driver_sql(
                    "insert or ignore into members values(?,?)",
                    (want.collection, game.id),
                )
                devices.resync(c, want.collection)
                c.exec_driver_sql(
                    "insert into audit(event) values(?)",
                    (f"wanted game added to collection {want.collection}",),
                )
        except HTTPException as exc:  # nothing was changed; tried again later
            with db.begin() as c:
                c.exec_driver_sql(
                    "update wants set detail=? where id=?", (str(exc.detail), want.id)
                )


def pending(c: Connection, game: str) -> bool:
    """A game just filed by the inbox whose details are still being fetched."""
    return bool(
        c.exec_driver_sql(
            """select 1 from inbox i join files f on f.sha=i.sha
            where f.game=? and i.state='filed' and i.changed>unixepoch()-?
            and not exists(select 1 from igdb where game=f.game)
            and not exists(select 1 from media where game=f.game and kind='json')""",
            (game, DETAILS),
        ).first()
    )


class Arrival(BaseModel):
    collection: int | None = Field(default=None, gt=0)


def register(admin: APIRouter, db: Engine) -> None:
    @admin.get("/wants")
    def wants() -> dict[str, Any]:
        with db.connect() as c:
            owned = Owned(c)
            items = []
            for want in c.exec_driver_sql("select * from wants order by at desc,id"):
                game = arrived(owned, want)
                items.append(
                    {
                        "id": want.id,
                        "name": want.name,
                        "year": want.year,
                        "cover": want.cover,
                        "systems": json.loads(want.systems),
                        "collection": want.collection,
                        "state": "sent"
                        if want.sent
                        else "arrived"
                        if game
                        else "waiting",
                        "file": Path(game.path).name if game else "",
                        "detail": want.detail,
                    }
                )
            users: dict[int, list[str]] = {}
            for row in c.exec_driver_sql(
                "select collection,name from devices where collection is not null and state='approved' order by name"
            ):
                users.setdefault(row.collection, []).append(row.name)
            groups = [
                {"id": r.id, "name": r.name, "devices": users.get(r.id, [])}
                for r in c.exec_driver_sql(
                    "select id,name from collections order by name"
                )
            ]
        return {"items": items, "collections": groups}

    @admin.post("/wants/{key}/arrival")
    def arrival(key: int, form: Arrival) -> dict[str, bool]:
        with db.begin() as c:
            if (
                form.collection
                and not c.exec_driver_sql(
                    "select 1 from collections where id=?", (form.collection,)
                ).first()
            ):
                raise HTTPException(404, "Unknown collection")
            if not c.exec_driver_sql(
                "update wants set collection=?,detail='' where id=? and sent is null",
                (form.collection, key),
            ).rowcount:
                raise HTTPException(404, "That game is not waiting on the list.")
        try:
            deliver(db)
        except Exception:
            log.exception("Sending wanted games failed")
        return {"ok": True}

    @admin.post("/wants/{key}/remove")
    def remove(key: int) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("delete from wants where id=?", (key,))
        return {"ok": True}
