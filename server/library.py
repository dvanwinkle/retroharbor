import hashlib
import logging
import os
import stat
import tempfile
from pathlib import Path
from threading import Event
from typing import IO

from sqlalchemy import Connection, Engine

from . import assets, devices
from .discs import DESCRIPTORS, TRACKS, InvalidDisc, identities, references

log = logging.getLogger(__name__)
FORMATS = set(
    [
        "nes",
        "sfc",
        "smc",
        "gb",
        "gbc",
        "gba",
        "nds",
        "n64",
        "z64",
        "v64",
        "md",
        "gen",
        "gg",
        "sms",
        "chd",
        "iso",
        "zip",
        "7z",
        "pce",
    ]
)
RETRY = 5  # seconds to wait after the scan worker itself hits an error


def fail(error: OSError) -> None:
    raise error


def sidecars(
    db: Engine,
    provider: assets.Provider,
    games: dict[Path, str],
    out: IO[bytes],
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
            sha = hashlib.sha256(body).hexdigest()
            # Copies of a game share its details: the last path wins.
            found[game, kind] = None
            if stored.get((game, kind)) != sha:
                found[game, kind] = (sha, out.tell(), len(body))
                out.write(body)
    return {k: v for k, v in found.items() if v}


def scan(db: Engine, root: Path, mapping: dict[str, str], stop: Event) -> None:
    with db.connect() as c:
        cache = {r.path: r for r in c.exec_driver_sql("select * from files")}
    items = {}
    links = {}
    for folder, _dirs, names, fd in os.fwalk(root, follow_symlinks=False, onerror=fail):
        _dirs[:] = [d for d in _dirs if not d.startswith(".")]
        for name in names:
            if stop.is_set():
                raise InterruptedError
            path = Path(folder, name).relative_to(root)
            suffix = path.suffix.lower()
            if name.startswith(".") or (
                suffix[1:] not in FORMATS and suffix not in DESCRIPTORS | TRACKS
            ):
                continue
            if not stat.S_ISREG(
                os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            ):
                continue
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd),
                "rb",
            ) as f:
                info = os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise OSError
                stamp = f"{info.st_dev}/{info.st_ino}/{info.st_size}/{info.st_mtime_ns}/{info.st_ctime_ns}"
                if suffix in DESCRIPTORS:
                    try:
                        links[path] = references(path, f.read(131073))
                    except InvalidDisc as e:
                        raise InvalidDisc(
                            f"{path}: use UTF-8 and relative, non-nested playlist paths. Check descriptor size and format."
                        ) from e
                    f.seek(0)
                old = cache.get(str(path))
                if old and old.stamp == stamp:
                    sha = old.sha
                else:
                    h = hashlib.sha256()
                    while chunk := f.read(1048576):
                        if stop.is_set():
                            raise InterruptedError
                        h.update(chunk)
                    sha = h.hexdigest()
                    after = os.fstat(f.fileno())
                    if (info.st_mtime_ns, info.st_ctime_ns) != (
                        after.st_mtime_ns,
                        after.st_ctime_ns,
                    ):
                        raise OSError
            system = path.parts[0] if len(path.parts) > 1 else "Other"
            platform = mapping.get(system, system.upper())
            items[path] = (platform, info.st_size, stamp, sha)
    for descriptor, refs in links.items():
        for ref in refs:
            if ref not in items:
                raise InvalidDisc(
                    f"{descriptor}: restore missing or unsupported file {ref} and rescan."
                )
    roots = identities({p: item[3] for p, item in items.items()}, links)
    bios = assets.firmware(root)
    if not roots and cache:
        raise OSError
    games = {
        path: hashlib.sha256((items[path][0] + chr(0) + content).encode()).hexdigest()
        for path, content in roots.items()
    }
    # New covers can add up to more than fits in memory.
    data = str(Path(db.url.database or "").parent)
    with tempfile.SpooledTemporaryFile(max_size=64 << 20, dir=data) as bodies:
        media = sidecars(db, assets.Local(root), games, bodies, stop)
        save(db, items, links, games, bios, media, bodies)


def save(
    db: Engine,
    items: dict[Path, tuple[str, int, str, str]],
    links: dict[Path, list[Path]],
    games: dict[Path, str],
    bios: list[tuple[str, str, str, str]],
    media: dict[tuple[str, str], tuple[str, int, int]],
    bodies: IO[bytes],
) -> None:
    """Publish a finished scan at once. It must not read from the library,
    because nothing else can write to the database meanwhile."""
    with db.begin() as c:
        c.exec_driver_sql("delete from firmware")
        for entry in bios:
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
            "update jobs set state='complete',message=? where state='running'",
            (f"{len(items)} files indexed",),
        )


def recover(c: Connection) -> None:
    c.exec_driver_sql(
        "update jobs set state=case when attempts>=3 then 'failed' else 'queued' end,message='Scan interrupted. Check storage and rescan.' where state='running'"
    )


def worker(db: Engine, root: Path, mapping: dict[str, str], stop: Event) -> None:
    pause = 0.25
    while not stop.wait(pause):
        pause = 0.25
        try:
            if claim(db):
                run(db, root, mapping, stop)
        except Exception:
            # Such as a busy database or a full disk. The job stays for later.
            log.exception("The library scan could not start or finish")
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
    except InvalidDisc as exc:
        mark_failed(db, str(exc) or "Check CUE and M3U references.")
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
