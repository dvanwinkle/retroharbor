"""Separate browser administration and outbound device capabilities."""

import hashlib
import os
import re
import secrets
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from .accounts import caller
from .device_listener import DEVICE_SCOPE
from .signatures import VERIFIED


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Enrollment(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60)
    code: str = Field(min_length=10, max_length=32)
    key: str = Field(pattern="^[0-9a-f]{64}$")


class Heartbeat(BaseModel):
    version: str = Field(min_length=1, max_length=40)
    free: int = Field(ge=0, lt=2**63)
    # Older agents send none of these.
    total: int | None = Field(default=None, ge=0, lt=2**63)
    removed: int | None = Field(default=None, ge=0, lt=2**63)
    cleaned: int = Field(default=0, ge=0, lt=2**63)
    cleanup_error: str = Field(default="", max_length=200)


class Cleanup(BaseModel):
    removed: int = Field(ge=1, lt=2**63)


class Rotate(BaseModel):
    """A signing device sends a new public key; a legacy device a new token."""

    key: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    token: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


# Why a handheld left a game alone, by the code its agent reports.
SKIPS = {
    "folder": "The handheld has no folder for this system.",
    "space": "Not enough room on the card.",
    "changed": "Its files were changed on the handheld, so they were left alone.",
    "deleted": "It was deleted on the handheld. To install it again, remove it here, let the handheld sync, then add it back.",
    "occupied": "Something else is in its place on the handheld and was left alone.",
}


class Skip(BaseModel):
    game: str = Field(pattern="^[a-f0-9]{64}$")
    # Newer agents may have reasons this server does not know.
    reason: str = Field(pattern="^[a-z]{1,20}$")


class Report(BaseModel):
    revision: int = Field(gt=0, lt=2**63)
    status: Literal["downloading", "deferred", "applied", "failed"]
    detail: str = Field(default="", max_length=1000)
    skipped: list[Skip] = Field(default_factory=list, max_length=5000)


class Assignment(BaseModel):
    collection: int | None = Field(gt=0, lt=2**63)


class Owner(BaseModel):
    person: int | None = Field(gt=0, lt=2**63)


def authorize(c: Connection, req: Request, pending: bool = False) -> Any:
    verified = req.scope.get(VERIFIED)
    value = req.headers.get("authorization", "")
    if verified:
        device = c.exec_driver_sql(
            "select * from devices where id=?", (verified,)
        ).first()
    elif re.fullmatch(r"Bearer [0-9a-f]{64}", value):
        # Devices paired before signed requests keep their token until re-paired.
        device = c.exec_driver_sql(
            "select * from devices where token=? and key is null",
            (digest(value[7:]),),
        ).first()
    else:
        raise HTTPException(401, "Device credentials required")
    if not device or device.state == "revoked":
        raise HTTPException(401, "Device unavailable")
    if not pending and device.state != "approved":
        raise HTTPException(403, "Awaiting approval")
    return device


def open_regular(root: Path, path: str) -> BinaryIO:
    parts = path.split("/")
    if any(p in ("", ".", "..") or chr(92) in p for p in parts):
        raise OSError
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            sub = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = sub
        stream = os.fdopen(
            os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd),
            "rb",
        )
    finally:
        os.close(fd)
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise OSError
    return stream


def chunks(stream: BinaryIO, count: int) -> Iterator[bytes]:
    with stream:
        while count:
            block = stream.read(min(262144, count))
            if not block:
                raise OSError("Library file changed")
            yield block
            count -= len(block)


def download(req: Request, root: Path, row: Any, path: str) -> Response:
    size = row.size
    start, end = 0, size - 1
    headers = {"Accept-Ranges": "bytes", "ETag": '"' + row.sha + '"'}
    partial = req.headers.get("range")
    if partial:
        match = re.fullmatch(r"bytes=([0-9]{1,19})-([0-9]{0,19})", partial)
        if match:
            start = int(match[1])
            end = min(end, int(match[2] or end))
        if not match or start > end:
            raise HTTPException(
                416, "Invalid range", headers={"Content-Range": f"bytes */{size}"}
            )
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    try:
        f = open_regular(root, path)
        if os.fstat(f.fileno()).st_size != size:
            f.close()
            raise OSError
        f.seek(start)
    except OSError as exc:
        raise HTTPException(409, "Rescan and reassign this collection.") from exc
    headers["Content-Length"] = str(end - start + 1)
    return StreamingResponse(
        chunks(f, end - start + 1),
        status_code=206 if partial else 200,
        headers=headers,
        media_type="application/octet-stream",
    )


def resync(c: Connection, collection: int) -> None:
    """Sync every handheld that gets games from a changed collection. Adding a
    game to a child's handheld can approve it, which counts on their others too."""
    from .shelves import users

    person = c.exec_driver_sql(
        "select d.person from collections s join devices d on d.id=s.device where s.id=?",
        (collection,),
    ).scalar()
    if person is not None:
        resync_person(c, person)
        return
    for device in users(c, collection):
        sync(c, device.id)


def resync_person(c: Connection, person: int) -> None:
    """Sync a user's handhelds after their rules or approvals change."""
    for device in c.exec_driver_sql(
        "select id from devices where person=? and state='approved'", (person,)
    ).all():
        sync(c, device.id)


def resync_all(c: Connection) -> None:
    """Sync every handheld that a change to a game's details or rating affects."""
    for device in c.exec_driver_sql(
        "select id from devices where state='approved'"
    ).all():
        sync(c, device.id)


def refresh(db: Engine) -> None:
    """Sync handhelds whose games, details or firmware changed on the server,
    for example after a scan. The rest are left alone."""
    with db.connect() as c:
        keys = list(
            c.exec_driver_sql("select id from devices where state='approved'").scalars()
        )
    for key in keys:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if c.exec_driver_sql(
                "select 1 from devices where id=? and state='approved'", (key,)
            ).first():
                sync(c, key)


def skipped(c: Connection, device: Any, games: list[str]) -> dict[str, str]:
    """Games that cannot be sent, and why. One never holds up the rest."""
    from .family import approved
    from .policy import blocked

    reasons = {}
    if device.person is not None:
        role = c.exec_driver_sql(
            "select role from people where id=?", (device.person,)
        ).scalar()
        if role == "child":
            allowed = approved(c, device.person)
            reasons = {g: "approval" for g in games if g not in allowed}
        reasons |= dict.fromkeys(blocked(c, device.person), "blocked")
    present = set(
        c.exec_driver_sql(
            "select distinct game from files where present=1 and game is not null"
        ).scalars()
    )
    for game in games:
        if game not in present:
            reasons.setdefault(game, "missing")
    return {g: r for g, r in reasons.items() if g in games}


def states(c: Connection, key: str) -> dict[str, dict[str, str]]:
    """What became of each game in a handheld's collection. One the handheld
    skipped keeps its reason until the next finished sync."""
    from .shelves import contents

    device = c.exec_driver_sql("select * from devices where id=?", (key,)).one()
    games = contents(c, device.collection)
    reasons = skipped(c, device, games)
    sent: dict[str, int] = dict(
        c.exec_driver_sql(
            "select game,min(held) from desired where device=? group by game", (key,)
        ).all()
    )
    left: dict[str, str] = dict(
        c.exec_driver_sql("select game,reason from skips where device=?", (key,)).all()
    )

    def state(game: str) -> dict[str, str]:
        if game not in sent:
            return {"state": reasons.get(game, "waiting")}
        if game in left:
            why = SKIPS.get(left[game], "The handheld could not install it.")
            return {"state": "skipped", "reason": why}
        return {"state": "installed" if sent[game] else "queued"}

    return {g: state(g) for g in games}


def snapshot(c: Connection, key: str) -> set[tuple[Any, ...]]:
    """What a handheld is asked to hold, without the IDs new on every sync."""
    return {
        tuple(r)
        for r in c.exec_driver_sql(
            "select 'file',game,path,sha from desired where device=:id union all "
            "select kind,case kind when 'bios' then '' else game end,name,sha from extras where device=:id",
            {"id": key},
        )
    }


def sync(c: Connection, key: str, force: bool = False) -> int:
    """Replace a device's desired files with its collection's and queue a sync,
    unless nothing changed. Returns the revision it should reach."""
    from .assets import include
    from .shelves import contents

    device = c.exec_driver_sql(
        "select * from devices where id=? and state='approved'", (key,)
    ).first()
    if device is None:
        raise HTTPException(409, "Approve this device first")
    games = contents(c, device.collection)
    reasons = skipped(c, device, games)
    before = snapshot(c, key)
    # An installed game stays while its file is missing, for example when the
    # storage is offline. Removing it from the library removes it here too.
    old = [
        tuple(r)
        for r in c.exec_driver_sql(
            "select path,sha,size,game,held from desired where device=? order by path",
            (key,),
        )
    ]
    held = {r[:4] for r in old if r[4]}
    known: dict[str, list[tuple[Any, ...]]] = {}
    for r in c.exec_driver_sql(
        "select path,sha,size,game from sent where device=? order by path", (key,)
    ):
        known.setdefault(r.game, []).append(tuple(r))
    kept = sorted(r for r in held if reasons.get(r[3]) == "missing")
    c.exec_driver_sql("savepoint syncing")
    c.exec_driver_sql("delete from desired where device=?", (key,))
    c.exec_driver_sql("delete from extras where device=?", (key,))
    rows = list(kept)
    for game in sorted(games):
        if game in reasons:
            continue
        now = [
            tuple(r)
            for r in c.exec_driver_sql(
                """with recursive parts(path) as (
       select min(path) from files where game=? and present=1
       union select components.path from components join parts on components.root=parts.path
     ) select path,sha,size,? from files join parts using(path) where present=1""",
                (game, game),
            )
        ]
        # A handheld refuses a known game under a new name, so a file renamed
        # in the library keeps the name it was sent with, even if the game left
        # the collection and came back before the handheld synced.
        before_rename = known.get(game, [])
        same = sorted(r[1] for r in now) == sorted(r[1] for r in before_rename)
        rows += before_rename if same else now
    include(c, key, sorted({r[3] for r in rows}))
    for row in rows:
        c.exec_driver_sql(
            "insert into desired(device,id,path,sha,size,game,held) values(?,?,?,?,?,?,?)",
            (key, secrets.token_hex(16), *row, row in held),
        )
    c.exec_driver_sql(
        "delete from sent where device=:id and game in (select game from desired where device=:id)",
        {"id": key},
    )
    c.exec_driver_sql(
        "insert into sent select device,path,sha,size,game from desired where device=?",
        (key,),
    )
    if not force and snapshot(c, key) == before:
        c.exec_driver_sql("rollback to syncing")
        c.exec_driver_sql("release syncing")
        return int(device.revision)
    c.exec_driver_sql("release syncing")
    rev = c.exec_driver_sql(
        "update devices set revision=revision+1,report='queued',report_detail='' where id=? returning revision",
        (key,),
    ).scalar_one()
    c.exec_driver_sql(
        "insert into audit(event) values(?)", (f"assigned {key} revision {rev}",)
    )
    return int(rev)


def register(
    admin: APIRouter,
    members: APIRouter,
    api: APIRouter,
    db: Engine,
    root: Path,
    public: str,
    lan: bool = False,
) -> None:
    from . import policy
    from .shelves import create_for, find, follow, release

    @members.get("/devices")
    def devices(req: Request) -> list[dict[str, Any]]:
        """Every handheld for the administrator, and a user's own for them."""
        who = caller(req)
        with db.connect() as c:
            return [
                dict(row._mapping)
                for row in c.exec_driver_sql(
                    "select id,person,name,state,collection,seen,version,free,total,removed,cleanup>cleaned freeing,cleanup_error,revision,applied,report,report_detail,coalesce(seen>unixepoch()-90,0) online,"
                    "(select count(*) from skips s where s.device=devices.id and s.game in (select game from desired where device=devices.id)) skipped,"
                    "(select count(*) from skips s where s.device=devices.id and s.game not in (select game from desired where device=devices.id)) kept from devices where :admin or (person=:person and state='approved') order by name",
                    {"admin": who.admin, "person": who.person},
                )
            ]

    def own(c: Connection, req: Request, key: str) -> Any:
        who = caller(req)
        device = c.exec_driver_sql("select * from devices where id=?", (key,)).first()
        if not device or not (who.admin or device.person == who.person):
            raise HTTPException(404, "Unknown device")
        if device.state != "approved":
            raise HTTPException(409, "Approve this device first")
        return device

    @admin.post("/pairing")
    def pair() -> dict[str, str]:
        if not public and not lan:
            raise HTTPException(
                409, "Configure HTTPS or the device port before pairing."
            )
        code = secrets.token_hex(6)
        with db.begin() as c:
            c.exec_driver_sql("delete from pairing")
            c.exec_driver_sql(
                "insert into pairing values(?,unixepoch()+300)", (digest(code),)
            )
            c.exec_driver_sql("insert into audit(event) values('pairing issued')")
        return {"code": code}

    @api.post("/agent/enroll")
    def enroll(req: Request, form: Enrollment) -> dict[str, str]:
        if not public and not req.scope.get(DEVICE_SCOPE):
            raise HTTPException(403, "HTTPS required")
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            existing = c.exec_driver_sql(
                "select id,state from devices where key=?", (form.key,)
            ).first()
            if existing:
                # A lost response is retried with the same key and spent code.
                if existing.state != "pending":
                    raise HTTPException(409, "Generate a new device key")
                return {"id": existing.id}
            if (
                c.exec_driver_sql(
                    "select count(*) from audit where event='invalid pairing' and at>unixepoch()-60"
                ).scalar_one()
                >= 10
            ):
                raise HTTPException(429, "Retry later")
            if not c.exec_driver_sql(
                "delete from pairing where code=? and expires>unixepoch() returning code",
                (digest(form.code),),
            ).first():
                c.exec_driver_sql("insert into audit(event) values('invalid pairing')")
                c.commit()
                raise HTTPException(403, "Invalid or expired pairing code")
            key = secrets.token_hex(16)
            c.exec_driver_sql(
                "insert into devices(id,name,key,state) values(?,?,?,'pending')",
                (key, form.name, form.key),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", ("enrolled " + key,)
            )
            return {"id": key}

    @admin.post("/devices/{key}/access/{action}")
    def access(key: str, action: Literal["approve", "revoke"]) -> dict[str, str]:
        state = "approved" if action == "approve" else "revoked"
        with db.begin() as c:
            if not c.exec_driver_sql(
                "update devices set state=? where id=? and (state='pending' or ?='revoked') returning id",
                (state, key, state),
            ).first():
                raise HTTPException(409, "Invalid device transition")
            if state == "approved":
                create_for(c, key)
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (state + " " + key,)
            )
        return {"state": state}

    @api.post("/agent/heartbeat")
    def heartbeat(req: Request, form: Heartbeat) -> dict[str, Any]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            d = authorize(c, req, True)
            c.exec_driver_sql(
                "update devices set seen=unixepoch(),version=?,free=?,total=?,removed=? where id=?",
                (form.version, form.free, form.total, form.removed, d.id),
            )
            finished = form.cleaned == d.cleanup and d.cleanup > d.cleaned
            if finished:
                c.exec_driver_sql(
                    "update devices set cleaned=?,cleanup_error=? where id=?",
                    (form.cleaned, form.cleanup_error, d.id),
                )
            return {
                "id": d.id,
                "state": d.state,
                "revision": d.revision,
                "applied": d.applied,
                "cleanup": 0 if finished or d.cleanup <= d.cleaned else d.cleanup,
            }

    @api.post("/agent/rotate")
    def rotate(req: Request, form: Rotate) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            d = authorize(c, req)
            if d.key and form.key and not form.token:
                if c.exec_driver_sql(
                    "select 1 from devices where key=?", (form.key,)
                ).first():
                    raise HTTPException(409, "Generate a new device key")
                c.exec_driver_sql(
                    "update devices set key=? where id=?", (form.key, d.id)
                )
            elif not d.key and form.token and not form.key:
                c.exec_driver_sql(
                    "update devices set token=? where id=?",
                    (digest(form.token), d.id),
                )
            else:
                raise HTTPException(422, "Rotate with the device's credential type")
            c.exec_driver_sql(
                "insert into audit(event) values(?)", ("rotated " + d.id,)
            )
        return {"rotated": True}

    @members.post("/devices/{key}/assign")
    def assign(req: Request, key: str, form: Assignment) -> dict[str, int]:
        """Follow just this collection, or none. Games added to the handheld
        one by one stay."""
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            device = own(c, req, key)
            c.exec_driver_sql(
                "delete from follows where collection=?", (device.collection,)
            )
            if form.collection:
                row = find(c, caller(req), device.collection)
                follow(c, row, form.collection)
            return {"revision": sync(c, key, force=True)}

    @members.post("/devices/{key}/sync")
    def sync_now(req: Request, key: str) -> dict[str, int]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            own(c, req, key)
            return {"revision": sync(c, key, force=True)}

    @members.post("/devices/{key}/free")
    def free(req: Request, key: str, form: Cleanup) -> dict[str, bool]:
        """Ask a handheld to delete the games it removed. It names the size the
        owner was shown, and is refused if the handheld has reported another."""
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            device = own(c, req, key)
            if device.cleanup > device.cleaned:
                return {"ok": True}
            if form.removed != device.removed:
                raise HTTPException(
                    409, "The space used by removed games changed. Check it again."
                )
            c.exec_driver_sql(
                "update devices set cleanup=cleanup+1,cleanup_error='' where id=?",
                (key,),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)", (f"space freed on {key}",)
            )
        return {"ok": True}

    @admin.post("/devices/{key}/owner")
    def owner(key: str, form: Owner) -> dict[str, bool]:
        """Give a handheld to a user, or take it back with null."""
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if (
                form.person is not None
                and not c.exec_driver_sql(
                    "select 1 from people where id=? and active=1", (form.person,)
                ).first()
            ):
                raise HTTPException(404, "Unknown user")
            if not c.exec_driver_sql(
                "update devices set person=?,policy_received=0 where id=? and state='approved' returning id",
                (form.person, key),
            ).first():
                raise HTTPException(409, "Approve this device first")
            release(c, key)
            policy.renew(c, form.person)
            sync(c, key)
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"device {key} given to {form.person or 'administrator'}",),
            )
        return {"ok": True}

    @api.get("/agent/manifest")
    def manifest(req: Request) -> Response:
        from fastapi.responses import JSONResponse

        with db.connect() as c:
            c.exec_driver_sql("begin")
            d = authorize(c, req)
            tag = f'"{d.id}-{d.revision}"'
            if req.headers.get("if-none-match") == tag:
                return Response(status_code=304, headers={"ETag": tag})
            files = [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select id,path,sha,size,game from desired where device=? order by path",
                    (d.id,),
                )
            ]
            return JSONResponse(
                {
                    "revision": d.revision,
                    # Reports may name skipped games instead of failing.
                    "skips": True,
                    "files": files,
                    "assets": [
                        dict(r._mapping)
                        for r in c.exec_driver_sql(
                            "select id,kind,game,name,sha from extras where device=?",
                            (d.id,),
                        )
                    ],
                },
                headers={"ETag": tag},
            )

    @api.get("/agent/files/{file}")
    def transfer(req: Request, file: str) -> Response:
        with db.connect() as c:
            d = authorize(c, req)
            row = c.exec_driver_sql(
                "select * from desired where device=? and id=?", (d.id, file)
            ).first()
            if not row:
                raise HTTPException(404, "Not assigned")
            from .policy import permits

            if d.person and not permits(c, d.person, row.game):
                raise HTTPException(403, "Blocked by policy")
            # The library's file may have been renamed or moved since.
            path = c.exec_driver_sql(
                "select path from files where sha=? and size=? and present=1 order by path!=?,path limit 1",
                (row.sha, row.size, row.path),
            ).scalar()
            return download(req, root, row, path or row.path)

    @api.post("/agent/report")
    def report(req: Request, form: Report) -> dict[str, bool]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            d = authorize(c, req)
            if form.revision != d.revision:
                raise HTTPException(409, "Refresh manifest")
            if d.applied != d.revision:
                # Shown to the owner as plain text: one short printable line.
                detail = "".join(ch for ch in form.detail if ch.isprintable())
                c.exec_driver_sql(
                    "update devices set report=?,report_detail=?,applied=case when ?='applied' then revision else applied end where id=?",
                    (
                        form.status,
                        detail[:240] if form.status == "failed" else "",
                        form.status,
                        d.id,
                    ),
                )
                if form.status == "applied":
                    c.exec_driver_sql("delete from skips where device=?", (d.id,))
                    for skip in form.skipped:
                        # Only games this handheld was sent.
                        c.exec_driver_sql(
                            "insert or replace into skips select device,game,? from sent where device=? and game=? limit 1",
                            (skip.reason, d.id, skip.game),
                        )
                    # A skipped game keeps what was known about it, and its
                    # names if it could not be removed.
                    c.exec_driver_sql(
                        "update desired set held=1 where device=:id and game not in (select game from skips where device=:id)",
                        {"id": d.id},
                    )
                    c.exec_driver_sql(
                        "delete from sent where device=:id and game not in (select game from desired where device=:id union select game from skips where device=:id)",
                        {"id": d.id},
                    )
            return {"ok": True}
