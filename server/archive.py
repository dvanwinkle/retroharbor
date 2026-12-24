"""Fill wanted games from the owner's own folder of zipped games (decision 037).

It reads one folder tree the owner provides and never changes it. A match is
copied to the inbox, which checks and files it for everyone. Nothing here
contacts the network."""

import hashlib
import json
import logging
import lzma
import os
import re
import secrets
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import Connection, Engine

from . import igdb, wants
from .devices import open_regular
from .discs import DESCRIPTORS, TRACKS
from .inbox import EXTENSIONS, HEADERS, Inbox, clean, folders, mode
from .library import FORMATS

log = logging.getLogger(__name__)
REFRESH = 600  # seconds before unchanged top folders are listed again
LIMIT = 4 << 30
DAMAGED = (
    zipfile.BadZipFile,
    zipfile.LargeZipFile,
    zlib.error,
    lzma.LZMAError,
    NotImplementedError,
    EOFError,
)
PACKED = {"zip", "7z"}
MEMBERS = 1000
TEMP = ".import-"
# Everyday names for folders that are not named like the library's.
NAMES = {
    "nintendo": "nes",
    "famicom": "nes",
    "super nintendo": "snes",
    "super famicom": "snes",
    "sfc": "snes",
    "gameboy": "gb",
    "gameboy color": "gbc",
    "gameboy advance": "gba",
    "ds": "nds",
    "genesis": "genesis",
    "mega drive": "genesis",
    "sega genesis": "genesis",
    "sega mega drive": "genesis",
    "master system": "sms",
    "sega master system": "sms",
    "game gear": "gamegear",
    "gg": "gamegear",
    "turbografx-16": "pcengine",
    "turbografx 16": "pcengine",
    "pc engine": "pcengine",
}
# Which version to take when a game has several, best first.
REGIONS = ("world", "usa", "europe", "australia", "japan")
UNFINISHED = re.compile(
    r"[\(\[](?:beta|proto|demo|sample|hack|pirate|unl|aftermarket|test|kiosk|bad|[bhopt]\d*[\]\)])",
    re.I,
)


class Refused(Exception):
    """Why a file cannot be used, written for people."""


def system(name: str, library: list[str]) -> str:
    """The library folder an archive folder's games belong in, or empty."""
    plain = re.sub(r"\s*[\(\[].*$", "", name).strip().lower()
    if plain in library:
        return plain
    options = [plain]
    if plain in NAMES:
        options.append(NAMES[plain])
    for header, systems in HEADERS.items():
        if plain == header or plain == header.partition(" - ")[2]:
            options += systems
    slugs = {igdb.SLUGS.get(o, o) for o in options}
    return next(
        (f for f in library if f in options or igdb.SLUGS.get(f, f) in slugs), ""
    )


def rank(name: str) -> tuple[Any, ...]:
    """Sorts versions of one game: finished ones first, then by region, then
    the newest revision."""
    low = name.lower()
    region = next(
        (i for i, r in enumerate(REGIONS) if re.search(rf"[\(,] ?{r}\b", low)),
        len(REGIONS),
    )
    revision = re.search(r"\(rev ([0-9a-z]+)\)", low)
    newest = [-ord(ch) for ch in revision[1].rjust(4, "0")] if revision else [0]
    return bool(UNFINISHED.search(name)), region, newest, low


class Archive:
    def __init__(self, db: Engine, root: Path, base: Path, box: Inbox) -> None:
        self.db, self.root, self.base, self.box = db, root, base, box
        self.stamp: tuple[Any, ...] = ()
        self.listed = 0.0
        self.games: dict[str, dict[str, list[str]]] = {}
        self.counts: dict[str, int] = {}
        self.unknown: list[str] = []
        self.tried: dict[int, tuple[Any, ...]] = {}

    def load(self) -> None:
        """List the archive by system and title. Only names are read."""
        try:
            tops = sorted(
                (e.name, e.stat(follow_symlinks=False).st_mtime_ns)
                for e in os.scandir(self.base)
                if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")
            )
        except OSError:
            tops = []
        library = folders(self.root)
        stamp = (tuple(tops), tuple(library))
        if stamp == self.stamp and time.monotonic() - self.listed < REFRESH:
            return
        games: dict[str, dict[str, list[str]]] = {}
        counts: dict[str, int] = {}
        unknown = []
        for top, _ in tops:
            into = system(top, library)
            if not into:
                unknown.append(top)
                continue
            titles = games.setdefault(into, {})
            for folder, dirs, names in os.walk(self.base / top):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for name in names:
                    path = Path(folder, name)
                    kind = path.suffix.lower()[1:]
                    if name.startswith(".") or kind not in FORMATS:
                        continue
                    if title := igdb.normal(igdb.clean(path.stem)):
                        titles.setdefault(title, []).append(
                            path.relative_to(self.base).as_posix()
                        )
                        counts[into] = counts.get(into, 0) + 1
        self.games, self.counts, self.unknown = games, counts, unknown
        self.stamp, self.listed = stamp, time.monotonic()

    def match(self, want: Any) -> tuple[str, str] | None:
        """The system and file for a wanted game, by exact normalized title."""
        for into in json.loads(want.folders):
            found = self.games.get(into, {}).get(igdb.normal(want.name))
            if found:
                return into, min(found, key=lambda p: rank(Path(p).stem))
        return None

    def run(self) -> None:
        with self.db.connect() as c:
            rows = c.exec_driver_sql(
                "select * from wants where sha='' and sent is null"
            ).all()
            if not rows:
                return
            owned = wants.Owned(c)
        self.load()
        for want in rows:
            if wants.arrived(owned, want):
                continue
            note = ""
            if self.counts:
                found = self.match(want)
                if not found:
                    note = "It isn’t in your archive."
                elif not os.access(self.root, os.W_OK):
                    note = "The library is read-only, so it can’t be added."
                else:
                    note = self.bring(want, *found)
            if note != want.note:
                with self.db.begin() as c:
                    c.exec_driver_sql(
                        "update wants set note=? where id=?", (note, want.id)
                    )

    def bring(self, want: Any, into: str, path: str) -> str:
        """Copy one game to the inbox. Returns why not, or empty."""
        try:
            with open_regular(self.base, path) as f:
                info = os.fstat(f.fileno())
                attempt = (path, info.st_size, info.st_mtime_ns)
                if self.tried.get(want.id) == attempt:
                    return str(want.note)  # it failed before and has not changed
                self.place(want, into, path, f)
            self.tried.pop(want.id, None)
            return ""
        except Refused as exc:
            self.tried[want.id] = attempt
            return str(exc)
        except DAMAGED:
            self.tried[want.id] = attempt
            return f"{Path(path).name} is damaged or uses an unsupported format."
        except OSError:
            # Storage can come back, so this is tried again. Log it once.
            note = "It couldn’t be copied. Check the archive and library storage."
            if want.note != note:
                log.exception("Copying a wanted game from the archive failed")
            return note

    def place(self, want: Any, into: str, path: str, f: BinaryIO) -> None:
        name = Path(path).name
        kind = Path(path).suffix.lower()[1:]
        if kind == "7z":
            raise Refused("Its archive file is a .7z, which can’t be unpacked here.")
        if kind != "zip":
            self.copy(want, into, name, f)
            return
        with zipfile.ZipFile(f) as z:
            if len(z.infolist()) > MEMBERS:
                raise Refused(f"{name} holds too many files.")
            members = [m for m in z.infolist() if not m.is_dir()]
            suffixes = {m.filename: Path(m.filename).suffix.lower() for m in members}
            if any(s in DESCRIPTORS | TRACKS for s in suffixes.values()):
                raise Refused(
                    "It is made of several files. Move it into the library yourself."
                )
            usable = [
                m for m in members if suffixes[m.filename][1:] in FORMATS - PACKED
            ]
            if len(usable) != 1:
                raise Refused(f"{name} doesn’t hold exactly one game file.")
            member = usable[0]
            if member.flag_bits & 1:
                raise Refused(f"{name} is password protected.")
            if member.file_size > LIMIT:
                raise Refused(f"{name} holds a file over 4 GB.")
            inner = clean(Path(member.filename.replace("\\", "/")).name)
            with z.open(member) as body:
                self.copy(want, into, inner, body)

    def copy(self, want: Any, into: str, name: str, body: Any) -> None:
        name = clean(name)
        if not name:
            raise Refused("Its file name can’t be used.")
        suffix = Path(name).suffix.lower()[1:]
        if suffix in EXTENSIONS and into not in EXTENSIONS[suffix]:
            # A folder can be wrong. Its games say what they are.
            library = folders(self.root)
            into = next((s for s in EXTENSIONS[suffix] if s in library), into)
        root, inbox = self.box.open()
        temp = TEMP + secrets.token_hex(8)
        try:
            for old in os.listdir(inbox):
                if old.startswith(TEMP):  # left by an interrupted copy
                    os.unlink(old, dir_fd=inbox)
            out = os.open(
                temp,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=inbox,
            )
            try:
                os.fchmod(out, mode(inbox, file=True))
                digest, size = hashlib.sha256(), 0
                with os.fdopen(out, "wb") as dst:
                    while chunk := body.read(1 << 20):
                        size += len(chunk)
                        if size > LIMIT:
                            raise Refused(f"{name} is over 4 GB.")
                        digest.update(chunk)
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
                self.hand_over(want, into, name, inbox, temp, digest.hexdigest())
            finally:
                try:
                    os.unlink(temp, dir_fd=inbox)
                except FileNotFoundError:
                    pass
        finally:
            os.close(inbox)
            os.close(root)

    def hand_over(
        self, want: Any, into: str, name: str, inbox: int, temp: str, sha: str
    ) -> None:
        """Give the copy to the inbox as already settled, so it is filed at once."""
        with self.box.lock, self.db.begin() as c:
            c.exec_driver_sql("begin immediate")
            if not c.exec_driver_sql(
                "update wants set sha=?,note='' where id=? and sha=''", (sha, want.id)
            ).rowcount:
                return  # taken off the list meanwhile
            if have(c, sha):
                return  # already here under another name
            try:
                os.stat(name, dir_fd=inbox, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise Refused(f"The inbox already has a different {name}.")
            info = os.stat(temp, dir_fd=inbox, follow_symlinks=False)
            c.exec_driver_sql(
                """insert into inbox(name,stamp,size,sha,state,choice,accept) values(?,?,?,?,'ready',?,1)
                on conflict(name) do update set stamp=excluded.stamp,size=excluded.size,sha=excluded.sha,
                state='ready',system='',source='',dump='',target='',detail='',choice=excluded.choice,accept=1,changed=unixepoch()""",
                (
                    name,
                    f"{info.st_ino}/{info.st_size}/{info.st_mtime_ns}",
                    info.st_size,
                    sha,
                    into,
                ),
            )
            c.exec_driver_sql(
                "insert into audit(event) values(?)",
                (f"want {want.id} copied from the archive",),
            )
            os.rename(temp, name, src_dir_fd=inbox, dst_dir_fd=inbox)
        self.box.wake.set()


def have(c: Connection, sha: str) -> bool:
    return bool(
        c.exec_driver_sql(
            "select 1 from files where sha=? and present=1 and game is not null", (sha,)
        ).first()
    )
