"""Bounded optional local assets. No provider network requests."""

import hashlib
import json
import re
import secrets
import struct
from pathlib import Path
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from .devices import authorize, open_regular
from .discs import InvalidDisc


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


class Provider(Protocol):
    def load(self, path: Path) -> dict[str, bytes]: ...


def read(root: Path, path: str, limit: int) -> bytes:
    with open_regular(root, path) as f:
        body = f.read(limit + 1)
    if not body or len(body) > limit:
        raise ValueError("asset size")
    return body


class Local:
    def __init__(self, root: Path):
        self.root = root

    def load(self, path: Path) -> dict[str, bytes]:
        result = {}
        for kind in ("json", "png"):
            filename = f"{path}.{kind}"
            try:
                body = read(self.root, filename, 65536 if kind == "json" else 2**21)
                if kind == "json":
                    body = Metadata.model_validate_json(body).model_dump_json().encode()
                else:
                    if (
                        len(body) < 33
                        or not body.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                        or not all(
                            0 < x <= 2048 for x in struct.unpack(">II", body[16:24])
                        )
                    ):
                        raise ValueError
                result[kind] = body
            except FileNotFoundError:
                continue
            except (ValueError, OSError) as exc:
                raise InvalidDisc(
                    f"{filename}: check size, permissions and {kind} format."
                ) from exc
        return result


def firmware(root: Path) -> list[tuple[str, str, str, str]]:
    try:
        spec = json.loads(read(root, ".retroharbor/checksums.json", 65536))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise InvalidDisc("Check .retroharbor/checksums.json") from exc
    rows = []
    if not isinstance(spec, dict):
        raise InvalidDisc("Expected a firmware checksum mapping.")
    for name, sha in spec.items():
        if (
            not re.fullmatch(
                r"[A-Za-z0-9_-]{1,40}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}\.(bin|rom|bios)",
                name,
            )
            or not isinstance(sha, str)
            or not re.fullmatch("[0-9a-f]{64}", sha)
        ):
            raise InvalidDisc(
                "Check firmware paths and SHA-256 values in .retroharbor/checksums.json"
            )
        try:
            body = read(root, ".retroharbor/bios/" + name, 32 << 20)
            state = (
                "verified" if hashlib.sha256(body).hexdigest() == sha else "conflict"
            )
        except FileNotFoundError:
            state = "missing"
        except ValueError, OSError:
            state = "unreadable"
        platform, base = name.split("/")
        rows.append((platform, base, sha, state))
    return rows


def include(c: Connection, key: str, game: str, system: str) -> None:
    for row in c.exec_driver_sql(
        "select kind,name,sha from media where game=?", (game,)
    ):
        c.exec_driver_sql(
            "insert into extras values(?,?,?,?,?,?)",
            (key, secrets.token_hex(16), row.kind, game, row.name, row.sha),
        )
    for row in c.exec_driver_sql(
        "select name,sha from firmware where platform=? and state='verified'", (system,)
    ):
        name = system + "/" + row.name
        if not c.exec_driver_sql(
            "select 1 from extras where device=? and kind='bios' and name=?",
            (key, name),
        ).first():
            c.exec_driver_sql(
                "insert into extras values(?,?,?,?,?,?)",
                (key, secrets.token_hex(16), "bios", game, name, row.sha),
            )


def register(admin: APIRouter, api: APIRouter, db: Engine, root: Path) -> None:
    @admin.get("/firmware")
    def list_firmware() -> list[dict[str, Any]]:
        with db.connect() as c:
            return [
                dict(r._mapping)
                for r in c.exec_driver_sql(
                    "select * from firmware order by platform,name"
                )
            ]

    @admin.get("/covers/{game}")
    def cover(game: str) -> Response:
        with db.connect() as c:
            body = c.exec_driver_sql(
                "select body from media where game=? and kind='png'", (game,)
            ).scalar()
            if not body:
                raise HTTPException(404, "No artwork")
            return Response(body, media_type="image/png")

    @api.get("/agent/assets/{key}")
    def asset(req: Request, key: str) -> Response:
        with db.connect() as c:
            d = authorize(c, req)
            row = c.exec_driver_sql(
                "select * from extras where device=? and id=?", (d.id, key)
            ).first()
            if not row:
                raise HTTPException(404, "Not assigned")
            if row.kind == "bios":
                try:
                    body = read(root, ".retroharbor/bios/" + row.name, 32 << 20)
                except (OSError, ValueError) as exc:
                    raise HTTPException(409, "Check firmware") from exc
            else:
                body = c.exec_driver_sql(
                    "select body from media where game=? and kind=?",
                    (row.game, row.kind),
                ).scalar_one()
            if hashlib.sha256(body).hexdigest() != row.sha:
                raise HTTPException(409, "Reassign collection")
            return Response(body, media_type="application/octet-stream")
