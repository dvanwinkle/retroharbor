"""Browse and search IGDB for games on the library's systems. It lists games
and marks the ones already in the library; it never offers game files."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from . import igdb, shelves, wants
from .accounts import adult
from .covers import Covers
from .inbox import Inbox, folders
from .pictures import picture

PAGE = 40
ROOM = 8  # requests that may wait for IGDB, out of the 40 the server can run
FIELDS = (
    "fields name,summary,first_release_date,genres.name,cover.image_id,platforms,"
    "involved_companies.developer,involved_companies.company.name; "
)
# Sorting by a value leaves out games that lack it.
SORTS = {
    "name": ("", "sort name asc; "),
    "popular": (" & total_rating_count > 0", "sort total_rating_count desc; "),
    "newest": (" & first_release_date != null", "sort first_release_date desc; "),
}
# The last year each system still got commercial releases, by IGDB platform
# slug. Unclear ends are rounded late, so real releases are not hidden. Systems
# that also sold downloads, home computers and arcades are left out on purpose:
# a year says little about how their games were published.
LAST_YEAR = {
    "3do": 1996,
    "atari2600": 1992,
    "atari5200": 1986,
    "atari7800": 1992,
    "colecovision": 1986,
    "dc": 2007,
    "famicom": 1995,
    "fds": 1992,
    "gamegear": 2001,
    "gb": 2003,
    "gba": 2008,
    "gbc": 2003,
    "genesis-slash-megadrive": 2002,
    "intellivision": 1990,
    "jaguar": 1998,
    "lynx": 1998,
    "n64": 2002,
    "nds": 2014,
    "neo-geo-cd": 2000,
    "neo-geo-pocket": 2001,
    "neo-geo-pocket-color": 2001,
    "neogeoaes": 2004,
    "neogeomvs": 2004,
    "nes": 1995,
    "ngc": 2007,
    "pc-fx": 1998,
    "pokemon-mini": 2002,
    "ps": 2005,
    "ps2": 2013,
    "saturn": 2000,
    "sega-cd": 1996,
    "sega32": 1996,
    "sfam": 2000,
    "sg1000": 1987,
    "sms": 1998,
    "snes": 2000,
    "supergrafx": 1991,
    "turbografx-16-slash-pc-engine-cd": 1999,
    "turbografx16--1": 1999,
    "vectrex": 1984,
    "virtualboy": 1996,
    "wonderswan": 2004,
    "wonderswan-color": 2004,
    "xbox": 2008,
}


class Finder:
    def __init__(self, db: Engine, root: Path) -> None:
        self.db, self.root = db, root
        self.lock = Lock()  # one browse request at a time
        self.room = BoundedSemaphore(ROOM)
        self.client: igdb.Client | None = None
        self.seen: tuple[str, ...] = ()
        self.systems: dict[str, tuple[int, str]] = {}

    @contextmanager
    def turn(self) -> Iterator[None]:
        """Wait for the lock. Each request that waits holds a worker thread, so
        only a few may, or a slow IGDB would hold up the whole server."""
        if not self.room.acquire(blocking=False):
            raise HTTPException(
                503, "IGDB is slow to answer. Try again later.", {"Retry-After": "10"}
            )
        try:
            with self.lock:
                yield
        finally:
            self.room.release()

    def query(self, endpoint: str, body: str) -> list[dict[str, Any]]:
        """Call within a turn."""
        with self.db.connect() as c:
            found = igdb.credentials(c)
        if not found:
            raise HTTPException(409, "Add IGDB credentials in Settings first.")
        if not self.client or (self.client.client_id, self.client.secret) != found:
            self.client = igdb.Client(*found)
        try:
            return self.client.query(endpoint, body)
        except igdb.Failed as exc:
            raise HTTPException(502, str(exc)) from None

    def platforms(self) -> dict[str, tuple[int, str]]:
        """Library folders IGDB knows, with its platform ID and name."""
        names = tuple(folders(self.root))
        with self.turn():
            if not names:
                return {}
            if names != self.seen:
                slugs = {n: igdb.SLUGS.get(n, n) for n in names}
                wanted = ",".join(igdb.quoted(s) for s in sorted(set(slugs.values())))
                rows = self.query(
                    "platforms",
                    f"fields id,slug,name; where slug = ({wanted}); limit 500;",
                )
                known = {
                    str(r.get("slug")): (r["id"], str(r.get("name") or r.get("slug")))
                    for r in rows
                    if isinstance(r.get("id"), int)
                }
                self.systems = {n: known[s] for n, s in slugs.items() if s in known}
                self.seen = names
            return self.systems


def last_year(folder: str) -> int | None:
    return LAST_YEAR.get(igdb.SLUGS.get(folder, folder))


def originals(chosen: dict[str, tuple[int, str]], rest: str) -> str:
    """Conditions for games first released while a chosen system was still sold,
    without mods (5) and forks (12). Systems without a last year keep all games.
    Every group repeats the shared conditions, because IGDB only documents
    alternatives between whole groups."""
    years: dict[int | None, set[int]] = {}
    for folder, (key, _) in chosen.items():
        years.setdefault(last_year(folder), set()).add(key)
    groups = []
    for year, keys in years.items():
        group = f"platforms = ({','.join(map(str, sorted(keys)))}){rest}"
        if year:
            end = int(datetime(year + 1, 1, 1, tzinfo=UTC).timestamp())
            group += f" & first_release_date < {end} & game_type != (5,12)"
        groups.append(f"({group})")
    return " | ".join(groups)


def names(value: Any) -> list[str]:
    return [
        str(x["name"]) for x in value or [] if isinstance(x, dict) and x.get("name")
    ]


def describe(row: dict[str, Any], labels: dict[int, str]) -> dict[str, Any]:
    released = row.get("first_release_date")
    cover = row.get("cover")
    image = cover.get("image_id") if isinstance(cover, dict) else None
    developers = [
        c.get("company")
        for c in row.get("involved_companies") or []
        if isinstance(c, dict) and c.get("developer")
    ]
    return {
        "id": row["id"],
        "name": str(row.get("name") or "Unknown")[:160],
        "summary": str(row.get("summary") or "")[:4000],
        "year": datetime.fromtimestamp(released, UTC).year
        if isinstance(released, int)
        else None,
        "genres": names(row.get("genres"))[:3],
        "developer": ", ".join(names(developers)[:2]),
        "systems": sorted(labels[k] for k in row.get("platforms") or [] if k in labels),
        "cover": image if isinstance(image, str) else None,
    }


def releases(
    row: dict[str, Any], labels: dict[int, str], platforms: dict[str, tuple[int, str]]
) -> list[str]:
    """Library folders for the chosen systems this game was released on."""
    on = set(row.get("platforms") or []) & set(labels)
    return [folder for folder, (key, _) in platforms.items() if key in on]


class Want(BaseModel):
    id: int = Field(gt=0)
    system: str = Field(default="", max_length=40)
    collection: int | None = Field(default=None, gt=0)


def register(members: APIRouter, db: Engine, root: Path, box: Inbox) -> None:
    finder, covers = Finder(db, root), Covers()

    # IGDB is not filtered by age, so children cannot browse it.
    @members.get("/find/systems")
    def systems(req: Request) -> dict[str, Any]:
        adult(req)
        with db.connect() as c:
            if not igdb.credentials(c):
                return {"configured": False, "systems": []}
        unique: dict[int, dict[str, Any]] = {}
        for folder, (key, name) in finder.platforms().items():
            unique.setdefault(
                key, {"folder": folder, "name": name, "until": last_year(folder)}
            )
        return {
            "configured": True,
            "systems": sorted(unique.values(), key=lambda s: s["name"].lower()),
        }

    @members.get("/find")
    def find(
        req: Request,
        q: str = Query("", max_length=120),
        system: str = Query("", max_length=40),
        sort: Literal["name", "popular", "newest"] = "name",
        original: bool = False,
        page: int = Query(0, ge=0, le=1000),
    ) -> dict[str, Any]:
        adult(req)
        platforms = finder.platforms()
        if system and system not in platforms:
            raise HTTPException(404, "IGDB does not list that system.")
        chosen = {system: platforms[system]} if system else platforms
        if not chosen:
            return {"games": [], "more": False}
        labels = dict(chosen.values())
        text = q.strip()
        extra, order = SORTS[sort]
        start = ""
        if text:  # IGDB ranks searches itself and refuses a sort
            start, extra, order = f"search {igdb.quoted(text)}; ", "", ""
        rest = f" & version_parent = null{extra}"
        if original:
            where = originals(chosen, rest)
        else:
            where = f"platforms = ({','.join(map(str, sorted(labels)))}){rest}"
        body = f"{start}{FIELDS}where {where}; {order}"
        with finder.turn():
            rows = finder.query(
                "games", f"{body}limit {PAGE + 1}; offset {page * PAGE};"
            )
        with db.connect() as c:
            owned = wants.Owned(c)
            wanted = set(c.exec_driver_sql("select id from wants").scalars())
        games = []
        for row in rows[:PAGE]:
            if not isinstance(row.get("id"), int):
                continue
            game = describe(row, labels)
            mine = owned.find(
                row["id"],
                game["name"],
                releases(row, labels, platforms),
                only=bool(system),
            )
            game["wanted"] = row["id"] in wanted
            game["owned"] = sorted(
                {
                    platforms.get(folder, (0, folder))[1]
                    for folder in (Path(r.path).parts[0] for r in mine)
                }
            )
            games.append(game)
        return {"games": games, "more": len(rows) > PAGE}

    @members.post("/wants", status_code=201)
    def want(req: Request, form: Want) -> dict[str, int]:
        """Want a game for the household. It is filed for everyone once found."""
        who = adult(req)
        platforms = finder.platforms()
        if form.system and form.system not in platforms:
            raise HTTPException(404, "IGDB does not list that system.")
        labels = dict([platforms[form.system]] if form.system else platforms.values())
        with finder.turn():
            rows = finder.query("games", f"{FIELDS}where id = {form.id};")
        if not rows:
            raise HTTPException(404, "IGDB no longer has that game.")
        game = describe(rows[0], labels)
        folders = releases(rows[0], labels, platforms)
        if not folders:
            raise HTTPException(409, "That game wasn’t released for your systems.")
        with db.begin() as c:
            if form.collection:
                shelves.find(c, who, form.collection, edit=True)
            c.exec_driver_sql(
                "insert or ignore into wants(id,name,year,cover,system,systems,folders,person,collection) values(?,?,?,?,?,?,?,?,?)",
                (
                    form.id,
                    game["name"],
                    game["year"],
                    game["cover"],
                    form.system,
                    json.dumps(game["systems"]),
                    json.dumps(folders),
                    who.person,
                    form.collection,
                ),
            )
        box.wake.set()
        return {"id": form.id}

    @members.get("/find/cover/{image}")
    async def cover(req: Request, image: str) -> Response:
        """Covers come through the server, so browsers never contact IGDB."""
        adult(req)
        if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", image):
            raise HTTPException(404, "Unknown cover")
        return picture(req, await covers.get(image, req.receive), "image/png")
