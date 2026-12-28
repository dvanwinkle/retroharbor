"""Global, personal and handheld collections, and which follow which (decision 036).

Global ones are the administrator's. Personal ones belong to one user and may
follow global ones. Each handheld has exactly one, which may also follow its
owner's personal ones. Nothing else can be followed, so there are no cycles."""

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine
from sqlalchemy.exc import IntegrityError

from . import devices, family, policy
from .accounts import Caller, caller

KIND = "case when s.device is not null then 'device' when s.person is not null then 'personal' else 'global' end"
# A collection and everything it follows.
TREE = "with recursive tree(id) as (values(?) union select source from follows join tree on collection=tree.id) "


class Collection(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    games: list[str] = Field(default_factory=list, max_length=5000)
    follow: list[int] = Field(default_factory=list, max_length=200)


class CollectionEdit(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    add: list[str] = Field(default_factory=list, max_length=5000)
    remove: list[str] = Field(default_factory=list, max_length=5000)
    follow: list[int] = Field(default_factory=list, max_length=200)
    unfollow: list[int] = Field(default_factory=list, max_length=200)


def visible(c: Connection, who: Caller) -> list[Any]:
    """Global ones for everyone, and the caller's own. Personal collections are
    private: the administrator sees only the names a handheld follows."""
    own = "d.state='approved'" + ("" if who.admin else " and d.person=:person")
    return list(
        c.exec_driver_sql(
            f"""select s.id,coalesce(d.name,s.name) name,{KIND} kind,s.device,
            coalesce(d.person,s.person) person from collections s left join devices d on d.id=s.device
            where (s.person is null and s.device is null) or s.person=:person or (s.device is not null and {own})
            order by s.device is not null,s.person is not null,name collate nocase""",
            {"person": who.person},
        )
    )


def find(c: Connection, who: Caller, key: int, edit: bool = False) -> Any:
    row = next((r for r in visible(c, who) if r.id == key), None)
    if row is None:
        raise HTTPException(404, "Unknown collection")
    if edit and not editable(row, who):
        raise HTTPException(403, "Only the administrator can change this collection.")
    return row


def editable(row: Any, who: Caller) -> bool:
    return who.admin or row.kind != "global"


def contents(c: Connection, key: int) -> list[str]:
    """Every game in a collection, its own and followed."""
    return list(
        c.exec_driver_sql(
            TREE
            + "select distinct game from members where collection in (select id from tree)",
            (key,),
        ).scalars()
    )


def users(c: Connection, key: int) -> list[Any]:
    """Approved handhelds that get games from a collection."""
    return list(
        c.exec_driver_sql(
            """with recursive up(id) as (values(?) union select collection from follows join up on source=up.id)
            select id,name from devices where state='approved' and collection in (select id from up) order by name""",
            (key,),
        )
    )


def follow(c: Connection, row: Any, source: int) -> None:
    other = c.exec_driver_sql(
        "select person,device from collections where id=?", (source,)
    ).first()
    mine = other and other.person == row.person and row.person is not None
    if not other or other.device or (other.person is not None and not mine):
        raise HTTPException(404, "Unknown collection")
    if row.kind == "global" or (row.kind == "personal" and other.person is not None):
        raise HTTPException(
            409,
            "Your collections can follow global ones, and a handheld’s can follow both.",
        )
    c.exec_driver_sql("insert or ignore into follows values(?,?)", (row.id, source))


def fill(c: Connection, who: Caller, row: Any, games: list[str]) -> None:
    hidden = set(policy.blocked(c, who.person))
    for game in set(games):
        if (
            game in hidden
            or not c.exec_driver_sql("select 1 from games where id=?", (game,)).first()
        ):
            raise HTTPException(409, "Choose games from the library.")
        c.exec_driver_sql("insert or ignore into members values(?,?)", (row.id, game))
        if row.kind == "device":
            family.ask(c, row.person, game, approve=who.admin)


def create_for(c: Connection, device: str) -> None:
    """Give a handheld its own collection. Safe to repeat."""
    c.exec_driver_sql(
        "insert or ignore into collections(name,device) select name,id from devices where id=?",
        (device,),
    )
    c.exec_driver_sql(
        "update devices set collection=(select id from collections where device=devices.id) where id=?",
        (device,),
    )


def release(c: Connection, device: str) -> None:
    """Stop following personal collections that are not the new owner's."""
    c.exec_driver_sql(
        """delete from follows where collection=(select collection from devices where id=:id)
        and source in (select s.id from collections s where s.person is not null
        and s.person is not (select person from devices where id=:id))""",
        {"id": device},
    )


def describe(c: Connection, who: Caller, rows: list[Any]) -> list[dict[str, Any]]:
    hidden = json.dumps(policy.blocked(c, who.person))
    out = []
    for r in rows:
        games = c.exec_driver_sql(
            "select game from members where collection=? and game not in (select value from json_each(?)) order by game",
            (r.id, hidden),
        )
        out.append(
            {
                "id": r.id,
                "name": r.name,
                "kind": r.kind,
                "person": r.person,
                "device": r.device,
                "editable": editable(r, who),
                "games": list(games.scalars()),
                "follows": [
                    dict(f._mapping)
                    for f in c.exec_driver_sql(
                        f"select s.id,s.name,{KIND} kind from follows join collections s on s.id=source where collection=? order by s.name",
                        (r.id,),
                    )
                ],
                "total": c.exec_driver_sql(
                    TREE
                    + "select count(distinct game) from members where collection in (select id from tree) and game not in (select value from json_each(?))",
                    (r.id, hidden),
                ).scalar_one(),
            }
        )
    return out


def register(members: APIRouter, db: Engine) -> None:
    @members.get("/collections")
    def collections(req: Request) -> list[dict[str, Any]]:
        who = caller(req)
        with db.connect() as c:
            c.exec_driver_sql("begin")
            return describe(c, who, visible(c, who))

    @members.get("/collections/{key}")
    def collection(req: Request, key: int) -> dict[str, Any]:
        """One collection with every game in it and where each comes from."""
        who = caller(req)
        with db.connect() as c:
            c.exec_driver_sql("begin")
            row = find(c, who, key)
            hidden = set(policy.blocked(c, who.person))
            states = devices.states(c, row.device) if row.device else {}
            asked = family.asked(c, row.person) if row.device else {}
            result = describe(c, who, [row])[0]
            result["contents"] = [
                {
                    "id": g.id,
                    "title": g.title,
                    "platform": g.platform,
                    "cover": g.cover,
                    "own": bool(g.own),
                    "from": json.loads(g.sources),
                    **(states.get(g.id, {"state": ""}) if row.device else {}),
                    **(
                        {"request": asked.get(g.id)}
                        if states.get(g.id, {}).get("state") == "approval"
                        else {}
                    ),
                }
                for g in c.exec_driver_sql(
                    TREE
                    + """select g.id,coalesce(json_extract(cast(j.body as text),'$.title'),g.title) title,
                    coalesce(p.label,g.platform) platform,exists(select 1 from media where game=g.id and kind='png') cover,
                    max(m.collection=?) own,json_group_array(m.collection) filter(where m.collection!=?) sources
                    from members m join tree on tree.id=m.collection join games g on g.id=m.game
                    left join media j on j.game=g.id and j.kind='json' left join platform_names p on p.source=g.platform
                    group by g.id order by fold(coalesce(json_extract(cast(j.body as text),'$.title'),g.title)),title,g.id""",
                    (key, key, key),
                )
                if g.id not in hidden
            ]
            return result

    @members.post("/collections", status_code=201)
    def create(req: Request, form: Collection) -> dict[str, int]:
        """The administrator makes global collections, everyone else their own."""
        who = caller(req)
        try:
            with db.begin() as c:
                c.exec_driver_sql("begin immediate")
                key = c.exec_driver_sql(
                    "insert into collections(name,person) values(?,?) returning id",
                    (form.name, who.person),
                ).scalar_one()
                row = find(c, who, key)
                fill(c, who, row, form.games)
                for source in form.follow:
                    follow(c, row, source)
                c.exec_driver_sql(
                    "insert into audit(event) values('collection created')"
                )
                return {"id": key}
        except IntegrityError:
            raise HTTPException(409, "Choose a unique name.") from None

    @members.post("/collections/{key}")
    def edit(req: Request, key: int, form: CollectionEdit) -> dict[str, int]:
        """Change a collection and sync the handhelds that get games from it."""
        who = caller(req)
        try:
            with db.begin() as c:
                c.exec_driver_sql("begin immediate")
                row = find(c, who, key, edit=True)
                if form.name and row.device:
                    raise HTTPException(
                        409, "A handheld’s collection is named after it."
                    )
                if form.name:
                    c.exec_driver_sql(
                        "update collections set name=? where id=?", (form.name, key)
                    )
                fill(c, who, row, form.add)
                for game in set(form.remove):
                    c.exec_driver_sql(
                        "delete from members where collection=? and game=?",
                        (key, game),
                    )
                for source in form.follow:
                    follow(c, row, source)
                for source in form.unfollow:
                    c.exec_driver_sql(
                        "delete from follows where collection=? and source=?",
                        (key, source),
                    )
                c.exec_driver_sql(
                    "insert into audit(event) values(?)", (f"collection {key} edited",)
                )
                devices.resync(c, key)
                return {"id": key}
        except IntegrityError:
            raise HTTPException(409, "Choose a unique name.") from None

    @members.post("/collections/{key}/remove")
    def remove(req: Request, key: int) -> dict[str, bool]:
        """Delete a collection. Games stay in the library."""
        who = caller(req)
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            row = find(c, who, key, edit=True)
            if row.device:
                raise HTTPException(409, "Every handheld keeps its own collection.")
            affected = users(c, key)
            c.exec_driver_sql(
                "delete from follows where collection=? or source=?", (key, key)
            )
            c.exec_driver_sql("delete from members where collection=?", (key,))
            c.exec_driver_sql(
                "update wants set collection=null where collection=?", (key,)
            )
            c.exec_driver_sql("delete from collections where id=?", (key,))
            for device in affected:
                devices.sync(c, device.id)
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"collection {key} removed",)
            )
        return {"ok": True}
