"""Browse and search IGDB for games on the library's systems. It lists games
and marks the ones already in the library; it never offers game files."""

import json
import re
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Engine

from . import igdb, shelves, wants
from .accounts import adult
from .assets import valid_png
from .inbox import Inbox, folders

PAGE = 40
COVERS = 400  # kept in memory, so paging back does not fetch them again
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


class Finder:
    def __init__(self, db: Engine, root: Path) -> None:
        self.db, self.root = db, root
        self.lock = Lock()  # one browse request at a time
        self.client: igdb.Client | None = None
        self.seen: tuple[str, ...] = ()
        self.systems: dict[str, tuple[int, str]] = {}
        self.covers: OrderedDict[str, bytes] = OrderedDict()

    def query(self, endpoint: str, body: str) -> list[dict[str, Any]]:
        """Call with the lock held."""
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
        with self.lock:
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
    finder = Finder(db, root)

    # IGDB is not filtered by age, so children cannot browse it.
    @members.get("/find/systems")
    def systems(req: Request) -> dict[str, Any]:
        adult(req)
        with db.connect() as c:
            if not igdb.credentials(c):
                return {"configured": False, "systems": []}
        unique: dict[int, dict[str, str]] = {}
        for folder, (key, name) in finder.platforms().items():
            unique.setdefault(key, {"folder": folder, "name": name})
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
        page: int = Query(0, ge=0, le=1000),
    ) -> dict[str, Any]:
        adult(req)
        platforms = finder.platforms()
        if system and system not in platforms:
            raise HTTPException(404, "IGDB does not list that system.")
        chosen = [platforms[system]] if system else list(platforms.values())
        if not chosen:
            return {"games": [], "more": False}
        labels = dict(chosen)
        where = "where platforms = ({}) & version_parent = null".format(
            ",".join(str(key) for key in sorted(labels))
        )
        text = q.strip()
        extra, order = SORTS[sort]
        if text:  # IGDB ranks searches itself and refuses a sort
            body = f"search {igdb.quoted(text)}; {FIELDS}{where}; "
        else:
            body = f"{FIELDS}{where}{extra}; {order}"
        with finder.lock:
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
        with finder.lock:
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
    def cover(req: Request, image: str) -> Response:
        """Covers come through the server, so browsers never contact IGDB."""
        adult(req)
        if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", image):
            raise HTTPException(404, "Unknown cover")
        body = finder.covers.get(image)
        if body is None:
            try:
                body = igdb.http(igdb.COVER.format(image))
            except igdb.Failed as exc:
                raise HTTPException(502, str(exc)) from None
            if not valid_png(body):
                raise HTTPException(404, "Unknown cover")
            with finder.lock:
                finder.covers[image] = body
                while len(finder.covers) > COVERS:
                    finder.covers.popitem(last=False)
        return Response(body, media_type="image/png")
