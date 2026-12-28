"""Optional game metadata and covers from IGDB, with the owner's own Twitch
developer credentials. Sidecar files always win over IGDB."""

import hashlib
import json
import logging
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPException as BrokenReply
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Thread
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, Engine

from . import devices
from .assets import Metadata, valid_png

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
API = "https://api.igdb.com/v4/"
COVER = "https://images.igdb.com/igdb/image/upload/t_cover_big/{}.png"
# Fits the whole picture, where the screenshot sizes crop old 4:3 screens.
SHOT = "https://images.igdb.com/igdb/image/upload/t_720p/{}.jpg"
SHOTS = 10  # screenshots kept for a game
BATCH = 25  # games whose screenshots are fetched before looking for new games
# IGDB's names for the ratings that play rules know, strictest last.
RATINGS = {
    "ESRB": {"EC": "E", "E": "E", "E10": "E10+", "E10+": "E10+", "T": "T"}
    | {"M": "M", "AO": "AO"},
    "PEGI": {"3": "3", "THREE": "3", "7": "7", "SEVEN": "7", "12": "12"}
    | {"TWELVE": "12", "16": "16", "SIXTEEN": "16", "18": "18", "EIGHTEEN": "18"},
}
IMAGE = re.compile(r"[A-Za-z0-9_]{1,40}")
log = logging.getLogger(__name__)
PAUSE = 0.26  # IGDB allows four requests a second.
CLOSING = 2  # seconds a shutdown waits for a lookup to stop
FOUND = 20  # games listed for a search from a game's page
ROOM = 4  # requests from game pages that may wait for IGDB at once
LIMIT = 5  # seconds for each picture while the administrator waits
OUTAGE = 6  # games in a row without a proper answer before a lookup gives up

# Library folder names that differ from IGDB's platform slugs.
SLUGS = {
    "genesis": "genesis-slash-megadrive",
    "megadrive": "genesis-slash-megadrive",
    "mastersystem": "sms",
    "psx": "ps",
    "pcengine": "turbografx16--1",
    "tg16": "turbografx16--1",
    "pcenginecd": "turbografx-16-slash-pc-engine-cd",
    "dreamcast": "dc",
    "gamecube": "ngc",
    "sega32x": "sega32",
    "ngp": "neo-geo-pocket",
    "ngpc": "neo-geo-pocket-color",
    "wswan": "wonderswan",
    "wswanc": "wonderswan-color",
    "atarist": "atari-st",
    "neogeo": "neogeoaes",
}


class Failed(Exception):
    """IGDB gave no proper answer. It may be down, or stumble over one game."""


class Missing(Failed):
    """IGDB works, but has nothing for this one game or picture."""


class Refused(Failed):
    """IGDB turns every request away for now."""


class Pace:
    """Spaces out API requests from every client, since IGDB's limit covers
    browsing and background lookups together."""

    def __init__(self) -> None:
        self.lock, self.next = Lock(), 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next)
            self.next = start + PAUSE
        time.sleep(start - now)


pace = Pace()


def http(
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    limit: float | None = None,
) -> bytes:
    """With a limit in seconds, it asks once and gives up on an answer that is
    still trickling in by then."""
    request = urllib.request.Request(url, data=body, headers=headers or {})
    tries = 1 if limit else 3
    for attempt in range(tries):
        end = time.monotonic() + limit if limit else None
        try:
            with urllib.request.urlopen(request, timeout=limit or 20) as response:
                if end is None:
                    return bytes(response.read(4 << 20))
                answer = b""
                while len(answer) < 4 << 20 and (part := response.read1(1 << 16)):
                    answer += part
                    if time.monotonic() > end:
                        raise TimeoutError
                return answer
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                if attempt < tries - 1:
                    time.sleep(1 + attempt)
                continue
            # Signing in answers 400 to an unknown client. Elsewhere that is
            # about the one request, and the image server has no sign-in.
            if (exc.code in (401, 403) and url.startswith((TOKEN_URL, API))) or (
                exc.code == 400 and url.startswith(TOKEN_URL)
            ):
                raise Refused("IGDB refused the credentials.") from None
            kind = Missing if exc.code < 500 else Failed
            raise kind(f"IGDB answered {exc.code}.") from None
        except (OSError, BrokenReply) as exc:
            raise Failed("Could not reach IGDB.") from exc
    raise Refused("IGDB is busy. Try again later.")


def clean(title: str) -> str:
    """A filename's title without region and release tags."""
    title = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title)
    return re.sub(r"\s+", " ", title.replace("_", " ")).strip()


def normal(title: str) -> str:
    """A title reduced to what must agree for two names to be the same game."""
    s = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", "and")
    # "Legend of Zelda, The - A Link..." files as "The Legend of Zelda..."
    s = re.sub(r"^the |, the(?= - |:|$)", "", s)
    return re.sub(r"[^a-z0-9+]", "", s)


def same(a: str, b: str) -> bool:
    return normal(a) == normal(b)


class Client:
    def __init__(self, client_id: str, secret: str):
        self.client_id, self.secret = client_id, secret
        self.token, self.expires = "", 0.0

    def authorize(self) -> None:
        query = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.secret,
                "grant_type": "client_credentials",
            }
        )
        try:
            reply = json.loads(http(TOKEN_URL + "?" + query, b""))
            self.token = str(reply["access_token"])
            self.expires = time.time() + int(reply["expires_in"]) - 60
        except (KeyError, ValueError, TypeError) as exc:
            raise Failed("IGDB sent an unexpected answer.") from exc

    def query(self, endpoint: str, body: str) -> list[dict[str, Any]]:
        if time.time() >= self.expires:
            self.authorize()
        pace.wait()
        raw = http(
            API + endpoint,
            body.encode(),
            {
                "Client-ID": self.client_id,
                "Authorization": "Bearer " + self.token,
                "Accept": "application/json",
            },
        )
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise Failed("IGDB sent an unexpected answer.") from exc
        if not isinstance(result, list):
            raise Failed("IGDB sent an unexpected answer.")
        return [r for r in result if isinstance(r, dict)]


def quoted(text: str) -> str:
    return '"' + text.replace("\\", " ").replace('"', " ") + '"'


def year(stamp: Any) -> int | None:
    """The year of an IGDB date, unless it is missing or makes no sense."""
    try:
        found = datetime.fromtimestamp(stamp, UTC).year
    except ArithmeticError, OSError, TypeError, ValueError:
        return None
    return found if 1900 <= found <= 2200 else None


def entry(client: Client, game: int, more: str = "") -> dict[str, Any]:
    """One IGDB game with the fields for its details, and any others named."""
    rows = client.query(
        "games",
        "fields name,summary,first_release_date,genres.name,cover.image_id,"
        "involved_companies.developer,involved_companies.publisher,involved_companies.id,"
        "involved_companies.company.name,multiplayer_modes.offlinemax"
        f"{more}; where id = {int(game)};",
    )
    if not rows:
        raise Missing("IGDB no longer has that game.")
    return rows[0]


def details(client: Client, game: int) -> tuple[bytes, bytes | None]:
    return parse(entry(client, game))


def parse(g: dict[str, Any], limit: float | None = None) -> tuple[bytes, bytes | None]:
    """A game's details, and its cover from the image server."""
    # IGDB usually enters the original developer and publisher before
    # regional ones.
    companies = sorted(
        (c for c in g.get("involved_companies", []) if isinstance(c, dict)),
        key=lambda c: int(c["id"]) if isinstance(c.get("id"), int) else 1 << 62,
    )

    def company(role: str) -> str:
        names: list[str] = []
        for c in companies:
            if c.get(role) and isinstance(c.get("company"), dict):
                name = str(c["company"].get("name", ""))
                if name and name not in names:
                    names.append(name)
        return ", ".join(names[:2])[:160]

    players = max(
        [1]
        + [
            int(m.get("offlinemax") or 1)
            for m in g.get("multiplayer_modes", [])
            if isinstance(m, dict)
        ]
    )
    genres = [x.get("name", "") for x in g.get("genres", []) if isinstance(x, dict)]
    meta = Metadata(
        title=str(g.get("name") or "")[:160] or "Unknown",
        description=str(g.get("summary") or "")[:4000],
        genre=", ".join(str(x) for x in genres[:2])[:80],
        players=min(players, 128),
        year=year(g.get("first_release_date")),
        developer=company("developer"),
        publisher=company("publisher"),
    )
    cover = None
    image = (
        g.get("cover", {}).get("image_id") if isinstance(g.get("cover"), dict) else None
    )
    if isinstance(image, str) and IMAGE.fullmatch(image):
        try:
            body = http(COVER.format(image), limit=limit)
        except Missing:
            body = b""  # the details are worth having without it
        cover = body if valid_png(body) else None
    return meta.model_dump_json().encode(), cover


def pictures(g: dict[str, Any]) -> list[str]:
    """The names of a game's screenshots, in IGDB's order."""
    return [
        s["image_id"]
        for s in g.get("screenshots") or []
        if isinstance(s, dict)
        and isinstance(s.get("image_id"), str)
        and IMAGE.fullmatch(s["image_id"])
    ][:SHOTS]


def usable(shot: bytes) -> bool:
    return shot.startswith(b"\xff\xd8\xff") and len(shot) <= 2**21


def store(c: Connection, game: str, meta: bytes, cover: bytes | None) -> None:
    """Keep IGDB data unless a sidecar supplies that kind."""
    for kind, body in (("json", meta), ("png", cover)):
        if body is None:
            continue
        c.exec_driver_sql(
            "insert into media values(?,?,?,?,?) on conflict(game,kind) do update "
            "set name=excluded.name,sha=excluded.sha,body=excluded.body "
            "where media.name like 'igdb.%'",
            (game, kind, "igdb." + kind, hashlib.sha256(body).hexdigest(), body),
        )


def managed() -> bool:
    """Whether the environment supplies the credentials, over any saved ones."""
    return all(
        os.getenv(k, "").strip() for k in ("IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET")
    )


def credentials(c: Connection) -> tuple[str, str] | None:
    if managed():
        return os.environ["IGDB_CLIENT_ID"].strip(), os.environ[
            "IGDB_CLIENT_SECRET"
        ].strip()
    rows: dict[str, str] = dict(
        c.exec_driver_sql(
            "select key,value from settings where key in ('igdb_id','igdb_secret')"
        ).all()
    )
    if "igdb_id" in rows and "igdb_secret" in rows:
        return rows["igdb_id"], rows["igdb_secret"]
    return None


class Lookups:
    """Runs one lookup at a time in the background, whether started from
    Settings or by the inbox."""

    def __init__(self) -> None:
        self.busy, self.stop = Lock(), Event()
        self.thread: Thread | None = None

    def start(self, work: Callable[[Event], None]) -> bool:
        """False if a lookup is running already."""
        if not self.busy.acquire(blocking=False):
            return False

        def run() -> None:
            try:
                work(self.stop)
            except InterruptedError:
                pass  # the server is shutting down
            finally:
                self.busy.release()

        self.thread = Thread(target=run, daemon=True)
        self.thread.start()
        return True

    def close(self) -> None:
        """Stop, without waiting out a slow answer. One that still comes after
        this is dropped."""
        self.stop.set()
        if self.thread:
            self.thread.join(CLOSING)


def proceed(stop: Event) -> None:
    """Called before each step, so that a lookup ends with the server."""
    if stop.is_set():
        raise InterruptedError


def match(db: Engine, client: Client, stop: Event) -> dict[str, str]:
    """Identify new games, then fetch missing screenshots. New games go first,
    even when many screenshots are waiting. Returns the titles, by ID, of games
    IGDB could not answer for. They have no answer yet, so the next lookup tries
    them again."""
    skipped: dict[str, str] = {}
    tried: set[str] = set()
    sent = False
    while True:
        proceed(stop)
        identify(db, client, skipped, stop)
        rated = ratings(db, client, stop)
        proceed(stop)
        # Details and ratings decide what handhelds get, screenshots do not.
        if rated or not sent:
            devices.refresh(db)
            sent = True
        if not screenshots(db, client, tried, stop):
            return skipped


def rating(found: Any) -> str:
    """The ESRB rating among IGDB's, or else PEGI's."""
    names: dict[str, set[str]] = {}
    for r in found if isinstance(found, list) else []:
        try:
            names.setdefault(str(r["organization"]["name"]).strip().upper(), set()).add(
                str(r["rating_category"]["rating"]).strip().upper()
            )
        except KeyError, TypeError:
            continue
    for organization, known in RATINGS.items():
        given = {known[n] for n in names.get(organization, ()) if n in known}
        if given:
            return max(given, key=list(known.values()).index)
    return ""


def ratings(db: Engine, client: Client, stop: Event) -> bool:
    """Look up the age ratings of matched games. False if there were none to do."""
    with db.connect() as c:
        waiting = list(
            c.exec_driver_sql(
                "select distinct match from igdb where state='matched' and rating is null order by match"
            ).scalars()
        )
    for i in range(0, len(waiting), 500):
        batch = waiting[i : i + 500]
        ids = ",".join(str(int(x)) for x in batch)
        rows = client.query(
            "games",
            "fields age_ratings.organization.name,age_ratings.rating_category.rating;"
            f" where id = ({ids}); limit 500;",
        )
        found = {r.get("id"): rating(r.get("age_ratings")) for r in rows}
        proceed(stop)
        with db.begin() as c:
            for key in batch:
                c.exec_driver_sql(
                    "update igdb set rating=? where match=? and rating is null",
                    (found.get(key, ""), key),
                )
    return bool(waiting)


def screenshots(db: Engine, client: Client, tried: set[str], stop: Event) -> bool:
    """Fetch one batch of matched games' screenshots, or return False."""
    with db.connect() as c:
        waiting = c.exec_driver_sql(
            "select game,match from igdb where state='matched' and shots is null order by game"
        ).all()
    games = [g for g in waiting if g.game not in tried][:BATCH]
    if not games:
        return False
    ids = ",".join(str(x) for x in sorted({int(g.match) for g in games}))
    rows = client.query(
        "games", f"fields screenshots.image_id; where id = ({ids}); limit {BATCH};"
    )
    images = {r.get("id"): pictures(r) for r in rows}
    failed = 0
    for g in games:
        tried.add(g.game)
        found, complete = [], True
        for position, image in enumerate(images.get(g.match, [])):
            proceed(stop)
            try:
                body = http(SHOT.format(image))
            except Failed:
                complete = False
                failed += 1
                if failed > 5:  # the image server is down, not one picture
                    raise
                continue
            if usable(body):
                found.append((g.game, image, position, body))
        proceed(stop)
        with db.begin() as c:
            # The owner may have changed the match or removed the game meanwhile.
            if not c.exec_driver_sql(
                "update igdb set shots=case when ? then 1 end where game=? and match=?",
                (complete, g.game, g.match),
            ).rowcount:
                continue
            for shot in found:
                c.exec_driver_sql(
                    "insert or replace into screenshots values(?,?,?,?)", shot
                )
    return True


def systems(client: Client, folders: Iterable[str]) -> dict[str, int]:
    """IGDB's platform for each library folder it knows."""
    slugs = {f: SLUGS.get(f, f) for f in folders if f}
    if not slugs:
        return {}
    wanted = ",".join(quoted(s) for s in sorted(set(slugs.values())))
    known = {
        str(row.get("slug")): int(row["id"])
        for row in client.query(
            "platforms", f"fields id,slug; where slug = ({wanted}); limit 500;"
        )
    }
    return {f: known[s] for f, s in slugs.items() if s in known}


def candidate(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "name": str(row.get("name", ""))[:160],
        "year": year(row.get("first_release_date")),
    }


def find(
    client: Client, title: str, platform: int | None
) -> tuple[int | None, list[dict[str, Any]]]:
    """The one IGDB game a title clearly means, if any, and all that came close."""
    title = clean(title)
    where = f" where platforms = ({platform});" if platform else ""
    found = client.query(
        "games",
        f"search {quoted(title)}; fields id,name,first_release_date;{where} limit 5;",
    )
    candidates = [candidate(r) for r in found if isinstance(r.get("id"), int)]
    exact = [x for x in candidates if same(x["name"], title)]
    dated = sorted((x for x in exact if x["year"]), key=lambda x: x["year"])
    if len(exact) > 1 and len(dated) > 1 and dated[0]["year"] < dated[1]["year"]:
        exact = dated[:1]  # A retro library means the earliest release.
    return (exact[0]["id"] if len(exact) == 1 else None), candidates


def identify(db: Engine, client: Client, skipped: dict[str, str], stop: Event) -> None:
    """Look up every game that has no sidecar metadata and no answer yet, except
    those skipped before. One that IGDB cannot answer for joins them."""
    with db.connect() as c:
        games = c.exec_driver_sql(
            """select g.id,g.title,(select path from files f where f.game=g.id limit 1) path from games g
            where not exists(select 1 from media m where m.game=g.id and m.kind='json' and m.name not like 'igdb.%')
            and not exists(select 1 from igdb i where i.game=g.id)
            order by path"""
        ).all()
        # A game brought in for a want is that IGDB game, so nothing is guessed.
        known: dict[str, int] = dict(
            c.exec_driver_sql(
                "select f.game,w.id from wants w join files f on f.sha=w.sha where w.sha!='' and f.present=1 and f.game is not null"
            ).all()
        )
    folders = {g.id: Path(g.path or "").parts[0] if g.path else "" for g in games}
    platforms = systems(client, folders.values())
    failed = 0
    for g in games:
        if g.id in skipped:
            continue
        proceed(stop)
        chosen, candidates = known.get(g.id), list[dict[str, Any]]()
        try:
            if chosen is None:
                platform = platforms.get(folders[g.id])
                chosen, candidates = find(client, g.title, platform)
            meta, cover = details(client, chosen) if chosen is not None else (b"", None)
        except Refused:
            raise
        except (Failed, ArithmeticError, LookupError, TypeError, ValueError) as exc:
            log.warning("IGDB could not answer for %s: %s", g.title, exc)
            skipped[g.id] = g.title
            # Anything else is about this game alone, however many there are.
            failed = failed + 1 if type(exc) is Failed else 0
            if failed >= OUTAGE:
                raise
            continue
        failed = 0
        proceed(stop)
        with db.begin() as c:
            if chosen is not None:
                state = "matched"
            else:
                state = "review" if candidates else "none"
            # The administrator may have chosen on the game's page meanwhile.
            if (
                c.exec_driver_sql(
                    "insert or ignore into igdb(game,state,match,candidates) values(?,?,?,?)",
                    (g.id, state, chosen, json.dumps(candidates)),
                ).rowcount
                and chosen is not None
            ):
                store(c, g.id, meta, cover)


class Found:
    """All that RetroHarbor keeps about one IGDB game, fetched before any of it
    is stored."""

    def __init__(self, client: Client, game: int, folders: set[str]) -> None:
        on = set(systems(client, folders).values())
        g = entry(
            client,
            game,
            ",platforms,age_ratings.organization.name,"
            "age_ratings.rating_category.rating,screenshots.image_id",
        )
        # A system that IGDB does not list cannot be checked.
        if on and not on & set(g.get("platforms") or []):
            raise HTTPException(400, "That game wasn’t released for this system.")
        self.game = game
        self.meta, self.cover = parse(g, LIMIT)
        self.rating = rating(g.get("age_ratings"))
        images = pictures(g)
        self.shots: list[tuple[str, int, bytes]] = []
        self.complete = True
        for position, image in enumerate(images):
            try:
                body = http(SHOT.format(image), limit=LIMIT)
            except Missing:
                self.complete = False  # the next lookup tries again
                continue
            if usable(body):
                self.shots.append((image, position, body))


def replace(c: Connection, game: str, found: Found | None) -> None:
    """Give a game another match, or none, with everything that comes from it.
    The owner's own files stay."""
    c.exec_driver_sql("begin immediate")
    old = c.exec_driver_sql(
        "select g.id,i.match from games g left join igdb i on i.game=g.id where g.id=?",
        (game,),
    ).first()
    if not old:
        raise HTTPException(404, "Unknown game")
    c.exec_driver_sql("delete from media where game=? and name like 'igdb.%'", (game,))
    c.exec_driver_sql("delete from screenshots where game=?", (game,))
    c.exec_driver_sql(
        """insert into igdb(game,state,match,rating,shots) values(?,?,?,?,?) on conflict(game) do update
        set state=excluded.state,match=excluded.match,rating=excluded.rating,shots=excluded.shots""",
        (game, "matched", found.game, found.rating, 1 if found.complete else None)
        if found
        else (game, "none", None, None, None),
    )
    if found:
        store(c, game, found.meta, found.cover)
        for shot in found.shots:
            c.exec_driver_sql(
                "insert or replace into screenshots values(?,?,?,?)", (game, *shot)
            )
    c.exec_driver_sql(
        "insert into audit(event) values(?)",
        (
            f"IGDB match of {game} changed from {old.match or 'none'} to {found.game if found else 'none'}",
        ),
    )
    # The rating and details decide what handhelds get.
    devices.resync_all(c)


def report(skipped: dict[str, str]) -> str:
    """What to tell the owner about games without an answer."""
    if not skipped:
        return ""
    titles = [t if len(t) <= 40 else t[:39] + "…" for t in skipped.values()]
    count = "1 game" if len(titles) == 1 else f"{len(titles)} games"
    names = ", ".join(titles[:3]) + (" and others" if len(titles) > 3 else "")
    return (
        f"IGDB had no usable answer for {count}: {names}. The next lookup tries again."
    )


class Credentials(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    client_id: str = Field(pattern=r"^[A-Za-z0-9]{8,64}$")
    client_secret: str = Field(pattern=r"^[A-Za-z0-9]{8,128}$")


class Choice(BaseModel):
    match: int | None = Field(default=None, gt=0)


class Correction(BaseModel):
    match: int | None = Field(gt=0)  # required, so an empty body clears nothing


def register(admin: APIRouter, db: Engine, lookups: Lookups) -> None:
    last: dict[str, str] = {"error": ""}

    def client() -> Client:
        with db.connect() as c:
            found = credentials(c)
        if not found:
            raise HTTPException(409, "Add IGDB credentials in Settings first.")
        return Client(*found)

    room = BoundedSemaphore(ROOM)

    @contextmanager
    def asking() -> Iterator[None]:
        """Each request that waits for IGDB holds a worker thread, so only a few
        may (decision 049)."""
        if not room.acquire(blocking=False):
            raise HTTPException(
                503, "IGDB is slow to answer. Try again later.", {"Retry-After": "10"}
            )
        try:
            yield
        except Failed as exc:
            raise HTTPException(502, str(exc)) from None
        except ArithmeticError, LookupError, TypeError, ValueError:
            raise HTTPException(502, "IGDB sent an unexpected answer.") from None
        finally:
            room.release()

    def folders(c: Connection, game: str) -> set[str]:
        return {
            Path(p).parts[0]
            for p in c.exec_driver_sql(
                "select path from files where game=?", (game,)
            ).scalars()
        }

    @admin.get("/igdb/games/{game}")
    def candidates(game: str, q: str = Query("", max_length=120)) -> dict[str, Any]:
        """IGDB games on a library game's system, by its file name or `q`."""
        with db.connect() as c:
            row = c.exec_driver_sql(
                """select g.title,i.state,i.match,(select group_concat(kind) from media where game=g.id and name not like 'igdb.%') own
                from games g left join igdb i on i.game=g.id where g.id=?""",
                (game,),
            ).first()
            where = folders(c, game)
        if not row:
            raise HTTPException(404, "Unknown game")
        text = q.strip() or clean(row.title)
        igdb = client()
        with asking():
            on = ",".join(str(x) for x in sorted(set(systems(igdb, where).values())))
            rows = igdb.query(
                "games",
                f"search {quoted(text)}; fields id,name,first_release_date,cover.image_id;"
                + (f" where platforms = ({on});" if on else "")
                + f" limit {FOUND};",
            )
        games = []
        for r in rows:
            if not isinstance(r.get("id"), int):
                continue
            cover = r.get("cover")
            image = cover.get("image_id") if isinstance(cover, dict) else None
            known = isinstance(image, str) and IMAGE.fullmatch(image)
            games.append(candidate(r) | {"cover": image if known else None})
        own = (row.own or "").split(",")
        return {
            "state": row.state or "",
            "match": row.match,
            "own": {"details": "json" in own, "cover": "png" in own},
            "search": text,
            "games": games,
        }

    @admin.post("/igdb/games/{game}")
    def correct(game: str, form: Correction) -> dict[str, Literal["matched", "none"]]:
        """Replace a game's match, whatever it was. IGDB is asked first, so a
        failure changes nothing and the database is never held meanwhile."""
        with db.connect() as c:
            if not c.exec_driver_sql("select 1 from games where id=?", (game,)).first():
                raise HTTPException(404, "Unknown game")
            where = folders(c, game)
        found = None
        if form.match is not None:
            igdb = client()
            with asking():
                found = Found(igdb, form.match, where)
        with db.begin() as c:
            replace(c, game, found)
        return {"state": "matched" if found else "none"}

    @admin.get("/igdb")
    def status() -> dict[str, Any]:
        running = lookups.busy.locked()  # read first, so counts are never older
        with db.connect() as c:
            counts: dict[str, int] = dict(
                c.exec_driver_sql(
                    "select state,count(*) from igdb group by state"
                ).all()
            )
            review = [
                {
                    "game": r.game,
                    "title": r.title,
                    "platform": r.platform,
                    "candidates": json.loads(r.candidates),
                }
                for r in c.exec_driver_sql(
                    "select i.game,g.title,g.platform,i.candidates from igdb i join games g on g.id=i.game where i.state='review' order by g.platform,g.title limit 200"
                )
            ]
            configured = credentials(c) is not None
            waiting = c.exec_driver_sql(
                "select count(*) from igdb where state='matched' and shots is null"
            ).scalar_one()
        return {
            "configured": configured,
            "managed": managed(),
            "running": running,
            "error": last["error"],
            "counts": counts,
            "screenshots_waiting": waiting,
            "review": review,
        }

    @admin.post("/igdb/credentials")
    def save(form: Credentials) -> dict[str, bool]:
        if managed():
            raise HTTPException(409, "The server’s environment sets these.")
        try:
            Client(form.client_id, form.client_secret).authorize()
        except Failed as exc:
            raise HTTPException(400, str(exc)) from None
        with db.begin() as c:
            for key, value in (
                ("igdb_id", form.client_id),
                ("igdb_secret", form.client_secret),
            ):
                c.exec_driver_sql(
                    "insert or replace into settings values(?,?)", (key, value)
                )
        return {"ok": True}

    @admin.post("/igdb/forget")
    def forget() -> dict[str, bool]:
        if managed():
            raise HTTPException(409, "The server’s environment sets these.")
        with db.begin() as c:
            c.exec_driver_sql(
                "delete from settings where key in ('igdb_id','igdb_secret')"
            )
        return {"ok": True}

    def launch(igdb: Client) -> bool:
        """Look up games in the background, unless a lookup is running."""

        def work(stop: Event) -> None:
            try:
                last["error"] = ""
                last["error"] = report(match(db, igdb, stop))
            except Failed as exc:
                last["error"] = str(exc)
            except InterruptedError:
                raise
            except Exception:
                log.exception("IGDB lookup failed")
                last["error"] = "IGDB lookup failed. Check the server log."

        return lookups.start(work)

    @admin.post("/igdb/match", status_code=202)
    def start() -> dict[str, bool]:
        if not launch(client()):
            raise HTTPException(409, "IGDB lookup is already running.")
        return {"ok": True}

    @admin.post("/igdb/review/{game}")
    def choose(game: str, form: Choice) -> dict[str, Literal["matched", "none"]]:
        with db.connect() as c:
            row = c.exec_driver_sql(
                "select candidates from igdb where game=? and state='review'", (game,)
            ).first()
        if not row:
            raise HTTPException(404, "Nothing to review for that game.")
        if form.match is None:
            with db.begin() as c:
                c.exec_driver_sql(
                    "update igdb set state='none',match=null where game=? and state='review'",
                    (game,),
                )
            return {"state": "none"}
        if form.match not in [x["id"] for x in json.loads(row.candidates)]:
            raise HTTPException(400, "Choose one of the listed games.")
        try:
            igdb = client()
            meta, cover = details(igdb, form.match)
        except Failed as exc:
            raise HTTPException(502, str(exc)) from None
        with db.begin() as c:
            # It may have been settled on the game's page meanwhile.
            if not c.exec_driver_sql(
                "update igdb set state='matched',match=? where game=? and state='review'",
                (form.match, game),
            ).rowcount:
                raise HTTPException(404, "Nothing to review for that game.")
            store(c, game, meta, cover)
        launch(igdb)  # for its rating and screenshots
        return {"state": "matched"}
