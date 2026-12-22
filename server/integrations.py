"""Opt-in machine endpoints with separate read and import capabilities."""

import hashlib
import os
import secrets
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import Engine

from .wants import listing


def register(api: APIRouter, db: Engine, public: str) -> None:
    events = os.getenv("EVENT_TOKEN_SHA256", "")
    importer = os.getenv("IMPORT_TOKEN_SHA256", "")
    wanted = os.getenv("WANTS_TOKEN_SHA256", "")

    def check(req: Request, expected: str) -> None:
        if not public or not expected:
            raise HTTPException(404, "Disabled")
        header = req.headers.get("authorization", "")
        token = header.removeprefix("Bearer ")
        if (
            header == token
            or len(token) < 32
            or not secrets.compare_digest(
                expected, hashlib.sha256(token.encode()).hexdigest()
            )
        ):
            raise HTTPException(401, "Invalid integration credential")

    @api.get("/integrations/events")
    def feed(
        req: Request, after: int = Query(0, ge=0, lt=2**63)
    ) -> list[dict[str, Any]]:
        check(req, events)
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select * from events where id>? order by id limit 100", (after,)
                )
            ]

    @api.get("/integrations/wants")
    def wants(
        req: Request, state: Literal["", "waiting", "arrived", "sent"] = ""
    ) -> list[dict[str, Any]]:
        """The want list, without file names, collections or handhelds."""
        check(req, wanted)
        with db.connect() as c:
            return [
                {k: w[k] for k in ("id", "name", "year", "systems", "state")}
                for w in listing(c)
                if state in ("", w["state"])
            ]

    @api.get("/integrations/waiting")
    def waiting(req: Request) -> list[dict[str, Any]]:
        check(req, importer)
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select o.id,o.title from offers o join fulfillment f on o.id=f.offer where o.game is null and exists(select 1 from requests r join people p on p.id=r.person where p.active and r.offer=o.id and r.status='approved') order by o.id"
                )
            ]

    @api.post("/integrations/rescan", status_code=202)
    def scan(req: Request) -> dict[str, int]:
        check(req, importer)
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if c.exec_driver_sql(
                "select 1 from audit where event='integration scan' and at>unixepoch()-60"
            ).first():
                raise HTTPException(429, "Wait one minute")
            c.exec_driver_sql("insert into audit(event) values('integration scan')")
            c.exec_driver_sql("insert or ignore into jobs(state) values('queued')")
            return {
                "id": c.exec_driver_sql(
                    "select id from jobs where state in ('running','queued')"
                ).scalar_one()
            }
