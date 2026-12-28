"""Household membership, explicit eligibility and independent approvals."""

from collections.abc import Callable
from typing import Any, Literal

from argon2 import PasswordHasher
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from . import devices, tokens
from .pictures import picture
from .policy import ESRB, PEGI, RATING, Rules, permits


class Account(BaseModel):
    name: str = Field(pattern=r"^\S+$", max_length=60)
    password: str = Field(min_length=12, max_length=256)
    role: Literal["standard", "child"]
    rules: Rules | None = None  # none means every game


class Password(BaseModel):
    password: str = Field(min_length=12, max_length=256)


class Share(BaseModel):
    collection: int | None = Field(default=None, gt=0, lt=2**63)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    people: list[int] = Field(min_length=1, max_length=100)


class Label(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=50)


class Decision(BaseModel):
    # The status the administrator saw. Another one means it changed meanwhile.
    was: Literal["pending", "approved", "declined"] = "pending"
    # One of the player's handhelds to put an approved game on.
    device: str | None = Field(default=None, min_length=1, max_length=64)


class Binding(BaseModel):
    game: str = Field(pattern="^[a-f0-9]{64}$")


def require(c: Connection, person: int, offer: int) -> None:
    game = c.exec_driver_sql("select game from offers where id=?", (offer,)).scalar()
    if (
        not permits(c, person, game)
        or not c.exec_driver_sql(
            "select 1 from eligible where person=? and offer=?", (person, offer)
        ).first()
    ):
        raise HTTPException(403, "Not available")


def rows(c: Connection, sql: str, *args: Any) -> list[dict[str, Any]]:
    return [dict(r._mapping) for r in c.exec_driver_sql(sql, args)]


def approved(c: Connection, person: int) -> set[str]:
    return set(
        c.exec_driver_sql(
            "select o.game from requests r join offers o on o.id=r.offer join eligible e using(person,offer) where r.person=? and r.status='approved' and o.game is not null",
            (person,),
        ).scalars()
    )


def offer_for(c: Connection, game: str | None, title: str) -> int:
    key = c.exec_driver_sql("select id from offers where game=?", (game,)).scalar()
    if key is None:
        key = c.exec_driver_sql(
            "insert into offers(game,title) values(?,?) returning id", (game, title)
        ).scalar_one()
    return int(key)


def record(c: Connection, person: int, offer: int, approve: bool) -> bool:
    """Open a request, or approve it. An open request or an approval stays as it
    is when asked again, so each game has at most one request to review."""
    return bool(
        c.exec_driver_sql(
            """insert into requests(person,offer,status) values(?,?,?) on conflict(person,offer) do update
            set status=excluded.status,rowid=(select max(rowid)+1 from requests)
            where status in ('cancelled','declined') or (status='pending' and excluded.status='approved')
            returning offer""",
            (person, offer, "approved" if approve else "pending"),
        ).first()
    )


def listing(
    c: Connection, offer: int | None = None, person: int | None = None
) -> list[dict[str, Any]]:
    """Requests, the latest first, each with the player's handhelds that list the
    game and what became of it there. A title without a file has only the
    handheld it was approved for, while that is still the player's."""
    found = rows(
        c,
        """select r.person,r.offer,p.name,o.title,r.status,o.game,r.device from requests r
        join people p on p.id=r.person join offers o on o.id=r.offer
        where p.active and r.offer=coalesce(?,r.offer) and r.person=coalesce(?,r.person) order by r.rowid desc""",
        offer,
        person,
    )
    people = {r["person"] for r in found}
    owned = [
        (d, devices.states(c, d["id"]))
        for d in rows(
            c, "select id,name,person from devices where state='approved' order by name"
        )
        if d["person"] in people
    ]
    for r in found:
        chosen = r.pop("device")
        r["handhelds"] = [
            {
                "id": d["id"],
                "name": d["name"],
                **states.get(r["game"], {"state": "missing"}),
            }
            for d, states in owned
            if d["person"] == r["person"]
            and (r["game"] in states if r["game"] else d["id"] == chosen)
        ]
    return found


def place(c: Connection, person: int, game: str, device: str) -> bool:
    """Add a game to one of a user's handhelds, if it is still theirs."""
    return bool(
        c.exec_driver_sql(
            """insert into members select collection,? from devices
            where id=? and person=? and state='approved'
            on conflict do update set game=game returning game""",
            (game, device, person),
        ).first()
    )


def asked(c: Connection, person: int | None) -> dict[str, str]:
    """The status of a user's request for each game, an open one first."""
    found = c.exec_driver_sql(
        "select o.game,r.status from requests r join offers o on o.id=r.offer where r.person=? and o.game is not null order by r.status='pending'",
        (person,),
    )
    return {r.game: r.status for r in found}


def ask(c: Connection, person: int | None, game: str, approve: bool) -> None:
    """A game picked for a child's handheld needs approval. Picking it is the
    request, or the approval when the administrator does it."""
    if (
        person is None
        or not c.exec_driver_sql(
            "select 1 from people where id=? and role='child'", (person,)
        ).first()
    ):
        return
    title = c.exec_driver_sql(
        "select title from games where id=?", (game,)
    ).scalar_one()
    offer = offer_for(c, game, title)
    c.exec_driver_sql("insert or ignore into eligible values(?,?)", (person, offer))
    if record(c, person, offer, approve) and approve:
        c.exec_driver_sql(
            "insert into audit(event) values(?)",
            (f"request {person}/{offer} approved",),
        )


def register(
    private: APIRouter,
    api: APIRouter,
    db: Engine,
    member: Callable[[Request], int],
    hasher: PasswordHasher,
) -> None:
    @private.post("/people")
    def create(form: Account) -> dict[str, int]:
        password = hasher.hash(form.password)
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            for name, active in c.exec_driver_sql(
                "select name,1 active from admin union all select name,active from people order by active desc"
            ):
                if name.casefold() == form.name.casefold():
                    raise HTTPException(
                        409,
                        "Username taken"
                        if active
                        else f"{name} is a disabled account. Enable it under Disabled accounts, or choose another name.",
                    )
            key = c.exec_driver_sql(
                "insert into people(name,password,role) values(?,?,?) returning id",
                (form.name, password, form.role),
            ).scalar_one()
            if form.rules:
                c.exec_driver_sql(
                    "insert into policies values(?,?,1,0)",
                    (key, form.rules.model_dump_json()),
                )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"account created {key}",)
            )
            return {"id": key}

    @private.post("/people/{person}/disable")
    def disable(person: int) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("update people set active=0 where id=?", (person,))
            tokens.end_sign_ins(c, person)
            c.exec_driver_sql(
                "update devices set state='revoked' where person=?", (person,)
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"disabled {person}",)
            )
        return {"disabled": True}

    @private.post("/people/{person}/enable")
    def enable(person: int) -> dict[str, bool]:
        """Bring a disabled account back as it was. Its handhelds stay revoked."""
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            active = c.exec_driver_sql(
                "select active from people where id=?", (person,)
            ).scalar()
            if active is None:
                raise HTTPException(404, "Unknown user")
            if not active:
                # A sign-in that was under way while disabling must not revive.
                tokens.end_sign_ins(c, person)
                c.exec_driver_sql("update people set active=1 where id=?", (person,))
                c.exec_driver_sql(
                    "insert into audit(event) values(?)", (f"enabled {person}",)
                )
        return {"enabled": True}

    @private.post("/people/{person}/password")
    def reset(person: int, form: Password) -> dict[str, bool]:
        """Set a new password for someone who forgot theirs."""
        password = hasher.hash(form.password)
        with db.begin() as c:
            if not c.exec_driver_sql(
                "update people set password=? where id=? and active=1",
                (password, person),
            ).rowcount:
                raise HTTPException(404, "Unknown user")
            tokens.end_sign_ins(c, person)
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"password reset {person}",)
            )
        return {"ok": True}

    @private.post("/share")
    def share(form: Share) -> dict[str, list[int]]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if form.collection:
                choices = rows(
                    c,
                    "select game,title from members join games on game=games.id where collection=?",
                    form.collection,
                )
            elif form.title and form.title.strip():
                choices = [{"game": None, "title": form.title.strip()}]
            else:
                choices = []
            if not choices:
                raise HTTPException(422, "Choose games or enter a catalog title.")
            ids = []
            for item in choices:
                key = offer_for(c, item["game"], item["title"])
                for person in set(form.people):
                    if not c.exec_driver_sql(
                        "select 1 from people where id=? and active=1", (person,)
                    ).first():
                        raise HTTPException(404, "Unknown player")
                    c.exec_driver_sql(
                        "insert or ignore into eligible values(?,?)", (person, key)
                    )
                ids.append(key)
            c.exec_driver_sql(
                "insert into audit(event) values('shared catalog choices')"
            )
            return {"offers": ids}

    @private.get("/family")
    def family() -> dict[str, Any]:
        with db.connect() as c:
            c.exec_driver_sql("begin")
            known = ",".join(f"'{r}'" for r in ESRB + PEGI)
            return {
                "games": c.exec_driver_sql("select count(*) from games").scalar_one(),
                "unrated": c.exec_driver_sql(
                    f"select count(*) from games g where {RATING} not in ({known})"
                ).scalar_one(),
                "people": rows(c, "select id,name,role from people where active=1"),
                "disabled": rows(
                    c, "select id,name,role from people where active=0 order by name"
                ),
                "devices": rows(
                    c,
                    "select id,name,person,revision from devices where state='approved'",
                ),
                "requests": listing(c),
                "waiting": rows(
                    c,
                    "select o.id,o.title from fulfillment f join offers o on o.id=f.offer where o.game is null",
                ),
            }

    @private.post("/requests/{person}/{offer}/{action}")
    def decide(
        person: int,
        offer: int,
        action: Literal["approved", "declined"],
        form: Decision | None = None,
    ) -> dict[str, Any]:
        """Decide a request, or change an earlier decision. An approval can put
        the game on one of the player's handhelds."""
        was = form.was if form else "pending"
        device = form.device if form else None
        if device and action != "approved":
            raise HTTPException(422, "Only an approval can name a handheld.")
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            game = c.exec_driver_sql(
                "select game from offers where id=?", (offer,)
            ).scalar()
            if action == "approved":
                if not permits(c, person, game):
                    raise HTTPException(
                        403,
                        "This player's play rules block it. Change them under Family first.",
                    )
                require(c, person, offer)
            if (
                device
                and not c.exec_driver_sql(
                    "select 1 from devices where id=? and person=? and state='approved'",
                    (device, person),
                ).first()
            ):
                raise HTTPException(
                    409,
                    "That handheld is not this player's any more. Reload and choose again.",
                )
            if (
                was == action
                or not c.exec_driver_sql(
                    "update requests set status=?,device=?,rowid=(select max(rowid)+1 from requests) where person=? and offer=? and status=? returning offer",
                    # A game with a file goes there now, any other when it is linked.
                    (action, None if game else device, person, offer, was),
                ).first()
            ):
                raise HTTPException(
                    409, "This request has changed. Check it and decide again."
                )
            if action == "approved":
                c.exec_driver_sql(
                    "insert or ignore into fulfillment(offer) select id from offers where id=? and game is null",
                    (offer,),
                )
                if game and device:
                    place(c, person, game, device)
            elif was == "approved":
                # A linked catalog title can be a second approval of one game.
                for twin in c.exec_driver_sql(
                    """update requests set status='declined',device=null where person=:person and status='approved'
                    and offer in (select id from offers where game=(select game from offers where id=:id)) returning offer""",
                    {"person": person, "id": offer},
                ).scalars():
                    c.exec_driver_sql(
                        "insert into audit(event) values(?)",
                        (f"request {person}/{twin} declined, same game as {offer}",),
                    )
                # Nobody else may be waiting for a file for it.
                c.exec_driver_sql(
                    "delete from fulfillment where offer=:id and not exists(select 1 from requests where offer=:id and status='approved')",
                    {"id": offer},
                )
            if "approved" in (action, was):
                devices.resync_person(c, person)
            told = "no longer approved" if was == "approved" else action
            c.exec_driver_sql(
                "insert into notices(person,message) select ?,title||' · '||? from offers where id=?",
                (person, told, offer),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (
                    f"request {person}/{offer} {action}"
                    + ("" if was == "pending" else f", was {was}")
                    + (f", for handheld {device}" if device else ""),
                ),
            )
            [now] = listing(c, offer, person) or [{"handhelds": []}]
            return {"status": action, "handhelds": now["handhelds"]}

    @private.post("/fulfillment/{offer}")
    def fulfill(offer: int, form: Binding) -> dict[str, Any]:
        """Give an approved title its game, and send it to the handhelds chosen
        when it was approved and to any that already list it."""
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if not c.exec_driver_sql(
                """update offers set game=? where id=? and game is null and exists(select 1 from files where game=? and present) and exists(select 1 from fulfillment where offer=?) returning id""",
                (form.game, offer, form.game, offer),
            ).first():
                raise HTTPException(
                    409, "Select one available game for an outstanding request."
                )
            for r in rows(
                c,
                "select person,device from requests where offer=? and status='approved'",
                offer,
            ):
                if r["device"] and place(c, r["person"], form.game, r["device"]):
                    c.exec_driver_sql(
                        "insert into audit(event) values(?)",
                        (
                            f"request {r['person']}/{offer} added to handheld {r['device']}",
                        ),
                    )
                devices.resync_person(c, r["person"])
                # Its rating is known only now, and play rules may block it.
                if permits(c, r["person"], form.game):
                    c.exec_driver_sql(
                        "insert into notices(person,message) values(?,'Game available')",
                        (r["person"],),
                    )
            c.exec_driver_sql("update requests set device=null where offer=?", (offer,))
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"fulfilled {offer}",)
            )
            return {
                "available": True,
                "requests": [r for r in listing(c, offer) if r["status"] == "approved"],
            }

    @api.get("/player")
    def player(req: Request) -> dict[str, Any]:
        person = member(req)
        with db.connect() as c:
            result: dict[str, Any] = {
                "choices": rows(
                    c,
                    """select o.id,o.game,o.title,case when r.status='approved' then
    case when exists(select 1 from desired d join devices v on v.id=d.device where v.person=e.person and v.state='approved' and d.game=o.game and v.applied=v.revision and not exists(select 1 from skips s where s.device=d.device and s.game=d.game)) then 'ready'
    when exists(select 1 from desired d join devices v on v.id=d.device where v.person=e.person and v.state='approved' and d.game=o.game and (v.report='failed' or exists(select 1 from skips s where s.device=d.device and s.game=d.game))) then 'failed'
    when exists(select 1 from desired d join devices v on v.id=d.device where v.person=e.person and v.state='approved' and d.game=o.game) then 'deploying'
    when exists(select 1 from files where game=o.game and present) then 'available' else 'waiting' end
    else coalesce(r.status,'eligible') end status,
    exists(select 1 from media where game=o.game and kind='png') cover from eligible e join offers o on o.id=e.offer left join requests r using(person,offer) where e.person=? order by o.title""",
                    person,
                ),
                "favorites": rows(
                    c,
                    "select label,offer from favorites join eligible using(person,offer) where person=?",
                    person,
                ),
                "devices": rows(
                    c,
                    "select name from devices where person=? and state='approved'",
                    person,
                ),
                "notices": rows(
                    c,
                    "select id,message from notices where person=? order by id desc limit 10",
                    person,
                ),
            }

            result["choices"] = [
                r for r in result["choices"] if permits(c, person, r.pop("game"))
            ]
            visible = {item["id"] for item in result["choices"]}
            result["favorites"] = [
                r for r in result["favorites"] if r["offer"] in visible
            ]
            rules = c.exec_driver_sql(
                "select json_extract(rules,'$.daily'),extension>unixepoch() from policies where person=?",
                (person,),
            ).first()
            result["daily"] = rules[0] if rules else None
            result["extended"] = bool(rules and rules[1])
            result["seconds"] = c.exec_driver_sql(
                "select coalesce(sum(seconds),0) from usage u join devices d on u.device=d.id where d.person=? and day=date('now')",
                (person,),
            ).scalar()
            return result

    @api.get("/player/{offer}/cover")
    def player_cover(req: Request, offer: int) -> Response:
        person = member(req)
        with db.connect() as c:
            require(c, person, offer)
            body = c.exec_driver_sql(
                "select m.body from offers o join media m on m.game=o.game and m.kind='png' where o.id=?",
                (offer,),
            ).scalar()
            if not body:
                raise HTTPException(404, "No artwork")
            return picture(req, body, "image/png")

    @api.post("/player/{offer}/request")
    def request(req: Request, offer: int) -> dict[str, bool]:
        person = member(req)
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            require(c, person, offer)
            record(c, person, offer, approve=False)
            return {"requested": True}

    @api.post("/player/{offer}/favorite")
    def favorite(req: Request, offer: int, form: Label) -> dict[str, bool]:
        person = member(req)
        with db.begin() as c:
            require(c, person, offer)
            c.exec_driver_sql(
                "insert or ignore into favorites values(?,?,?)",
                (person, form.name, offer),
            )
            return {"saved": True}

    @api.post("/player/{offer}/cancel")
    def cancel(req: Request, offer: int) -> dict[str, bool]:
        person = member(req)
        with db.begin() as c:
            if not c.exec_driver_sql(
                "update requests set status='cancelled' where status='pending' and person=? and offer=? returning offer",
                (person, offer),
            ).first():
                raise HTTPException(409, "Only pending requests can be cancelled")
            return {"cancelled": True}
