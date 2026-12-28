"""Copy the database before an update changes it (decision 051)."""

import logging
import os
import re
import shutil
import sqlite3
import time
from contextlib import suppress
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

MIGRATIONS = Path(__file__).parent / "migrations"
FOLDER = "upgrade-backups"
KEEP = 3
MARGIN = 64 * 1024 * 1024
# The schema version the copy came from and when it was made, in UTC.
NAME = re.compile(r"app-([0-9]{3,})-[0-9]{8}T[0-9]{6}Z\.db")
PARTIAL = "unfinished.partial"
# Uvicorn shows this logger, so a long copy is visible in the container's log.
log = logging.getLogger("uvicorn.error")


def prepare(data: Path) -> Config:
    """Return the settings to upgrade with, once a copy of any database about
    to change is safe. Raises, with nothing changed, if that is impossible."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    folder = data / FOLDER
    if folder.is_dir() and not folder.is_symlink():
        discard(folder)  # what a stopped server left
    source = data / "app.db"
    if not source.exists():
        return cfg
    db = sqlite3.connect(source, timeout=15)
    try:
        current = version(db)
        if current is None:
            return cfg  # a new install
        script = ScriptDirectory.from_config(cfg)
        known = {s.revision for s in script.walk_revisions()}
        head = script.get_current_head()
        if current not in known:
            raise RuntimeError(newer(folder, current, head, known))
        if current != head:
            made = copy(db, folder, current)
            prune(folder, made)
    finally:
        db.close()
    return cfg


def version(db: sqlite3.Connection) -> str | None:
    if not db.execute(
        "select 1 from sqlite_master where name='alembic_version'"
    ).fetchone():
        return None
    row = db.execute("select version_num from alembic_version").fetchone()
    return row[0] if row else None


def newer(folder: Path, current: str, head: str | None, known: set[str]) -> str:
    usable = [p for p in copies(folder) if p.name.split("-")[1] in known]
    back = (
        f"go back to the copy {usable[0]}"
        if usable
        else "go back to a copy of the database made before the update"
    )
    return (
        f"A newer RetroHarbor has updated this database to version {current}, and "
        f"this one only knows versions up to {head}. Nothing was changed. Start the "
        f'newer RetroHarbor again, or {back}. See "Go back after an update" in the '
        "README."
    )


def copies(folder: Path) -> list[Path]:
    """RetroHarbor's own copies, newest first. Anything else is not ours."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    found = [
        p
        for p in folder.iterdir()
        if NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()
    ]
    return sorted(found, key=lambda p: p.name.split("-")[2], reverse=True)


def discard(folder: Path) -> None:
    for end in ("", "-journal"):
        with suppress(OSError):  # then the next copy fails and says why
            (folder / (PARTIAL + end)).unlink()


def copy(db: sqlite3.Connection, folder: Path, current: str) -> Path:
    partial = folder / PARTIAL
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.stat().st_mode & 0o077:
            raise ValueError("only the server may have access to that folder")
        size = (
            db.execute("pragma page_count").fetchone()[0]
            * db.execute("pragma page_size").fetchone()[0]
        )
        # The update itself also needs room to work.
        need = size + max(size // 10, MARGIN)
        free = shutil.disk_usage(folder).free
        if free < need:
            raise ValueError(
                f"not enough space: {megabytes(need)} needed, {megabytes(free)} free"
            )
        log.info("Copying the database (%s) before updating it", megabytes(size))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        os.close(os.open(partial, flags, 0o600))
        out = sqlite3.connect(partial)
        try:
            db.backup(out)  # includes what is still in the write-ahead log
        finally:
            out.close()
        verify(partial, size, current)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        target = folder / f"app-{current}-{stamp}.db"
        partial.replace(target)
        handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    except (OSError, sqlite3.Error, ValueError) as error:
        discard(folder)
        raise RuntimeError(
            "The database was not updated, because it could not be copied to "
            f"{folder} first: {error}. Nothing was changed. Fix this and start "
            "RetroHarbor again, or go back to the version you had."
        ) from error
    log.info("Copied the database to %s", target)
    return target


def verify(path: Path, size: int, current: str) -> None:
    if path.stat().st_size != size:
        raise ValueError("the copy is incomplete")
    # Immutable, so that checking leaves no write-ahead log beside the copy.
    db = sqlite3.connect(path.as_uri() + "?immutable=1", uri=True)
    try:
        if db.execute("pragma quick_check(1)").fetchone()[0] != "ok":
            raise ValueError("the copy is damaged")
        if version(db) != current:
            raise ValueError("the copy has the wrong version")
    finally:
        db.close()


def prune(folder: Path, made: Path) -> None:
    """Keep the new copy and the latest from each of the versions before it.

    One per version, so a server that keeps restarting because an update fails
    replaces its own last attempt instead of filling the disk or pushing out
    the older copies. The new one stays even if the clock went backwards."""
    seen = {made.name.split("-")[1]}
    for path in copies(folder):
        origin = path.name.split("-")[1]
        if path == made:
            continue
        if origin in seen or len(seen) >= KEEP:
            try:
                path.unlink()
            except OSError as error:
                log.warning("Could not remove the old copy %s: %s", path, error)
        seen.add(origin)


def megabytes(size: int) -> str:
    return f"{-(-size // 1_000_000)} MB"
