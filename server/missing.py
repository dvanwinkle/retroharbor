"""Remove library entries whose files are gone. It never touches a file."""

import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine

from . import devices

SAVES = "It has save backups."
STUCK = "A handheld’s collection has other missing games. Take the missing games out of it first."
DIRECT = "A handheld still has it. Send that handheld a collection first."
BACK = "Its file is back. Rescan the library."


class Removal(BaseModel):
    games: list[str] | None = Field(default=None, max_length=5000)  # None means all
    count: int = Field(gt=0)  # how many the owner was shown and confirmed


def exists(path: Path) -> bool:
    """Only a definite answer counts as gone, not a storage error."""
    try:
        os.lstat(path)
    except FileNotFoundError, NotADirectoryError:
        return False
    except OSError:
        raise HTTPException(
            409, "The library can’t be read. Check its storage."
        ) from None
    return True


def drop(c: Connection, games: list[str]) -> None:
    for game in games:
        # Players keep the title, as one waiting for a file.
        c.exec_driver_sql(
            "insert or ignore into fulfillment(offer) select o.id from offers o where o.game=? and exists(select 1 from requests where offer=o.id and status='approved')",
            (game,),
        )
        c.exec_driver_sql("update offers set game=null where game=?", (game,))
        c.exec_driver_sql("update wants set sent=null where sent=?", (game,))
        for table in (
            "members",
            "media",
            "screenshots",
            "igdb",
            "desired",
            "extras",
            "files",
        ):
            c.exec_driver_sql(f"delete from {table} where game=?", (game,))
        c.exec_driver_sql("delete from games where id=?", (game,))


def remove(c: Connection, games: list[str], kept: dict[str, str]) -> list[str]:
    """Remove what handhelds can accept. A collection that one cannot sync
    without its missing games keeps them, and nothing else is held up."""
    while games:
        chosen = json.dumps(games)
        shelves = {
            shelf: set(
                c.exec_driver_sql(
                    "select game from members where collection=? and game in (select value from json_each(?))",
                    (shelf, chosen),
                ).scalars()
            )
            for shelf in c.exec_driver_sql(
                "select distinct collection from members where game in (select value from json_each(?))",
                (chosen,),
            )
            .scalars()
            .all()
        }
        c.exec_driver_sql("savepoint removal")
        drop(c, games)
        for shelf, members in shelves.items():
            try:
                devices.resync(c, shelf)
            except HTTPException as exc:
                c.exec_driver_sql("rollback to removal")
                reason = STUCK if "is missing" in exc.detail else str(exc.detail)
                kept.update(dict.fromkeys(members, reason))
                games = [g for g in games if g not in members]
                break
        else:
            c.exec_driver_sql("release removal")
            return games
        c.exec_driver_sql("release removal")
    return []


def register(admin: APIRouter, db: Engine, root: Path) -> None:
    @admin.post("/games/remove-missing")
    def remove_missing(form: Removal) -> dict[str, Any]:
        with db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if c.exec_driver_sql(
                "select 1 from jobs where state in ('queued','running')"
            ).first():
                raise HTTPException(409, "Wait for the scan to finish.")
            titles: dict[str, str] = dict(
                c.exec_driver_sql(
                    "select id,coalesce((select json_extract(cast(body as text),'$.title') from media where game=g.id and kind='json'),title) from games g where not exists(select 1 from files where game=g.id and present=1)"
                ).all()
            )
            if form.games is not None:
                titles = {k: v for k, v in titles.items() if k in form.games}
            if len(titles) != form.count:
                raise HTTPException(
                    409, "The missing games changed. Reload and check them again."
                )
            # An unplugged or empty mount must not look like deleted games.
            if not any(
                exists(root / path)
                for path in c.exec_driver_sql(
                    "select path from files where present=1"
                ).scalars()
            ):
                raise HTTPException(409, "The library looks empty. Check its storage.")
            saved = set(c.exec_driver_sql("select game from saves").scalars())
            kept = {k: SAVES for k in titles if k in saved}
            # Assigned before collections were tracked, so nothing resyncs it.
            for game in c.exec_driver_sql(
                "select game from desired join devices d on d.id=device where d.state='approved' and d.collection is null"
            ).scalars():
                if game in titles:
                    kept[game] = DIRECT
            for row in c.exec_driver_sql(
                "select game,path from files where present=0 and game is not null"
            ).all():
                if row.game in titles and exists(root / row.path):
                    kept[row.game] = BACK
            removed = remove(c, [k for k in titles if k not in kept], kept)
            for key in removed:
                c.exec_driver_sql(
                    "insert into audit(event) values(?)",
                    (f"missing game {key} removed",),
                )
        return {
            "removed": len(removed),
            "kept": [{"title": titles[k], "reason": r} for k, r in kept.items()],
        }
