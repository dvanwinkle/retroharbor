"""API tokens for the owner's own apps (decision 033).
A token reaches only the routes listed here, so a new route starts out closed."""

import hashlib
import secrets
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine

PREFIX = "Bearer rh_"
READ = {
    "/library",
    "/games/{key}",
    "/games/{key}/screenshots/{image}",
    "/collections",
    "/covers/{game}",
    "/devices",
    "/family",
    "/find",
    "/find/cover/{image}",
    "/find/systems",
    "/firmware",
    "/igdb",
    "/inbox",
    "/policies",
    "/saves",
    "/wants",
}
MANAGE = {
    "/collections",
    "/collections/{key}",
    "/devices/{key}/assign",
    "/fulfillment/{offer}",
    "/igdb/match",
    "/igdb/review/{game}",
    "/inbox/check",
    "/inbox/upload",
    "/inbox/{key}",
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


def authorize(db: Engine, req: Request) -> None:
    """Admit a token to a listed route. It never falls back to a session."""
    secret = req.headers["authorization"].removeprefix("Bearer ")
    with db.connect() as c:
        row = c.exec_driver_sql(
            "select id,manage,coalesce(used,0)<unixepoch()-60 stale from tokens where hash=?",
            (digest(secret),),
        ).first()
    if not row:
        raise HTTPException(401, "Unknown or revoked token")
    path = req.scope["route"].path.removeprefix("/api/v1")
    write = req.method != "GET"
    if path not in (MANAGE if write else READ):
        raise HTTPException(403, "Tokens cannot use this route")
    if write and not row.manage:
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


def register(admin: APIRouter, db: Engine) -> None:
    @admin.get("/tokens")
    def tokens() -> list[dict[str, Any]]:
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select id,name,case manage when 1 then 'manage' else 'read' end access,created,used from tokens order by id"
                )
            ]

    @admin.post("/tokens", status_code=201)
    def create(form: Token) -> dict[str, Any]:
        """The secret is returned once. Only its hash is kept."""
        secret = "rh_" + secrets.token_urlsafe(32)
        with db.begin() as c:
            key = c.exec_driver_sql(
                "insert into tokens(name,hash,manage) values(?,?,?) returning id",
                (form.name, digest(secret), form.access == "manage"),
            ).scalar_one()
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
