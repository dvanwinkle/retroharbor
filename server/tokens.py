"""API tokens for the owner's own apps (decision 033).
An owner's token reaches only the routes listed here, so a new route starts out
closed. A user's sign-in acts as that user, and each route decides (decision 036)."""

import hashlib
import secrets
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from .accounts import Caller

PREFIX = "Bearer rh_"
IDLE = 90 * 86400  # seconds an unused app sign-in keeps working
READ = {
    "/library",
    "/games/{key}",
    "/games/{key}/screenshots/{image}",
    "/collections",
    "/collections/{key}",
    "/covers/{game}",
    "/devices",
    "/family",
    "/find",
    "/find/cover/{image}",
    "/find/systems",
    "/firmware",
    "/igdb",
    "/igdb/games/{game}",
    "/inbox",
    "/policies",
    "/saves",
    "/session",
    "/wants",
}
MANAGE = {
    "/collections",
    "/collections/{key}",
    "/collections/{key}/remove",
    "/devices/{key}/assign",
    "/devices/{key}/owner",
    "/devices/{key}/sync",
    "/fulfillment/{offer}",
    "/igdb/games/{game}",
    "/igdb/match",
    "/igdb/review/{game}",
    "/inbox/check",
    "/inbox/upload",
    "/inbox/{key}",
    "/logout",
    "/platforms",
    "/policies/{person}/extend",
    "/requests/{person}/{offer}/{action}",
    "/scan",
    "/share",
    "/wants",
    "/wants/{key}/arrival",
    "/wants/{key}/remove",
}


class Token(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)
    access: Literal["read", "manage"]


def presented(req: Request) -> bool:
    return req.headers.get("authorization", "").startswith(PREFIX)


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def sent(req: Request) -> str:
    return req.headers["authorization"].removeprefix("Bearer ")


def issue(
    c: Connection,
    name: str,
    manage: bool,
    person: int | None = None,
    login: bool = False,
) -> tuple[int, str]:
    """The secret is returned once. Only its hash is kept."""
    secret = "rh_" + secrets.token_urlsafe(32)
    key = c.exec_driver_sql(
        "insert into tokens(name,hash,manage,person,login) values(?,?,?,?,?) returning id",
        (name, digest(secret), manage, person, login),
    ).scalar_one()
    return int(key), secret


def sign_out(db: Engine, req: Request) -> None:
    """End an app's own sign-in. Tokens made in Settings are revoked there."""
    with db.begin() as c:
        if not c.exec_driver_sql(
            "delete from tokens where hash=? and login=1", (digest(sent(req)),)
        ).rowcount:
            raise HTTPException(403, "Revoke this token in Settings")


def end_sign_ins(c: Connection, person: int | None, keep: str = "") -> None:
    """End an account's browser and app sign-ins, except one by its hash."""
    c.exec_driver_sql(
        "delete from sessions where person is ? and token!=?", (person, keep)
    )
    c.exec_driver_sql(
        "delete from tokens where login=1 and person is ? and hash!=?", (person, keep)
    )


def authorize(db: Engine, req: Request) -> Caller:
    """Admit a token. It never falls back to a session."""
    with db.connect() as c:
        row = c.exec_driver_sql(
            """select t.id,t.manage,t.person,p.role,coalesce(used,0)<unixepoch()-60 stale
            from tokens t left join people p on p.id=t.person where hash=?
            and (t.person is null or p.active=1) and (login=0 or coalesce(used,created)>unixepoch()-?)""",
            (digest(sent(req)), IDLE),
        ).first()
    if not row:
        raise HTTPException(401, "Unknown or revoked token")
    path = req.scope["route"].path.removeprefix("/api/v1")
    write = req.method != "GET"
    if row.person is None and path not in (MANAGE if write else READ):
        raise HTTPException(403, "Tokens cannot use this route")
    if write and row.person is None and not row.manage:
        raise HTTPException(403, "This token is read-only")
    if write or row.stale:
        with db.begin() as c:
            c.exec_driver_sql(
                "update tokens set used=unixepoch() where id=?", (row.id,)
            )
            if write:
                c.exec_driver_sql(
                    "insert into audit(event) values(?)",
                    (f"token {row.id} called {path}",),
                )
    return Caller(row.person, row.role or "admin")


def register(admin: APIRouter, db: Engine) -> None:
    @admin.get("/tokens")
    def tokens() -> list[dict[str, Any]]:
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    """select t.id,t.name,case when t.person is not null then 'user' when manage then 'manage' else 'read' end access,
                    created,used,login,p.name person from tokens t left join people p on p.id=t.person
                    where login=0 or coalesce(used,created)>unixepoch()-? order by t.id""",
                    (IDLE,),
                )
            ]

    @admin.post("/tokens", status_code=201)
    def create(form: Token) -> dict[str, Any]:
        with db.begin() as c:
            key, secret = issue(c, form.name, form.access == "manage")
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"token {key} created for {form.access}",),
            )
        return {"id": key, "token": secret}

    @admin.post("/tokens/{key}/revoke")
    def revoke(key: int) -> dict[str, bool]:
        with db.begin() as c:
            if not c.exec_driver_sql("delete from tokens where id=?", (key,)).rowcount:
                raise HTTPException(404, "Unknown token")
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"token {key} revoked",)
            )
        return {"ok": True}
