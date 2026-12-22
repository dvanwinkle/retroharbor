"""Browse and search IGDB for games on the library's systems. It lists games
and marks the ones already in the library; it never offers game files."""

import re
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import Engine

from . import igdb
from .assets import valid_png
from .inbox import folders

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

    def owned(self) -> tuple[dict[int, list[Any]], dict[str, list[Any]]]:
        """Present library games by IGDB match, and by normalized title."""
        matches: dict[int, list[Any]] = {}
        titles: dict[str, list[Any]] = {}
        with self.db.connect() as c:
            rows = c.exec_driver_sql(
                "select g.id,g.title file,"
                "json_extract(cast(m.body as text),'$.title') title,i.match,"
                "(select path from files f where f.game=g.id and f.present=1 limit 1) path "
                "from games g left join media m on m.game=g.id and m.kind='json' "
                "left join igdb i on i.game=g.id"
            ).all()
        for row in rows:
            if not row.path:
                continue
            if row.match:
                matches.setdefault(row.match, []).append(row)
            for title in {row.title or "", igdb.clean(row.file)}:
                if key := igdb.normal(title):
                    titles.setdefault(key, []).append(row)
        return matches, titles


def names(value: Any) -> list[str]:
    return [
        str(x["name"]) for x in value or [] if isinstance(x, dict) and x.get("name")
    ]


def register(admin: APIRouter, db: Engine, root: Path) -> None:
    finder = Finder(db, root)

    @admin.get("/find/systems")
    def systems() -> dict[str, Any]:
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

    @admin.get("/find")
    def find(
        q: str = Query("", max_length=120),
        system: str = Query("", max_length=40),
        sort: Literal["name", "popular", "newest"] = "name",
        page: int = Query(0, ge=0, le=1000),
    ) -> dict[str, Any]:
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
        matches, titles = finder.owned()
        games = []
        for row in rows[:PAGE]:
            if not isinstance(row.get("id"), int):
                continue
            name = str(row.get("name") or "Unknown")[:160]
            on = set(row.get("platforms") or []) & set(labels)
            # A title alone only counts on a system this game came out for.
            mine = {r.id: r for r in matches.get(row["id"], [])}
            for r in titles.get(igdb.normal(name), []):
                key = platforms.get(Path(r.path).parts[0], (0, ""))[0]
                if not r.match and key in on:
                    mine[r.id] = r
            if system:
                mine = {
                    k: r
                    for k, r in mine.items()
                    if platforms.get(Path(r.path).parts[0]) == platforms[system]
                }
            released = row.get("first_release_date")
            cover = row.get("cover")
            image = cover.get("image_id") if isinstance(cover, dict) else None
            games.append(
                {
                    "id": row["id"],
                    "name": name,
                    "summary": str(row.get("summary") or "")[:4000],
                    "year": datetime.fromtimestamp(released, UTC).year
                    if isinstance(released, int)
                    else None,
                    "genres": names(row.get("genres"))[:3],
                    "developer": ", ".join(
                        names(
                            [
                                c.get("company")
                                for c in row.get("involved_companies") or []
                                if isinstance(c, dict) and c.get("developer")
                            ]
                        )[:2]
                    ),
                    "systems": sorted(labels[key] for key in on),
                    "cover": image if isinstance(image, str) else None,
                    "owned": sorted(
                        {
                            platforms.get(folder, (0, folder))[1]
                            for r in mine.values()
                            for folder in [Path(r.path).parts[0]]
                        }
                    ),
                }
            )
        return {"games": games, "more": len(rows) > PAGE}

    @admin.get("/find/cover/{image}")
    def cover(image: str) -> Response:
        """Covers come through the server, so browsers never contact IGDB."""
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
