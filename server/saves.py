"""Bounded immutable per-player save snapshots and explicit restore copies."""

import hashlib
import re
import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import Connection, Engine
from starlette.concurrency import run_in_threadpool

from .devices import authorize

LIMIT = 16 * 1024 * 1024


def assigned(c: Connection, device: str, game: str) -> None:
    if not c.exec_driver_sql(
        "select 1 from desired where device=? and game=?", (device, game)
    ).first():
        raise HTTPException(403, "Assign this game to the target first")


def register(private: APIRouter, api: APIRouter, db: Engine) -> None:
    def check(req: Request, game: str) -> None:
        with db.connect() as c:
            assigned(c, authorize(c, req).id, game)

    def store(
        req: Request, game: str, request_id: str, name: str, body: bytes
    ) -> dict[str, str]:
        sha = hashlib.sha256(body).hexdigest()
        if not body or sha != req.headers.get("x-content-sha256"):
            raise HTTPException(422, "Empty or incomplete save")
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            device = authorize(c, req)
            assigned(c, device.id, game)
            prior = c.exec_driver_sql(
                "select id,game,name,sha from saves where device=? and request=?",
                (device.id, request_id),
            ).first()
            if prior:
                if (prior.game, prior.name, prior.sha) != (game, name, sha):
                    raise HTTPException(409, "Request already used")
                return {"id": prior.id, "sha": sha}
            key = secrets.token_hex(16)
            c.exec_driver_sql(
                "insert into saves(id,device,game,name,sha,body,request) values(?,?,?,?,?,?,?)",
                (key, device.id, game, name, sha, body, request_id),
            )
            c.exec_driver_sql("insert into audit(event) values(?)", ("backup " + key,))
            return {"id": key, "sha": sha}

    # Only receiving runs on the event loop. Waiting for the database there
    # would stop every other request.
    @api.post("/agent/saves/{game}/{request_id}")
    async def upload(
        game: str, request_id: str, req: Request, name: str
    ) -> dict[str, str]:
        await run_in_threadpool(check, req, game)
        if not re.fullmatch("[a-f0-9]{64}", request_id) or not re.fullmatch(
            r"[^/\\:\x00-\x1f]{1,180}\.(sav|srm|rtc|mcr|dsv)", name, re.I
        ):
            raise HTTPException(422, "Invalid save")
        raw = bytearray()
        async for part in req.stream():
            if len(raw) + len(part) > LIMIT:
                raise HTTPException(413, "Save exceeds 16 MiB")
            raw.extend(part)
        return await run_in_threadpool(store, req, game, request_id, name, bytes(raw))

    @private.get("/saves")
    def history() -> dict[str, Any]:
        with db.connect() as c:
            versions = [
                dict(row._mapping)
                for row in c.exec_driver_sql("""select d.person,s.id,s.game,s.name,s.sha,s.created,length(s.body) size,g.title,d.name device
    from saves s join games g on s.game=g.id join devices d on d.id=s.device order by s.rowid desc""")
            ]
            restores = [
                dict(row._mapping)
                for row in c.exec_driver_sql(
                    "select r.id,r.version,r.state,d.name device from restores r join devices d on d.id=r.device order by r.rowid desc"
                )
            ]
            return {"versions": versions, "restores": restores}

    @private.post("/saves/{version}/restore/{device}")
    def restore(version: str, device: str) -> dict[str, str]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            row = c.exec_driver_sql(
                "select game,person from saves join devices on saves.device=devices.id where saves.id=?",
                (version,),
            ).first()
            if (
                not row
                or not c.exec_driver_sql(
                    "select 1 from devices where id=? and state='approved'", (device,)
                ).first()
            ):
                raise HTTPException(404, "Unknown version or device")
            if (
                c.exec_driver_sql(
                    "select person from devices where id=?", (device,)
                ).scalar()
                != row.person
            ):
                raise HTTPException(
                    403, "Restore to a device assigned to the same player."
                )
            assigned(c, device, row.game)
            key = secrets.token_hex(16)
            c.exec_driver_sql(
                "insert into restores(id,device,version) values(?,?,?)",
                (key, device, version),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", ("restore requested " + key,)
            )
            return {"id": key}

    @api.get("/agent/restores")
    def pending(req: Request) -> list[dict[str, Any]]:
        with db.connect() as c:
            d = authorize(c, req)
            return [
                dict(row._mapping)
                for row in c.exec_driver_sql(
                    """select r.id,s.game,s.name,s.sha from restores r join saves s on s.id=r.version where r.device=? and (select person from devices where id=s.device) is (select person from devices where id=r.device) and r.state='queued' and exists(select 1 from desired where device=r.device and game=s.game) order by r.rowid limit 10""",
                    (d.id,),
                )
            ]

    @api.get("/agent/restores/{key}")
    def content(key: str, req: Request) -> Response:
        with db.connect() as c:
            device = authorize(c, req)
            row = c.exec_driver_sql(
                "select s.game,s.sha,s.body from saves s join restores r on r.version=s.id where r.id=? and (select person from devices where id=s.device) is (select person from devices where id=r.device) and r.state='queued' and r.device=?",
                (key, device.id),
            ).first()
            if not row:
                raise HTTPException(404, "Unknown restore")
            assigned(c, device.id, row.game)
            if hashlib.sha256(row.body).hexdigest() != row.sha:
                raise HTTPException(409, "Integrity check failed")
            return Response(row.body, media_type="application/octet-stream")

    @api.post("/agent/restores/{key}/ack")
    def acknowledge(key: str, req: Request) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            d = authorize(c, req)
            if not c.exec_driver_sql(
                """update restores set state='copied' where id=? and device=?
                and exists (
                    select 1 from saves s
                    join devices source on source.id=s.device
                    join devices target on target.id=restores.device
                    join desired g on g.device=target.id and g.game=s.game
                    where s.id=restores.version and source.person is target.person
                ) returning id""",
                (key, d.id),
            ).first():
                raise HTTPException(404, "Unknown restore")
            return {"ok": True}
