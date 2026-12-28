import errno
import hashlib
import json
import logging
import os
import re
import stat
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import IO, Any

from sqlalchemy import Connection, Engine

from . import assets, audit, devices
from .discs import DESCRIPTORS, TRACKS, InvalidDisc, identities, references, track

log = logging.getLogger(__name__)
# Formats that are a whole game in one file, from KNULLI's system list
# (decision 047 has the source and what is left out).
FORMATS = set(
    """
    zip 7z squashfs chd iso
    nes unf unif fds sfc smc fig swc gd3 gd7 dx2 bsx bs n64 z64 v64 ndd
    gb gbc gba gb2 gbc2 nds 3ds 3dsx cxi vb min mgw
    gcm gcz ciso rvz wbfs wad
    md gen smd sg sms gg 32x cdi
    pbp cso cbn nrg
    pce sgx ngp ngc ws wsc
    a26 a52 a78 lnx lyx bll j64 jag atr atx xfd xex cas car cdm
    col int vec gam chf sv tgc vms uze v32
    d64 d71 d81 g64 nib t64 tap prg crt
    adf adz dms ipf lha hdf uae
    st msa stx dim dsk cdt sna cpr rom mx1 mx2 openmsx
    tzx z80 rzx scl trd mgt sad sbt
    d88 88d u88 d98 98d d77 t77 hdm 2hd xdf dup fdi fdd hdi thd nhd hdd hdn
    dx1 2d tfd cmt fd sap k7 m5 m7
    do po woz edd hdv 2mg ssd dsd uef csw adl adm ads apd jfd ccc rpk vz
    p8 tic wasm nx jar swf hex dosz solarus pyxapp
    """.split()
)
# Files that commonly sit beside games and would only be noise in a scan result.
BESIDE = set(
    """
    json xml txt nfo pdf htm html url ini cfg log bak db
    png jpg jpeg gif webp bmp svg mp4 mkv avi webm mp3 ogg
    srm sav rtc eep sra fla mpk dsv auto ips bps ups xdelta cht
    md5 sha1 sha256 sfv
    """.split()
)
EXTENSION = re.compile(r"\.[a-z0-9][a-z0-9_+-]{0,11}")
KINDS = 20  # unsupported extensions kept by name; the total counts them all
LISTED = 100  # skipped files kept by name; the total counts them all
RETRY = 5  # seconds to wait after the scan worker itself hits an error


Item = tuple[str, int, str, str]  # platform, size, stamp and hash
Skipped = list[tuple[Path | str, str]]  # path and reason


class Changed(Exception):
    pass


def fail(error: OSError) -> None:
    raise error


def shown(text: Path | str) -> str:
    """Bytes in a name that aren't UTF-8 are written like \\xff, because neither
    SQLite nor JSON takes them."""
    raw = str(text).encode("utf-8", "surrogateescape")
    return raw.decode("utf-8", "backslashreplace")


def extension(name: str) -> str | None:
    """The lowercase extension to report for a file that is not a known format,
    empty if there is no plain one, or None if the file is not worth reporting.
    Text after a dot can be anything, such as the end of a title."""
    suffix = Path(name).suffix.lower()
    if suffix[1:] in BESIDE or re.fullmatch(r"\.state\d*", suffix):
        return None
    return suffix if EXTENSION.fullmatch(suffix) else ""


def summary(skipped: Skipped, unsupported: Counter[str]) -> str:
    files = sorted((shown(path), shown(reason)) for path, reason in skipped)
    return json.dumps(
        {
            "total": len(files),
            "files": [
                {"path": path[-300:], "reason": reason[:300]}
                for path, reason in files[:LISTED]
            ],
            "unsupported": {
                "total": unsupported.total(),
                "extensions": [
                    {"extension": kind, "count": count}
                    for kind, count in sorted(
                        unsupported.items(), key=lambda e: (-e[1], e[0])
                    )[:KINDS]
                ],
            },
        }
    )


def sidecars(
    db: Engine,
    provider: assets.Provider,
    games: dict[Path, str],
    out: IO[bytes],
    skipped: Skipped,
    stop: Event,
) -> dict[tuple[str, str], tuple[str, int, int]]:
    """Read the owner's details and covers before the scan's transaction, since
    the library can be slow storage. Returns new ones by game and kind, as
    their hash and place in `out`."""
    with db.connect() as c:
        stored = {
            (r.game, r.kind): r.sha
            for r in c.exec_driver_sql(
                "select game,kind,sha from media where name not like 'igdb.%'"
            )
        }
    found: dict[tuple[str, str], tuple[str, int, int] | None] = {}
    for path, game in sorted(games.items()):
        if stop.is_set():
            raise InterruptedError
        for kind, body in provider.load(path).items():
            if isinstance(body, assets.Unusable):
                skipped.append((body.path, body.reason))
                if (game, kind) in stored:
                    found[game, kind] = None  # keep the last good one
                continue
            sha = hashlib.sha256(body).hexdigest()
            # Copies of a game share its details: the last path wins.
            found[game, kind] = None
            if stored.get((game, kind)) != sha:
                found[game, kind] = (sha, out.tell(), len(body))
                out.write(body)
    return {k: v for k, v in found.items() if v}


def stamped(info: os.stat_result) -> str:
    """What the index keeps to tell whether a file changed."""
    return f"{info.st_dev}/{info.st_ino}/{info.st_size}/{info.st_mtime_ns}/{info.st_ctime_ns}"


def index(name: str, fd: int, old: Any, stop: Event) -> tuple[int, str, str, bytes]:
    """The size, stamp and hash of a file, and its text if it lists others."""
    with os.fdopen(
        os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb"
    ) as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise Changed
        stamp = stamped(info)
        text = b""
        if Path(name).suffix.lower() in DESCRIPTORS:
            text = f.read(131073)
            f.seek(0)
        if old and old.stamp == stamp:
            return info.st_size, stamp, old.sha, text
        h = hashlib.sha256()
        while chunk := f.read(1048576):
            if stop.is_set():
                raise InterruptedError
            h.update(chunk)
        after = os.fstat(f.fileno())
        if (info.st_mtime_ns, info.st_ctime_ns) != (
            after.st_mtime_ns,
            after.st_ctime_ns,
        ):
            raise Changed
        return info.st_size, stamp, h.hexdigest(), text


def scan(db: Engine, root: Path, mapping: dict[str, str], stop: Event) -> None:
    """Problems with one file skip it, and whatever the library already had for
    it stays. Problems with the storage fail the scan and change nothing."""
    with db.connect() as c:
        cache = {Path(r.path): r for r in c.exec_driver_sql("select * from files")}
        parts: dict[Path, list[Path]] = {}
        for r in c.exec_driver_sql("select root,path from components"):
            parts.setdefault(Path(r.root), []).append(Path(r.path))
    known = {path: r for path, r in cache.items() if r.present}
    items: dict[Path, Item] = {}
    links: dict[Path, list[Path]] = {}
    broken: dict[Path, list[str]] = {}  # descriptors, and the files they name
    skipped: Skipped = []
    unsupported: Counter[str] = Counter()
    read = 0

    def platform(path: Path) -> str:
        system = path.parts[0] if len(path.parts) > 1 else "Other"
        return mapping.get(system, system.upper())

    def restore(path: Path) -> None:
        r = known[path]
        items[path] = (platform(path), r.size, r.stamp, r.sha)

    def freeze(path: Path) -> None:
        """Keep a set that is already in the library exactly as it was."""
        if path not in known:
            return
        children = [p for p in parts.get(path, []) if p in known]
        # The stored list has no order, which a valid descriptor still knows.
        same = path in links and items[path][3] == known[path].sha
        if children and not same:
            links[path] = children
        restore(path)
        for child in children:
            freeze(child)

    for folder, _dirs, names, fd in os.fwalk(root, follow_symlinks=False, onerror=fail):
        _dirs[:] = [d for d in _dirs if not d.startswith(".")]
        for name in names:
            if stop.is_set():
                raise InterruptedError
            path = Path(folder, name).relative_to(root)
            suffix = path.suffix.lower()
            if name.startswith("."):
                continue
            if suffix[1:] not in FORMATS and suffix not in DESCRIPTORS | TRACKS:
                kind = extension(name)
                if kind is not None:
                    unsupported[kind] += 1
                continue
            try:
                if not stat.S_ISREG(
                    os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
                ):
                    continue
                if shown(path) != str(path):
                    skipped.append(
                        (path, "Its name or folder is not UTF-8. Rename it.")
                    )
                    continue
                if chr(92) in str(path):
                    skipped.append(
                        (path, "Its name or folder has a backslash. Rename it.")
                    )
                    continue
                size, stamp, sha, text = index(name, fd, cache.get(path), stop)
            except InterruptedError:
                raise
            except (OSError, Changed) as e:
                gone = isinstance(e, Changed) or e.errno == errno.ENOENT
                if not gone and isinstance(e, OSError):
                    if e.errno not in assets.FILE_ERRORS:
                        e.filename = str(path)
                        raise
                skipped.append(
                    (
                        path,
                        "It changed during the scan. Scan again."
                        if gone
                        else "It can't be read. Check permissions.",
                    )
                )
                if suffix in DESCRIPTORS:
                    broken[path] = []
                elif path in known:
                    restore(path)
                continue
            read += 1
            items[path] = (platform(path), size, stamp, sha)
            if suffix in DESCRIPTORS:
                try:
                    links[path] = references(path, text)
                except InvalidDisc as e:
                    skipped.append((path, str(e)))
                    broken[path] = e.names
    # Playlists can name CUE and GDI sheets, so sheets are checked first.
    for path in sorted(links, key=lambda p: p.suffix.lower()):
        lost = next((r for r in links[path] if r not in items or r in broken), None)
        if lost:
            missing = lost.relative_to(path.parent)
            skipped.append((path, f"{missing} is missing or can't be used."))
            broken[path] = [str(r.relative_to(path.parent)) for r in links.pop(path)]
    for path in broken:
        items.pop(path, None)
    for path in broken:
        freeze(path)
    roots = identities({p: item[3] for p, item in items.items()}, links)
    named = held(broken)
    present = {r.game for r in known.values() if r.game}
    used = {part for refs in links.values() for part in refs}
    for path in items:
        if track(path) and path not in used and not named(path):
            unsupported[path.suffix.lower()] += 1
    games = {}
    for path, content in roots.items():
        if path in broken:
            if known[path].game:
                games[path] = known[path].game
            continue
        key = hashlib.sha256((items[path][0] + chr(0) + content).encode()).hexdigest()
        # The discs of a broken playlist are not games of their own, unless
        # the library already had them as games.
        if key in present or not named(path):
            games[path] = key
    if cache and not (read and games):
        raise OSError
    try:
        bios = assets.firmware(root)
    except assets.Unusable as e:
        skipped.append((e.path, e.reason))
        bios = None  # keep the last good list
    # New covers can add up to more than fits in memory.
    data = str(Path(db.url.database or "").parent)
    with tempfile.SpooledTemporaryFile(max_size=64 << 20, dir=data) as bodies:
        media = sidecars(db, assets.Local(root), games, bodies, skipped, stop)
        save(db, items, links, games, bios, media, bodies, skipped, unsupported)


def held(broken: dict[Path, list[str]]) -> Callable[[Path], bool]:
    """Whether a broken descriptor seems to name a file. Its paths may be wrong,
    so a file beside it also counts by name alone, in any case."""
    paths = set()
    for path, names in broken.items():
        for name in names:
            paths.add(str(path.parent / name).casefold())
            paths.add(str(path.parent / Path(name).name).casefold())
    return lambda path: path.suffix.lower() != ".m3u" and str(path).casefold() in paths


def save(
    db: Engine,
    items: dict[Path, Item],
    links: dict[Path, list[Path]],
    games: dict[Path, str],
    bios: list[tuple[str, str, str, str]] | None,
    media: dict[tuple[str, str], tuple[str, int, int]],
    bodies: IO[bytes],
    skipped: Skipped,
    unsupported: Counter[str],
) -> None:
    """Publish a finished scan at once. It must not read from the library,
    because nothing else can write to the database meanwhile."""
    missed = len(skipped) + unsupported.total()
    with db.begin() as c:
        if bios is not None:
            c.exec_driver_sql("delete from firmware")
        for entry in bios or []:
            c.exec_driver_sql("insert into firmware values(?,?,?,?)", entry)
        c.exec_driver_sql("update files set present=0")
        c.exec_driver_sql("delete from components")
        for parent, children in links.items():
            for child in set(children):
                c.exec_driver_sql(
                    "insert into components values(?,?)", (str(parent), str(child))
                )
        for path, (platform, size, stamp, sha) in sorted(items.items()):
            key = games.get(path)
            if key:
                c.exec_driver_sql(
                    "insert or ignore into games values (?,?,?)",
                    (key, path.stem, platform),
                )
            c.exec_driver_sql(
                "insert or replace into files values (?,?,?,?,?,1)",
                (str(path), key, size, stamp, sha),
            )
        for (game, kind), (sha, start, length) in media.items():
            bodies.seek(start)
            c.exec_driver_sql(
                "insert or replace into media values(?,?,?,?,?)",
                (game, kind, "game." + kind, sha, bodies.read(length)),
            )
        c.exec_driver_sql(
            "update jobs set state='complete',message=?,skipped=? where state='running'",
            (
                f"{len(items)} files indexed"
                + (f", {missed} skipped" if missed else ""),
                summary(skipped, unsupported),
            ),
        )


def recover(c: Connection) -> None:
    c.exec_driver_sql(
        "update jobs set state=case when attempts>=3 then 'failed' else 'queued' end,message='Scan interrupted. Check storage and rescan.' where state='running'"
    )


def worker(db: Engine, root: Path, mapping: dict[str, str], stop: Event) -> None:
    pause, due = 0.25, 0.0
    while not stop.wait(pause):
        pause = 0.25
        try:
            if claim(db):
                run(db, root, mapping, stop)
            if time.monotonic() >= due:
                audit.trim(db)
                due = time.monotonic() + 86400
        except Exception:
            # Such as a busy database or a full disk. The job stays for later.
            log.exception("The library scan or the daily clean-up could not finish")
            pause = RETRY


def claim(db: Engine) -> bool:
    """Take the waiting job. One still marked running was cut short by an error,
    because only this worker runs them."""
    with db.begin() as c:
        state = c.exec_driver_sql(
            "select state from jobs where state in ('queued','running')"
        ).scalar()
        if state == "running":
            recover(c)
        return bool(
            state
            and c.exec_driver_sql(
                "update jobs set state='running',attempts=attempts+1,message='' where state='queued'"
            ).rowcount
        )


def run(db: Engine, root: Path, mapping: dict[str, str], stop: Event) -> None:
    try:
        scan(db, root, mapping, stop)
        update_handhelds(db)
    except InterruptedError:
        if not stop.is_set():
            mark_failed(db)
    except OSError as exc:
        name = Path(exc.filename).name if exc.filename else "Library"
        mark_failed(
            db, f"{name}: check mount, permissions and file stability, then retry."
        )
    except Exception:
        log.exception("The library scan failed")
        mark_failed(db)


def update_handhelds(db: Engine) -> None:
    """Separate from the scan, which is already complete and must stay so."""
    try:
        devices.refresh(db)
    except Exception:
        log.exception("Syncing handhelds after a scan failed")


def mark_failed(
    db: Engine, message: str = "Scan failed. Check storage and rescan."
) -> None:
    with db.begin() as c:
        c.exec_driver_sql(
            "update jobs set state='failed',message=? where state='running'",
            (message.encode("utf8", "replace").decode()[:800],),
        )
