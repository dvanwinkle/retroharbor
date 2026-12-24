import hashlib
import logging
import os
import stat
from pathlib import Path
from threading import Event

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


def fail(error: OSError) -> None:
    raise error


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
    provider: assets.Provider = assets.Local(root)
    if not roots and cache:
        raise OSError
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
            key = None
            if path in roots:
                key = hashlib.sha256(
                    (platform + chr(0) + roots[path]).encode()
                ).hexdigest()
                c.exec_driver_sql(
                    "insert or ignore into games values (?,?,?)",
                    (key, path.stem, platform),
                )
                for kind, body in provider.load(path).items():
                    c.exec_driver_sql(
                        "insert or replace into media values(?,?,?,?,?)",
                        (
                            key,
                            kind,
                            "game." + kind,
                            hashlib.sha256(body).hexdigest(),
                            body,
                        ),
                    )
            c.exec_driver_sql(
                "insert or replace into files values (?,?,?,?,?,1)",
                (str(path), key, size, stamp, sha),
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
    while not stop.wait(0.25):
        with db.begin() as c:
            if not c.exec_driver_sql("select 1 from jobs where state='queued'").first():
                continue
            c.exec_driver_sql(
                "update jobs set state='running',attempts=attempts+1,message='' where state='queued'"
            )
        try:
            scan(db, root, mapping, stop)
            update_handhelds(db)
        except InterruptedError:
            if stop.is_set():
                return
            mark_failed(db)
        except InvalidDisc as exc:
            mark_failed(db, str(exc) or "Check CUE and M3U references.")
        except OSError as exc:
            name = Path(exc.filename).name if exc.filename else "Library"
            mark_failed(
                db, f"{name}: check mount, permissions and file stability, then retry."
            )
        except Exception:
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
