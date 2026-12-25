"""Local rating filters and per-device simulator budgets."""

import time
from datetime import date
from importlib.resources import files
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import Connection, Engine

from . import devices
from .devices import authorize

ESRB = ("E", "E10+", "T", "M", "AO")
PEGI = ("3", "7", "12", "16", "18")
# From the pinned package, not the system's files, which vary between hosts.
ZONES = frozenset(files("tzdata").joinpath("zones").read_text(encoding="utf-8").split())


# A game's own .json file wins over IGDB.
RATING = """coalesce(nullif((select json_extract(cast(body as text),'$.rating') from media where game=g.id and kind='json'),''),
 (select rating from igdb where game=g.id),'')"""


class Rules(BaseModel):
    daily: int = Field(default=60, ge=0, le=1440)
    weekly: int = Field(default=420, ge=0, le=10080)
    start: int = Field(default=7, ge=0, le=23)
    school: int = Field(default=20, ge=1, le=24)
    weekend: int = Field(default=21, ge=1, le=24)
    # The hours above are local to this IANA zone. Rules saved without one use UTC.
    zone: str = "UTC"
    esrb: Literal["E", "E10+", "T", "M", "AO"] = "E"
    pegi: Literal["3", "7", "12", "16", "18"] = "3"
    unknown: bool = False
    allow: list[str] = Field(default_factory=list, max_length=500)
    deny: list[str] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def schedule(self) -> "Rules":
        if (
            self.start >= min(self.school, self.weekend)
            or self.zone not in ZONES
            or any(len(k) != 64 for k in self.allow + self.deny)
        ):
            raise ValueError("Invalid rules")
        return self


class Receipt(BaseModel):
    revision: int = Field(ge=1, lt=2**63)
    days: dict[date, int] = Field(max_length=100)


def rules(c: Connection, person: int | None) -> Rules | None:
    raw = c.exec_driver_sql(
        "select rules from policies where person=?", (person,)
    ).scalar()
    return Rules.model_validate_json(raw) if raw else None


def renew(c: Connection, person: int | None) -> None:
    """Give a player's rules a higher revision than any other's. A handheld
    refuses a lower one than its last, which may be its previous owner's."""
    c.exec_driver_sql(
        "update policies set revision=(select max(revision) from policies)+1 where person=?",
        (person,),
    )


def permits(c: Connection, person: int, game: str | None) -> bool:
    policy = rules(c, person)
    if not policy:
        return True
    rating = c.exec_driver_sql(
        f"select {RATING} from games g where id=?", (game,)
    ).scalar()
    return allows(policy, game, rating)


def blocked(c: Connection, person: int | None) -> list[str]:
    """Library games a user's rules hide. The administrator has no rules."""
    policy = rules(c, person)
    if not policy:
        return []
    return [
        r.id
        for r in c.exec_driver_sql(f"select g.id,{RATING} rating from games g")
        if not allows(policy, r.id, r.rating)
    ]


def allows(policy: Rules, game: str | None, rating: str | None) -> bool:
    if game in policy.deny:
        return False
    if game in policy.allow:
        return True
    if rating in ESRB:
        return ESRB.index(rating) <= ESRB.index(policy.esrb)
    if rating in PEGI:
        return PEGI.index(rating) <= PEGI.index(policy.pegi)
    return policy.unknown


def register(admin: APIRouter, api: APIRouter, db: Engine) -> None:
    @admin.get("/policies")
    def read() -> list[dict[str, Any]]:
        with db.connect() as c:
            return [
                dict(
                    person=r.person,
                    rules=Rules.model_validate_json(r.rules).model_dump(),
                    revision=r.revision,
                    extension=r.extension,
                    devices=[
                        dict(x._mapping)
                        for x in c.exec_driver_sql(
                            """select d.name,d.policy_received,coalesce(sum(u.seconds) filter(where day=date('now')),0) today from devices d left join usage u on d.id=u.device where d.person=? and d.state='approved' group by d.id""",
                            (r.person,),
                        )
                    ],
                )
                for r in c.exec_driver_sql("select * from policies")
            ]

    @admin.post("/policies/{person}")
    def update(person: int, form: Rules) -> dict[str, int]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if not c.exec_driver_sql(
                "select 1 from people where id=? and active=1", (person,)
            ).first():
                raise HTTPException(404, "Unknown player")
            rev = c.exec_driver_sql(
                "insert into policies values(?,?,1,0) on conflict(person) do update set rules=excluded.rules,revision=revision+1,extension=0 returning revision",
                (person, form.model_dump_json()),
            ).scalar_one()
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"policy {person} revision {rev}",),
            )
            devices.resync_person(c, person)
            return {"revision": rev}

    @admin.post("/policies/{person}/extend")
    def extend(person: int) -> dict[str, int]:
        with db.begin() as c:
            rev = c.exec_driver_sql(
                "update policies set extension=unixepoch()+900,revision=revision+1 where person=? returning revision",
                (person,),
            ).scalar()
            if not rev:
                raise HTTPException(404, "Configure a policy first")
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"extension {person}",)
            )
            return {"revision": rev}

    @api.get("/agent/policy")
    def policy(req: Request, zone: bool = False) -> dict[str, Any]:
        with db.connect() as c:
            c.exec_driver_sql("begin")
            d = authorize(c, req)
            row = c.exec_driver_sql(
                "select * from policies where person=?", (d.person,)
            ).first()
            if not row:
                return {"revision": 0}
            current = Rules.model_validate_json(row.rules)
            if current.zone != "UTC" and not zone:
                # An older agent would read local hours as UTC. Zero means
                # nothing new to it, and an error would stop its whole sync.
                return {"revision": 0}
            now = int(time.time())
            games = [
                k
                for k in c.exec_driver_sql(
                    "select distinct game from desired where device=?", (d.id,)
                ).scalars()
                if permits(c, d.person, k)
            ]
            return {
                "revision": row.revision,
                "issued": now,
                "expires": now + 86400 * 7,
                "rules": current.model_dump(),
                "extension": row.extension,
                "games": games,
            }

    @api.post("/agent/policy/ack")
    def ack(req: Request, form: Receipt) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            d = authorize(c, req)
            if not c.exec_driver_sql(
                "select 1 from policies where person=? and revision=?",
                (d.person, form.revision),
            ).first():
                raise HTTPException(409, "Refresh policy")
            for day, seconds in form.days.items():
                if not 0 <= seconds <= 86400:
                    raise HTTPException(422, "Invalid duration")
                c.exec_driver_sql(
                    "insert into usage values(?,?,?) on conflict(device,day) do update set seconds=max(seconds,excluded.seconds)",
                    (d.id, day.isoformat(), seconds),
                )
            c.exec_driver_sql(
                "update devices set policy_received=? where id=?", (form.revision, d.id)
            )
            return {"received": True}
