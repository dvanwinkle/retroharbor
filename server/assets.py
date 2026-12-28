"""Bounded optional local assets. No provider network requests."""

import errno
import hashlib
import json
import os
import re
import secrets
import struct
from pathlib import Path
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from .accounts import caller
from .devices import authorize, open_regular
from .pictures import picture

# Errors that concern one file. Others mean that the storage itself is failing.
# None is what open_regular raises for a link or anything else but a file.
FILE_ERRORS = {None, errno.EACCES, errno.EPERM, errno.ELOOP, errno.EISDIR}


class Unusable(ValueError):
    """A file the owner has to fix, by its path in the library."""

    def __init__(self, path: str, reason: str):
        super().__init__(reason)
        self.path = path
        self.reason = reason


class Metadata(BaseModel):
    rating: str = Field(default="", max_length=12)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4000)
    genre: str = Field(default="", max_length=80)
    players: int = Field(default=1, ge=1, le=128)
    year: int | None = Field(default=None, ge=1900, le=2200)
    developer: str = Field(default="", max_length=160)
    publisher: str = Field(default="", max_length=160)


def valid_png(body: bytes) -> bool:
    """A PNG header within the size and dimension limits for covers."""
    return (
        33 <= len(body) <= 2**21
        and body.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        and all(0 < x <= 2048 for x in struct.unpack(">II", body[16:24]))
    )


class Provider(Protocol):
    def load(self, path: Path) -> dict[str, bytes | Unusable]: ...


def read(root: Path, path: str, limit: int) -> bytes:
    with open_regular(root, path) as f:
        body = f.read(limit + 1)
    if not body or len(body) > limit:
        raise ValueError("asset size")
    return body


class Local:
    def __init__(self, root: Path):
        self.root = root

    def load(self, path: Path) -> dict[str, bytes | Unusable]:
        result: dict[str, bytes | Unusable] = {}
        for kind in ("json", "png"):
            filename = f"{path}.{kind}"
            try:
                body = read(self.root, filename, 65536 if kind == "json" else 2**21)
                if kind == "json":
                    body = Metadata.model_validate_json(body).model_dump_json().encode()
                else:
                    if not valid_png(body):
                        raise ValueError
                result[kind] = body
            except ValueError:
                result[kind] = Unusable(
                    filename,
                    "Check that it is valid JSON with a title and known fields, up to 64 KiB."
                    if kind == "json"
                    else "Check that it is a PNG up to 2 MiB and 2048 pixels a side.",
                )
            except OSError as exc:
                # A long game name can leave no room for the extra ending.
                if exc.errno in (errno.ENOENT, errno.ENAMETOOLONG):
                    continue
                if exc.errno not in FILE_ERRORS:
                    raise
                result[kind] = Unusable(
                    filename, "It can't be read. Check permissions."
                )
        return result


BIOS_SEGMENT = r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,99}"
BIOS_NAME = re.compile(rf"{BIOS_SEGMENT}(/{BIOS_SEGMENT}){{0,2}}")
BIOS_FILES = 2000


def firmware(root: Path) -> list[tuple[str, str, str, str]]:
    """BIOS files under .retroharbor/bios, laid out like a handheld's BIOS
    folder. Each device decides what it may install; an optional checksum
    list adds the owner's own check."""
    listing = ".retroharbor/checksums.json"
    try:
        spec = json.loads(read(root, listing, 65536))
    except FileNotFoundError:
        spec = {}
    except ValueError as exc:
        raise Unusable(listing, "Check that it is valid JSON up to 64 KiB.") from exc
    except OSError as exc:
        if exc.errno not in FILE_ERRORS:
            raise
        raise Unusable(listing, "It can't be read. Check permissions.") from exc
    if not isinstance(spec, dict) or not all(
        BIOS_NAME.fullmatch(name)
        and isinstance(sha, str)
        and re.fullmatch("[0-9a-f]{64}", sha)
        for name, sha in spec.items()
    ):
        raise Unusable(listing, "Check its firmware paths and SHA-256 values.")
    folder = root / ".retroharbor" / "bios"
    names = set(spec)
    for parent, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not (Path(parent) / d).is_symlink()]
        for file in files:
            name = (Path(parent) / file).relative_to(folder).as_posix()
            if BIOS_NAME.fullmatch(name):
                names.add(name)
        if len(names) > BIOS_FILES:
            raise Unusable(".retroharbor/bios", f"Keep it under {BIOS_FILES} files.")
    rows = []
    for name in sorted(names):
        try:
            sha = hashlib.sha256(
                read(root, ".retroharbor/bios/" + name, 32 << 20)
            ).hexdigest()
            if name not in spec:
                state = "available"
            else:
                state = "verified" if sha == spec[name] else "conflict"
        except FileNotFoundError:
            sha, state = spec[name], "missing"
        except ValueError, OSError:
            sha, state = spec.get(name, ""), "unreadable"
        rows.append(("", name, sha, state))
    return rows


def include(c: Connection, key: str, games: list[str]) -> None:
    """Offer a handheld its games' artwork and details, and all usable firmware
    once. It installs only the firmware that its own system lists."""
    if not games:
        return
    rows = [
        (r.kind, game, r.name, r.sha)
        for game in games
        for r in c.exec_driver_sql(
            "select kind,name,sha from media where game=?", (game,)
        )
    ]
    offered: dict[str, str] = {}
    for r in c.exec_driver_sql(
        "select name,sha from firmware where state in ('verified','available')"
    ):
        offered.setdefault(r.name, r.sha)
    # Agents refuse any asset without a valid game, so firmware names the first.
    rows += [("bios", games[0], name, sha) for name, sha in offered.items()]
    for row in rows:
        c.exec_driver_sql(
            "insert into extras values(?,?,?,?,?,?)", (key, secrets.token_hex(16), *row)
        )


def register(
    admin: APIRouter, members: APIRouter, api: APIRouter, db: Engine, root: Path
) -> None:
    @admin.get("/firmware")
    def list_firmware() -> list[dict[str, Any]]:
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select * from firmware order by platform,name"
                )
            ]

    @members.get("/covers/{game}")
    def cover(req: Request, game: str) -> Response:
        from .policy import blocked

        with db.connect() as c:
            if game in blocked(c, caller(req).person):
                raise HTTPException(404, "No artwork")
            body = c.exec_driver_sql(
                "select body from media where game=? and kind='png'", (game,)
            ).scalar()
            if not body:
                raise HTTPException(404, "No artwork")
            return picture(req, body, "image/png")

    @api.get("/agent/assets/{key}")
    def asset(req: Request, key: str) -> Response:
        with db.connect() as c:
            d = authorize(c, req)
            row = c.exec_driver_sql(
                "select * from extras where device=? and id=?", (d.id, key)
            ).first()
            if not row:
                raise HTTPException(404, "Not assigned")
            body: bytes | None
            if row.kind == "bios":
                try:
                    body = read(root, ".retroharbor/bios/" + row.name, 32 << 20)
                except (OSError, ValueError) as exc:
                    raise HTTPException(409, "Check firmware") from exc
            else:
                body = c.exec_driver_sql(
                    "select body from media where game=? and kind=?",
                    (row.game, row.kind),
                ).scalar()
            if body is None or hashlib.sha256(body).hexdigest() != row.sha:
                raise HTTPException(409, "Reassign collection")
            return Response(body, media_type="application/octet-stream")
