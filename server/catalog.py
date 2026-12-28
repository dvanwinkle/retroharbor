"""Read a consistent catalog page including unfiltered dashboard totals."""

import json
import re
import unicodedata
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from .accounts import caller
from .pictures import picture
from .policy import RATING, blocked
from .shelves import contents, visible


class Rename(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    source: str = Field(min_length=1, max_length=255)
    label: str = Field(min_length=1, max_length=80)


# Letters people type without their stroke or ligature. NFKD keeps these whole.
LETTERS = str.maketrans(
    {
        "æ": "ae",
        "œ": "oe",
        "ø": "o",
        "ł": "l",
        "đ": "d",
        "ð": "d",
        "þ": "th",
        "ħ": "h",
        "ı": "i",
    }
)


def fold(text: str) -> str:
    """Text without case and accents, so a search finds either spelling.

    web/ui.tsx has the same rules for lists filtered in the browser. Only Latin,
    Greek and Cyrillic use the marks removed here. Composing the rest again
    keeps が apart from か, and 각 from 가."""
    if text.isascii():
        return text.lower()
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))
    return unicodedata.normalize("NFC", text.casefold().translate(LETTERS))


# Its first argument is a JSON list of games to leave out.
VIEW = f"""WITH inventory AS (
 SELECT g.id,coalesce(json_extract(cast(m.body as text),'$.title'),g.title) title,
 json_extract(cast(m.body as text),'$.description') description,
 json_extract(cast(m.body as text),'$.genre') genre,
 json_extract(cast(m.body as text),'$.year') year,
 json_extract(cast(m.body as text),'$.developer') developer,
 json_extract(cast(m.body as text),'$.publisher') publisher,
 json_extract(cast(m.body as text),'$.players') players,
 {RATING} rating,
 exists(select 1 from media where game=g.id and kind='png') cover,coalesce(p.label,g.platform) platform,
 (SELECT count(*) FROM files WHERE game=g.id AND present=1) copies
 FROM games g left join media m on m.game=g.id and m.kind='json' LEFT JOIN platform_names p ON p.source=g.platform
 WHERE g.id NOT IN (select value from json_each(?))
) """

SCREENSHOTS = "(select json_group_array(image) from (select image from screenshots where game=inventory.id order by position)) screenshots"


def describe(row: Any, shelves: set[int]) -> dict[str, Any]:
    return dict(
        row._mapping,
        shelves=[s for s in json.loads(row.shelves) if s in shelves],
        screenshots=json.loads(row.screenshots),
    )


def scan_job(row: Any, admin: bool) -> dict[str, Any]:
    """Only the administrator sees file names, which can include games that a
    user's play rules hide."""
    skipped = {
        "total": 0,
        "files": [],
        "unsupported": {"total": 0, "extensions": []},
    } | json.loads(row.skipped or "{}")
    if not admin:
        skipped["files"] = []
        skipped["unsupported"]["extensions"] = []
    return dict(row._mapping, skipped=skipped)


def register(admin: APIRouter, router: APIRouter, db: Engine, public: str) -> None:
    def hidden(c: Connection, req: Request) -> str:
        return json.dumps(blocked(c, caller(req).person))

    @admin.post("/platforms")
    def rename(form: Rename) -> dict[str, str]:
        with db.begin() as c:
            if not c.exec_driver_sql(
                "select 1 from games where platform=?", (form.source,)
            ).first():
                raise HTTPException(404, "Scan this platform first.")
            c.exec_driver_sql(
                "insert or replace into platform_names values(?,?)",
                (form.source, form.label),
            )
            c.exec_driver_sql("insert into audit(event) values('platform mapped')")
        return {"label": form.label}

    @router.get("/games/{key}")
    def game(req: Request, key: str) -> dict[str, Any]:
        with db.connect() as c:
            shelves = {r.id for r in visible(c, caller(req))}
            row = c.exec_driver_sql(
                VIEW
                + "select *,(select json_group_array(collection) from members where game=inventory.id) shelves,"
                + SCREENSHOTS
                + " from inventory where id=?",
                (hidden(c, req), key),
            ).first()
        if not row:
            raise HTTPException(404, "Unknown game")
        return describe(row, shelves)

    @router.get("/games/{key}/screenshots/{image}")
    def screenshot(req: Request, key: str, image: str) -> Response:
        with db.connect() as c:
            if key in blocked(c, caller(req).person):
                raise HTTPException(404, "No such screenshot")
            body = c.exec_driver_sql(
                "select body from screenshots where game=? and image=?", (key, image)
            ).scalar()
        if not body:
            raise HTTPException(404, "No such screenshot")
        return picture(req, body, "image/jpeg")

    @router.get("/library")
    def library(
        req: Request,
        page: int | None = Query(None, ge=0, le=10000000),
        q: str = Query("", max_length=255),
        platform: str = "",
        shelf: int = 0,
        health: Literal["", "present", "missing", "copies"] = "",
        sort: Literal["title", "platform"] = "title",
    ) -> dict[str, Any]:
        with db.connect() as c:
            c.exec_driver_sql("begin")
            who = caller(req)
            hide = hidden(c, req)
            job = c.exec_driver_sql(
                "select * from jobs order by id desc limit 1"
            ).first()
            mappings: dict[str, str] = dict(
                c.exec_driver_sql(
                    "select distinct platform,coalesce(label,platform) from games left join platform_names on platform=source order by platform"
                ).all()
            )
            groups = [
                {"id": r.id, "name": r.name, "kind": r.kind, "games": []}
                for r in visible(c, who)
            ]
            lookup = {g["id"]: g["games"] for g in groups}
            if page is None:
                for row in c.exec_driver_sql(
                    "select * from members where game not in (select value from json_each(?))",
                    (hide,),
                ):
                    if row.collection in lookup:
                        lookup[row.collection].append(row.game)
            totals = c.exec_driver_sql(
                VIEW
                + "select count(*) total,count(*) filter(where copies=0) missing,count(*) filter(where copies>1) duplicates from inventory",
                (hide,),
            ).one()
            platforms: dict[str, int] = dict(
                c.exec_driver_sql(
                    VIEW
                    + "select platform,count(*) from inventory group by platform order by platform",
                    (hide,),
                ).all()
            )
            conditions = ["true"]
            args: list[Any] = [hide]
            if q:
                conditions.append("instr(fold(title),?)")
                args.append(fold(q))
            if platform:
                conditions.append("platform=?")
                args.append(platform)
            if shelf:
                if shelf not in lookup:
                    raise HTTPException(404, "Unknown collection")
                conditions.append("id in (select value from json_each(?))")
                args.append(json.dumps(contents(c, shelf)))
            if health:
                conditions.append(
                    {
                        "present": "copies>0",
                        "missing": "copies=0",
                        "copies": "copies>1",
                    }[health]
                )
            where = " from inventory where " + " and ".join(conditions)
            matched = c.exec_driver_sql(
                VIEW + "select count(*)" + where, tuple(args)
            ).scalar_one()
            order = "platform collate nocase," if sort == "platform" else ""
            sql = (
                VIEW
                + "select *,(select json_group_array(collection) from members where game=inventory.id) shelves,"
                + SCREENSHOTS
                + ""
                + where
                + " order by "
                + order
                + "title collate nocase,id"
            )
            if page is not None:
                sql += " limit 40 offset ?"
                args.append(page * 40)
            games = [
                describe(r, set(lookup)) for r in c.exec_driver_sql(sql, tuple(args))
            ]
            return dict(
                totals._mapping,
                games=games,
                matched=matched,
                mappings=mappings,
                platforms=platforms,
                collections=groups,
                job=scan_job(job, who.admin) if job else None,
                endpoint=public,
                firmware=[
                    dict(r._mapping)
                    for r in c.exec_driver_sql(
                        "select platform,name,state from firmware order by platform,name"
                    )
                ],
            )
