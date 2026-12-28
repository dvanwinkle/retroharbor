"""Check, file and match games dropped into roms/.retroharbor/inbox.

RetroHarbor only ever creates new files in the library: it never overwrites,
renames or deletes one that is already there. The only files it deletes are an
inbox file, after its copy is verified or when the owner removes it, and its own
temporary files (decision 041).
"""

import contextlib
import ctypes
import errno
import hashlib
import logging
import math
import os
import re
import secrets
import stat
import sys
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event, Lock
from typing import TYPE_CHECKING, Any, Literal

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import Connection, Engine
from starlette.concurrency import run_in_threadpool

from . import igdb, wants
from .devices import open_regular
from .discs import DESCRIPTORS, TRACKS
from .library import FORMATS, stamped

if TYPE_CHECKING:
    from .archive import Archive

log = logging.getLogger(__name__)

SETTLE = 30  # seconds a file must sit unchanged, so a copy in progress is left alone
RETRY = 600  # seconds before trying again to read or file a game that failed
OUTAGE = 30  # seconds before another lookup after one that failed
UPLOAD_LIMIT = 4 << 30
BATCH = 1 << 20  # bytes of an upload to gather before writing them
DAT_LIMIT = 128 << 20
STALE = 3600  # seconds a temporary file must sit unchanged to count as left behind
UPLOAD, IMPORT, FILING = ".upload-", ".import-", ".retroharbor-filing-"
# What storage answers when it cannot do something at all.
UNSUPPORTED = {
    errno.EPERM,
    errno.EINVAL,
    errno.ENOSYS,
    errno.ENOTSUP,
    errno.EOPNOTSUPP,
    errno.EMLINK,
}
# A rename that fails when the new name is taken, and its flag for that.
RENAMES = {"linux": ("renameat2", 1), "darwin": ("renameatx_np", 4)}
FOLDER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

# Folder names a system may use, most common first.
GENESIS = ["genesis", "megadrive"]
EXTENSIONS: dict[str, list[str]] = {
    "nes": ["nes"],
    "sfc": ["snes"],
    "smc": ["snes"],
    "gb": ["gb"],
    "gbc": ["gbc"],
    "gba": ["gba"],
    "nds": ["nds"],
    "n64": ["n64"],
    "z64": ["n64"],
    "v64": ["n64"],
    "md": GENESIS,
    "gen": GENESIS,
    "gg": ["gamegear"],
    "sms": ["sms", "mastersystem"],
    "pce": ["pcengine"],
    "smd": GENESIS,
    "32x": ["sega32x", "sega32"],
    "sg": ["sg1000"],
    "unf": ["nes"],
    "unif": ["nes"],
    "fds": ["fds"],
    "ndd": ["n64dd"],
    "vb": ["virtualboy"],
    "min": ["pokemini"],
    "3ds": ["3ds"],
    "sgx": ["supergrafx"],
    "ngp": ["ngp", "neo-geo-pocket"],
    "ngc": ["ngpc", "neo-geo-pocket-color"],
    "ws": ["wswan", "wonderswan"],
    "wsc": ["wswanc", "wonderswan-color"],
    "a26": ["atari2600"],
    "a52": ["atari5200"],
    "a78": ["atari7800"],
    "lnx": ["lynx"],
    "j64": ["jaguar"],
    "col": ["colecovision"],
    "int": ["intellivision"],
}
# Names in No-Intro and Redump DAT headers, for DATs not named after a folder.
HEADERS: dict[str, list[str]] = {
    "nintendo - nintendo entertainment system": ["nes"],
    "nintendo - super nintendo entertainment system": ["snes"],
    "nintendo - game boy": ["gb"],
    "nintendo - game boy color": ["gbc"],
    "nintendo - game boy advance": ["gba"],
    "nintendo - nintendo ds": ["nds"],
    "nintendo - nintendo 64": ["n64"],
    "sega - mega drive - genesis": GENESIS,
    "sega - game gear": ["gamegear"],
    "sega - master system - mark iii": ["sms", "mastersystem"],
    "nec - pc engine - turbografx-16": ["pcengine"],
    "sony - playstation": ["psx"],
    "sony - playstation portable": ["psp"],
    "sega - dreamcast": ["dreamcast", "dc"],
}


def folders(root: Path) -> list[str]:
    try:
        return sorted(
            e.name
            for e in os.scandir(root)
            if FOLDER.match(e.name) and e.is_dir(follow_symlinks=False)
        )
    except OSError:
        return []


def pick(options: list[str], existing: list[str]) -> str:
    return next((o for o in options if o in existing), options[0])


class Dats:
    """Checksums of verified dumps from DAT files, rebuilt when the files change."""

    def __init__(self) -> None:
        self.stamp: tuple[Any, ...] = ()
        self.roms: dict[str, tuple[str, str]] = {}
        self.counts: dict[str, int] = {}

    def load(self, root: Path) -> None:
        base = root / ".retroharbor" / "dats"
        try:
            entries = sorted(
                (e.name, e.stat(follow_symlinks=False))
                for e in os.scandir(base)
                if e.name.lower().endswith(".dat") and e.is_file(follow_symlinks=False)
            )
        except OSError:
            entries = []
        stamp = tuple((n, s.st_size, s.st_mtime_ns) for n, s in entries)
        if stamp == self.stamp:
            return
        existing = folders(root)
        self.roms, self.counts = {}, {}
        for name, info in entries:
            if info.st_size > DAT_LIMIT:
                log.warning("Skipping DAT %s: larger than 128 MiB", name)
                continue
            try:
                self.read(base / name, Path(name).stem.lower(), existing)
            except OSError, ET.ParseError:
                log.warning("Skipping unreadable DAT %s", name)
        self.stamp = stamp

    def read(self, path: Path, stem: str, existing: list[str]) -> None:
        system = stem if FOLDER.match(stem) else ""
        game = ""
        for event, el in ET.iterparse(path, events=("start", "end")):
            if event == "start" and el.tag in ("game", "machine"):
                game = el.get("name", "")
            elif event == "end" and el.tag == "name" and not system:
                header = re.sub(r"\s*\(.*\)$", "", (el.text or "").strip()).lower()
                if header in HEADERS:
                    system = pick(HEADERS[header], existing)
            elif event == "end" and el.tag == "rom" and system:
                for key in ("sha1", "md5"):
                    if value := (el.get(key) or "").lower():
                        self.roms[value] = (system, el.get("name") or game)
                self.counts[system] = self.counts.get(system, 0) + 1
                el.clear()
            elif event == "end" and el.tag in ("game", "machine"):
                el.clear()


def opendir(parent: int, name: str, create: bool = False) -> int:
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
        # Share the parent's access, so people who can add games to the library
        # can also use the folders RetroHarbor makes in it. Folders made by
        # earlier versions are widened too; others' folders are left alone.
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        want = stat.S_IMODE(info.st_mode) | mode(parent)
        if (
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.geteuid()
            and want != stat.S_IMODE(info.st_mode)
        ):
            os.chmod(name, want, dir_fd=parent, follow_symlinks=False)
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def mode(folder: int, file: bool = False) -> int:
    """Permissions for something new in a folder: the folder's own, without
    execute bits for files."""
    bits = stat.S_IMODE(os.fstat(folder).st_mode) & 0o777
    return bits & 0o666 if file else bits


def clean(name: str) -> str:
    """A safe file name, or empty."""
    name = name.strip()
    if (
        not name
        or len(name.encode()) > 200
        or name.startswith(".")
        or "/" in name
        or "\\" in name
        or any(ord(ch) < 32 for ch in name)
    ):
        return ""
    return name


def shown(name: str) -> str:
    """A file name as text, even if its bytes are not."""
    return os.fsencode(name).decode(errors="replace")


class Unmovable(OSError):
    """The storage cannot move a file without risking one that is there."""


working: set[str] = set()  # temporary files this server is using


def create(folder: int, kind: str) -> tuple[str, int]:
    """A new hidden file, open for writing. It must be dropped afterwards."""
    temp = kind + secrets.token_hex(8)
    working.add(temp)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        out = os.open(temp, flags, 0o600, dir_fd=folder)
    except BaseException:
        working.discard(temp)
        raise
    try:
        os.fchmod(out, mode(folder, file=True))
    except BaseException:
        os.close(out)
        drop(folder, temp)
        raise
    return temp, out


def drop(folder: int, temp: str) -> None:
    """Remove a temporary name, whether or not the file got its final one."""
    try:
        os.unlink(temp, dir_fd=folder)
    except FileNotFoundError:
        pass
    except OSError as exc:  # sweep() tries again later
        log.warning("Could not remove temporary file %s: %s", temp, exc)
    finally:
        working.discard(temp)


def place(folder: int, temp: str, name: str) -> None:
    """Give a finished temporary file its name in one step. Raises
    FileExistsError if the name is taken, and never replaces that file."""
    try:
        os.link(temp, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    except OSError as exc:
        if exc.errno not in UNSUPPORTED:
            raise
        rename(folder, temp, name)  # some network storage has no hard links


def rename(folder: int, temp: str, name: str) -> None:
    """Rename a file only if the new name is free, or fail."""
    call, flag = RENAMES.get(sys.platform, ("", 0))
    function = getattr(ctypes.CDLL(None, use_errno=True), call, None) if call else None
    code = errno.ENOSYS
    if function:
        function.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        if not function(folder, os.fsencode(temp), folder, os.fsencode(name), flag):
            return
        code = ctypes.get_errno()
    if code in UNSUPPORTED:
        raise Unmovable(code, os.strerror(code), name)
    raise OSError(code, os.strerror(code), name)


def sweep(folder: int, *kinds: str) -> None:
    """Remove temporary files that a crash left behind. Another server may share
    the library, so recently changed ones are left alone too."""
    ours = re.compile(f"(?:{'|'.join(map(re.escape, kinds))})[0-9a-f]{{16}}")
    for name in os.listdir(folder):
        if not ours.fullmatch(name) or name in working:
            continue
        try:
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime > STALE:
                os.unlink(name, dir_fd=folder)
                log.info("Removed temporary file %s left by an interruption", name)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("Could not remove temporary file %s: %s", name, exc)


class Trouble(Exception):
    """Why a file cannot be filed for now, in words for the owner."""


class Changed(Exception):
    """The file is not the one that was checked."""


def advice(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "Check its permissions."
    return "Check the storage it’s on."


def blocked(exc: OSError, system: str) -> str:
    """Why a system folder did not take a game."""
    if isinstance(exc, Unmovable):
        return "The library’s storage can’t add a file without risking one already there. Move this game into the library yourself."
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return "The library’s storage is full. Free some space."
    if exc.errno in (errno.ELOOP, errno.ENOTDIR):
        return f"{system} in your library is a link or a file, not a folder."
    return f"RetroHarbor can’t write to {system} in your library. {advice(exc)}"


def contents(inbox: int, name: str) -> Iterator[bytes]:
    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        with os.fdopen(os.open(name, flags, dir_fd=inbox), "rb") as f:
            while chunk := f.read(1 << 20):
                yield chunk
    except FileNotFoundError:
        raise Changed from None
    except OSError as exc:
        raise Trouble(f"RetroHarbor can’t read this file. {advice(exc)}") from exc


def duplicate(out: dict[str, Any], path: str) -> dict[str, Any]:
    return dict(
        out,
        state="duplicate",
        target=path,
        detail=f"Already in your library as {path}.",
    )


class Inbox:
    def __init__(self, db: Engine, root: Path, lookups: igdb.Lookups) -> None:
        self.db, self.root, self.lookups = db, root, lookups
        self.dats = Dats()
        self.lock = Lock()
        self.wake = Event()
        self.uploaded: set[str] = set()
        self.unanswered: set[str] = set()
        self.lookup_due = -math.inf
        self.asked = Event()  # the owner wants a check
        self.checking = False  # and it has begun
        # Path in the library to stamp and hash, for one pass over the inbox.
        self.hashes: dict[str, tuple[str, str]] | None = None
        # The same for files the index doesn't know as they are now.
        self.read: dict[str, tuple[str, str]] = {}
        self.writable = False
        self.swept = -math.inf

    def worker(self, stop: Event, fill: Callable[[], None]) -> None:
        while not stop.is_set():
            waiting = False
            try:
                fill()
            except Exception:
                log.exception("Filling wanted games failed")
            try:
                waiting = self.process()
            except Exception:
                log.exception("Inbox check failed")
            try:
                wants.deliver(self.db)
            except Exception:
                log.exception("Sending wanted games failed")
            self.wake.wait(2 if waiting else 30)
            self.wake.clear()

    def open(self) -> tuple[int, int]:
        root = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            meta = opendir(root, ".retroharbor", create=True)
            try:
                return root, opendir(meta, "inbox", create=True)
            finally:
                os.close(meta)
        except OSError:
            os.close(root)
            raise

    def process(self) -> bool:
        """One pass over the inbox. True to come back soon, for a library scan or
        a lookup. Files that failed before wait until they are due, or until the
        owner asks for a check."""
        with self.lock:
            try:
                root, inbox = self.open()
            except OSError:
                self.writable = False
                self.asked.clear()
                return False
            try:
                self.writable = os.access(self.root, os.W_OK) and os.access(
                    ".", os.W_OK, dir_fd=inbox
                )
                if time.monotonic() - self.swept > STALE:
                    self.swept = time.monotonic()
                    self.tidy(root, inbox)
                self.dats.load(self.root)
                waiting = self.pass_(root, inbox)
            finally:
                self.checking = False
                os.close(inbox)
                os.close(root)
        return waiting or self.lookup()

    def tidy(self, root: int, inbox: int) -> None:
        """Remove what interrupted uploads and copies left behind."""
        try:
            sweep(inbox, UPLOAD, IMPORT)
        except OSError as exc:
            log.warning("Could not tidy the inbox: %s", exc)
        for system in folders(self.root):
            try:
                folder = opendir(root, system)
                try:
                    sweep(folder, FILING)
                finally:
                    os.close(folder)
            except OSError as exc:
                log.warning("Could not tidy %s: %s", system, exc)

    def pass_(self, root: int, inbox: int) -> bool:
        # Duplicates are found through the library index, so it must be current.
        with self.db.begin() as c:
            if c.exec_driver_sql(
                "select 1 from jobs where state in ('queued','running')"
            ).first():
                return True
            if not c.exec_driver_sql(
                "select 1 from jobs where state='complete'"
            ).first():
                c.exec_driver_sql("insert or ignore into jobs(state) values('queued')")
                return True
        if self.asked.is_set():
            self.checking = True  # first, so the check is never seen as over
            self.asked.clear()
        self.hashes = None
        names, filed = set(), False
        for entry in os.listdir(inbox):
            if entry.startswith("."):
                continue
            name, stamp, size, changed = shown(entry), "", 0, 0.0
            try:
                info = os.stat(entry, dir_fd=inbox, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                pass  # reading it will fail as well, and say why
            else:
                if not stat.S_ISREG(info.st_mode):
                    continue
                stamp = f"{info.st_ino}/{info.st_size}/{info.st_mtime_ns}"
                size, changed = info.st_size, info.st_mtime_ns / 1e9
            names.add(name)
            with self.db.connect() as c:
                row = c.exec_driver_sql(
                    "select * from inbox where name=?", (name,)
                ).first()
            known = row if row is not None and row.stamp == stamp else None
            due = (
                known and known.retry and (self.checking or known.retry <= time.time())
            )
            if known and known.state != "ready" and not due:
                if known.state != "duplicate" or self.kept(known):
                    continue
                # Its copy in the library is gone, so it is a new game again.
            # A file already checked and unchanged is complete; a new one may
            # still be arriving.
            fresh = time.time() - changed < SETTLE
            if fresh and not known and name not in self.uploaded:
                continue
            choice, accept = (known.choice, known.accept) if known else ("", 0)
            result = self.check(root, inbox, entry, size, choice, accept)
            if known and not result["sha"]:
                result["sha"] = known.sha  # what a wanted game is known by
            self.uploaded.discard(name)
            with self.db.begin() as c:
                c.exec_driver_sql(
                    """insert into inbox(name,stamp,size,sha,state,system,source,dump,target,detail,choice,accept,retry)
                    values(:name,:stamp,:size,:sha,:state,:system,:source,:dump,:target,:detail,:choice,:accept,:retry)
                    on conflict(name) do update set stamp=:stamp,size=:size,sha=:sha,state=:state,system=:system,
                    source=:source,dump=:dump,target=:target,detail=:detail,choice=:choice,accept=:accept,retry=:retry,
                    changed=case when stamp=:stamp and state=:state and detail=:detail then changed else unixepoch() end""",
                    dict(
                        result,
                        name=name,
                        stamp=stamp,
                        size=size,
                        choice=choice,
                        accept=accept,
                    ),
                )
                if result["state"] == "filed":
                    filed = True
                    c.exec_driver_sql(
                        "insert or ignore into jobs(state) values('queued')"
                    )
                    c.exec_driver_sql(
                        "insert into audit(event) values(?)",
                        (f"inbox filed {result['target']}",),
                    )
        with self.db.begin() as c:
            # A file the owner moved away is forgotten; filed ones stay a week.
            for row in c.exec_driver_sql("select id,name,state from inbox").all():
                if row.state != "filed" and row.name not in names:
                    c.exec_driver_sql("delete from inbox where id=?", (row.id,))
            c.exec_driver_sql(
                "delete from inbox where state='filed' and changed<unixepoch()-604800"
            )
        return filed  # check back soon for the scan and the IGDB lookup

    def check(
        self, root: int, inbox: int, name: str, size: int, choice: str, accept: int
    ) -> dict[str, Any]:
        """Look at one file, and file it if nothing stands in the way."""
        out: dict[str, Any] = dict(
            sha="", state="held", system="", source="", dump="", target="", detail=""
        )
        out["retry"] = 0
        try:
            return self.examine(out, root, inbox, name, size, choice, accept)
        except Changed:
            return dict(
                out,
                target="",
                state="ready",
                detail="The file changed while it was being filed. It will be checked again.",
            )
        except Trouble as exc:
            log.warning("Inbox file %s waits: %s", shown(name), exc)
            return dict(
                out,
                target="",
                detail=f"{exc} It will be tried again.",
                retry=int(time.time()) + RETRY,
            )

    def examine(
        self,
        out: dict[str, Any],
        root: int,
        inbox: int,
        name: str,
        size: int,
        choice: str,
        accept: int,
    ) -> dict[str, Any]:
        """What check() returns. What is found on the way is also kept in out."""
        if shown(name) != name:
            return dict(
                out,
                state="ignored",
                detail="Its name has characters RetroHarbor can’t read. Rename the file.",
            )
        suffix = Path(name).suffix.lower()
        if suffix in DESCRIPTORS | TRACKS:
            out["detail"] = (
                "Games made of several files can’t come through the inbox yet. Move them into the library yourself."
            )
            return out
        if suffix[1:] not in FORMATS:
            return dict(
                out, state="ignored", detail="Not a game file RetroHarbor can use."
            )
        sha256, sha1, md5 = hashlib.sha256(), hashlib.sha1(), hashlib.md5()
        for chunk in contents(inbox, name):
            for h in (sha256, sha1, md5):
                h.update(chunk)
        out["sha"] = sha256.hexdigest()
        existing = folders(self.root)
        with self.db.connect() as c:
            paths = c.exec_driver_sql(
                "select path from files where sha=? and present=1 order by path",
                (out["sha"],),
            ).scalars()
            listed = list(paths)
        for have in listed:
            # The index is as old as the last scan.
            try:
                there = self.holds(have, out["sha"])
            except OSError as exc:
                raise Trouble(
                    f"RetroHarbor can’t read {have} in your library to compare. {advice(exc)}"
                ) from exc
            if there:
                return duplicate(out, have)
        known = self.dats.roms.get(sha1.hexdigest()) or self.dats.roms.get(
            md5.hexdigest()
        )
        target = name
        options = EXTENSIONS.get(suffix[1:], [])
        if choice:
            out["system"], out["source"] = choice, "chosen"
        elif known:
            out["system"], out["source"] = known[0], "checksum"
        elif options:
            out["system"], out["source"] = pick(options, existing), "extension"
        if known:
            out["dump"] = "good"
            renamed = clean(Path(known[1]).name)
            if renamed and Path(renamed).suffix.lower() == suffix:
                target = renamed
        elif out["system"] in self.dats.counts:
            out["dump"] = "unknown"
        else:
            out["dump"] = "unchecked"
        if not out["system"]:
            out["detail"] = "Choose which system this game is for."
            return out
        if out["dump"] == "unknown" and not accept:
            out["detail"] = (
                "Not a known dump: it may be modified, a translation or a bad copy."
            )
            return out
        if copy := self.present(root, out["system"], size, out["sha"]):
            return duplicate(out, copy)
        out["target"] = f"{out['system']}/{target}"
        try:
            self.file(root, inbox, name, out["system"], target, out["sha"], size)
        except FileExistsError:
            return dict(
                out,
                target="",
                detail=f"Your library already has a different file named {out['system']}/{target}.",
            )
        except OSError as exc:
            raise Trouble(blocked(exc, out["system"])) from exc
        return dict(out, state="filed")

    def holds(self, path: str, sha: str) -> bool:
        """Whether this library file is there now with this content. It is read
        only if it is not as the index has it. Raises OSError when the storage
        gives no definite answer."""
        try:
            with open_regular(self.root.resolve(), path) as f:
                stamp = stamped(os.fstat(f.fileno()))
                known = self.read.get(path)
                if not known or known[0] != stamp:
                    with self.db.connect() as c:
                        row = c.exec_driver_sql(
                            "select stamp,sha from files where path=? and present=1",
                            (path,),
                        ).first()
                    known = (row.stamp, row.sha) if row else None
                if known and known[0] == stamp:
                    return known[1] == sha
                h = hashlib.sha256()
                while chunk := f.read(1 << 20):
                    h.update(chunk)
                if stamped(os.fstat(f.fileno())) != stamp:
                    return False  # still being written
                self.read[path] = (stamp, h.hexdigest())
                return h.hexdigest() == sha
        except OSError as exc:
            # Without a number it is a folder or another kind of file.
            if exc.errno in (None, errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                return False
            raise

    def kept(self, row: Any) -> bool:
        """Whether a duplicate's copy is still in the library, as far as known."""
        try:
            return self.holds(row.target, row.sha)
        except OSError:
            return False

    def present(self, root: int, system: str, size: int, sha: str) -> str:
        """A same-content file in the system folder. Files whose hash is known,
        from the index or this pass, are read again only if they changed."""
        if self.hashes is None:
            with self.db.connect() as c:
                self.hashes = {
                    r.path: (r.stamp, r.sha)
                    for r in c.exec_driver_sql(
                        "select path,stamp,sha from files where present=1"
                    )
                }
            for path, entry in self.read.items():
                self.hashes.setdefault(path, entry)
        try:
            folder = opendir(root, system)
        except OSError:
            return ""
        try:
            for name in os.listdir(folder):
                if name.startswith("."):  # not a game to the scanner either
                    continue
                try:
                    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                        continue
                    path, stamp = f"{system}/{name}", stamped(info)
                    known, found = self.hashes.get(path, ("", ""))
                    if known != stamp:
                        h = hashlib.sha256()
                        flags = os.O_RDONLY | os.O_NOFOLLOW
                        with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as f:
                            while chunk := f.read(1 << 20):
                                h.update(chunk)
                            after = stamped(os.fstat(f.fileno()))
                        found = h.hexdigest()
                        if after == stamp:
                            self.hashes[path] = self.read[path] = (stamp, found)
                except OSError:
                    continue
                if found == sha:
                    return f"{system}/{shown(name)}"
            return ""
        finally:
            os.close(folder)

    def file(
        self,
        root: int,
        inbox: int,
        name: str,
        system: str,
        target: str,
        sha: str,
        size: int,
    ) -> None:
        folder = opendir(root, system, create=True)
        try:
            try:  # place() decides, but this saves a pointless copy
                os.stat(target, dir_fd=folder, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), target)
            # Better not to fill the storage first and find out then. Some
            # network storage does not say how large it is.
            space = os.fstatvfs(folder)
            if space.f_blocks and size > space.f_bavail * space.f_frsize:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            temp, out = create(folder, FILING)
            h = hashlib.sha256()
            try:
                with os.fdopen(out, "wb") as dst:
                    for chunk in contents(inbox, name):
                        h.update(chunk)
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(out)
                if h.hexdigest() != sha:
                    raise Changed
                place(folder, temp, target)
            finally:
                drop(folder, temp)
            try:
                # The new name must survive a power cut before the original goes.
                try:
                    os.fsync(folder)
                except OSError as exc:
                    if exc.errno not in UNSUPPORTED:
                        raise
                os.unlink(name, dir_fd=inbox)
            except OSError as exc:  # the game is in the library all the same
                log.warning("Could not remove %s from the inbox: %s", name, exc)
        finally:
            os.close(folder)

    def unknown(self, c: Connection) -> bool:
        """Whether a filed game still has to be looked up. One that IGDB could
        not answer for waits until a lookup is due for another game, or the
        owner starts one."""
        waiting = c.exec_driver_sql(
            """select distinct f.game from inbox i join files f on f.sha=i.sha and f.present=1
            where i.state='filed' and f.game is not null and not exists(select 1 from igdb g where g.game=f.game)
            and not exists(select 1 from media m where m.game=f.game and m.kind='json' and m.name not like 'igdb.%')
            and not exists(select 1 from jobs where state in ('queued','running'))"""
        ).scalars()
        return not self.unanswered.issuperset(waiting)

    def lookup(self) -> bool:
        """Fetch IGDB details for filed games once the scan has added them, in
        the background. True while a filed game waits for a lookup, including
        one that was already running when the game was filed."""
        with self.db.connect() as c:
            found = igdb.credentials(c) if self.unknown(c) else None
        if not found or time.monotonic() < self.lookup_due:
            return False
        client = igdb.Client(*found)

        def work(stop: Event) -> None:
            # A lookup that ended since the check above may have settled it.
            with self.db.connect() as c:
                if not self.unknown(c):
                    return
            try:
                self.unanswered = set(igdb.match(self.db, client, stop))
            except InterruptedError:
                raise
            except Exception:
                log.exception("IGDB lookup for inbox games failed")
                self.lookup_due = time.monotonic() + OUTAGE

        self.lookups.start(work)
        return True


def items(c: Connection) -> list[dict[str, Any]]:
    rows = c.exec_driver_sql(
        """select i.*,f.game,g.title,(select state from igdb where game=f.game) igdb,
        exists(select 1 from media m where m.game=f.game and m.kind='json' and m.name not like 'igdb.%') sidecar
        from inbox i left join files f on f.sha=i.sha and f.present=1 and i.state='filed'
        left join games g on g.id=f.game group by i.id order by i.changed desc,i.id desc limit 200"""
    ).all()
    return [
        {
            "id": r.id,
            "name": r.name,
            "size": r.size,
            "state": r.state,
            "system": r.system,
            "source": r.source,
            "dump": r.dump,
            "target": r.target,
            "detail": r.detail,
            "game": r.game,
            "title": r.title,
            "details": "sidecar" if r.sidecar else (r.igdb or ""),
            "changed": r.changed,
        }
        for r in rows
    ]


class Incoming:
    """An upload on its way into the inbox, under a temporary name. Every method
    can wait for slow storage, so none may run on the event loop."""

    def __init__(self, base: Path) -> None:
        self.folder = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            self.temp, fd = create(self.folder, UPLOAD)
        except OSError:
            os.close(self.folder)
            raise
        self.out = os.fdopen(fd, "wb")

    def write(self, data: bytes | bytearray) -> None:
        self.out.write(data)

    def keep(self, name: str) -> None:
        self.out.close()
        try:
            place(self.folder, self.temp, name)
        except FileExistsError:
            raise HTTPException(
                409, "The inbox already has a file with that name."
            ) from None
        except Unmovable:
            raise HTTPException(
                409,
                "The library’s storage can’t take uploads safely. Copy the file into the library yourself.",
            ) from None

    def close(self) -> None:
        """Finish, and drop the temporary name."""
        # A failed write was reported already, and would fail here once more.
        with contextlib.suppress(OSError):
            self.out.close()
        try:
            drop(self.folder, self.temp)
        finally:
            os.close(self.folder)


class Decision(BaseModel):
    action: Literal["add", "remove"]
    system: str | None = Field(default=None, pattern=FOLDER.pattern)


def register(
    admin: APIRouter, db: Engine, root: Path, box: Inbox, stock: "Archive"
) -> None:
    @admin.get("/inbox")
    def status() -> dict[str, Any]:
        stock.load()
        with db.connect() as c:
            listed = items(c)
            configured = igdb.credentials(c) is not None
        return {
            "writable": box.writable,
            # In this order, because a check that begins moves from one to the other.
            "checking": box.asked.is_set() or box.checking,
            "igdb": configured,
            "folders": folders(root),
            "dats": [
                {"system": k, "games": v} for k, v in sorted(box.dats.counts.items())
            ],
            "archive": {
                "systems": [
                    {"system": k, "games": v} for k, v in sorted(stock.counts.items())
                ],
                "unknown": stock.unknown,
            },
            "items": listed,
        }

    @admin.post("/inbox/check")
    def check() -> dict[str, Any]:
        """The worker does the checking, which can take long on slow storage."""
        box.asked.set()
        box.wake.set()
        return status()

    @admin.post("/inbox/upload", status_code=201)
    async def upload(req: Request, name: str) -> dict[str, str]:
        final = clean(name)
        if not final:
            raise HTTPException(400, "Use a plain file name.")
        if not box.writable:
            raise HTTPException(409, "The library is read-only.")
        base = root / ".retroharbor" / "inbox"
        incoming = await run_in_threadpool(Incoming, base)
        try:
            size, batch = 0, bytearray()
            async for chunk in req.stream():
                size += len(chunk)
                if size > UPLOAD_LIMIT:
                    raise HTTPException(413, "Files over 4 GB can’t be uploaded.")
                batch += chunk
                if len(batch) >= BATCH:
                    await run_in_threadpool(incoming.write, batch)
                    batch = bytearray()
            await run_in_threadpool(incoming.write, batch)
            await run_in_threadpool(incoming.keep, final)
        finally:
            # Also when the sender gives up, which cancels this request.
            with CancelScope(shield=True):
                await run_in_threadpool(incoming.close)
        box.uploaded.add(final)
        box.wake.set()
        return {"name": final}

    @admin.post("/inbox/{key}")
    def decide(key: int, form: Decision) -> dict[str, bool]:
        with box.lock, db.begin() as c:
            row = c.exec_driver_sql("select * from inbox where id=?", (key,)).first()
            if not row or row.state == "filed":
                raise HTTPException(404, "That file is no longer waiting.")
            if form.action == "remove":
                if row.state == "duplicate":
                    # This may be the only copy left, whatever the last check said.
                    try:
                        there = box.holds(row.target, row.sha)
                    except OSError as exc:
                        raise HTTPException(
                            409,
                            f"RetroHarbor can’t read the copy in your library, so this file stays. {advice(exc)}",
                        ) from None
                    if not there:
                        box.wake.set()
                        raise HTTPException(
                            409,
                            "The copy in your library is gone, so this file stays. It will be checked again.",
                        )
                fd = os.open(
                    root / ".retroharbor" / "inbox",
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                )
                try:
                    info = os.stat(row.name, dir_fd=fd, follow_symlinks=False)
                    if f"{info.st_ino}/{info.st_size}/{info.st_mtime_ns}" != row.stamp:
                        raise HTTPException(
                            409, "The file changed. Check the inbox again."
                        )
                    os.unlink(row.name, dir_fd=fd)
                except FileNotFoundError:
                    pass
                finally:
                    os.close(fd)
                c.exec_driver_sql("delete from inbox where id=?", (key,))
                c.exec_driver_sql(
                    "insert into audit(event) values(?)", (f"inbox removed {row.name}",)
                )
            else:
                c.exec_driver_sql(
                    "update inbox set state='ready',choice=coalesce(?,choice),accept=1 where id=?",
                    (form.system, key),
                )
        box.wake.set()
        return {"ok": True}
