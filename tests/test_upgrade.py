import shutil
import sqlite3
from collections import namedtuple
from contextlib import closing

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from server import upgrade
from server.main import create

OLD = "022"


@pytest.fixture
def data(tmp_path, monkeypatch):
    """The state of a server that last ran an older version."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LIBRARY_DIR", str(tmp_path / "roms"))
    for name in ("PUBLIC_URL", "PLATFORMS", "DEVICE_PORT"):
        monkeypatch.delenv(name, raising=False)
    data = tmp_path / "data"
    data.mkdir(mode=0o700)
    engine = create_engine(f"sqlite:///{data}/app.db")
    with engine.begin() as c:
        cfg = Config()
        cfg.set_main_option("script_location", str(upgrade.MIGRATIONS))
        cfg.attributes["connection"] = c
        command.upgrade(cfg, OLD)
        c.exec_driver_sql("insert into games values('g1','Star','GB')")
    engine.dispose()
    return data


def start():
    with TestClient(create(), base_url="http://localhost:8000") as c:
        assert c.get("/health").json()


def ask(path, sql):
    with closing(sqlite3.connect(path)) as db:
        return [row[0] for row in db.execute(sql)]


def names(data):
    folder = data / upgrade.FOLDER
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def schema(data):
    return ask(data / "app.db", "select sql from sqlite_master order by name")


def scripts():
    cfg = Config()
    cfg.set_main_option("script_location", str(upgrade.MIGRATIONS))
    return ScriptDirectory.from_config(cfg)


def test_an_update_copies_the_database_first(data):
    with closing(sqlite3.connect(data / "app.db")) as busy:
        # Held open, so this stays in the write-ahead log.
        busy.execute("pragma journal_mode=wal")
        busy.execute("insert into games values('g2','Moon','GB')")
        busy.commit()
        assert (data / "app.db-wal").stat().st_size
        start()
    [name] = names(data)
    assert upgrade.NAME.fullmatch(name)[1] == OLD
    made = data / upgrade.FOLDER / name
    assert made.stat().st_mode & 0o777 == 0o600
    assert made.parent.stat().st_mode & 0o777 == 0o700
    assert ask(data / "app.db", "select version_num from alembic_version") != [OLD]
    assert ask(made, "select version_num from alembic_version") == [OLD]
    assert ask(made, "select title from games order by id") == ["Star", "Moon"]
    start()  # nothing left to change
    assert names(data) == [name]


def test_a_new_install_makes_no_copy(data):
    shutil.rmtree(data)
    start()
    start()
    assert names(data) == []


def test_too_little_space_stops_the_update(data, monkeypatch):
    before = schema(data)
    usage = namedtuple("usage", "total used free")
    size = (data / "app.db").stat().st_size
    monkeypatch.setattr(
        upgrade.shutil, "disk_usage", lambda _: usage(10**9, 0, size + 1)
    )
    with pytest.raises(RuntimeError, match="not enough space: .* needed, 1 MB free"):
        start()
    assert names(data) == []
    assert schema(data) == before


def test_a_copy_that_fails_or_does_not_verify_stops_the_update(data, monkeypatch):
    before = schema(data)
    folder = data / upgrade.FOLDER

    def cut(path, size, current):
        assert path.exists()
        with path.open("r+b") as f:
            f.truncate(size - 4096)
        checked(path, size, current)

    checked = upgrade.verify
    monkeypatch.setattr(upgrade, "verify", cut)
    with pytest.raises(RuntimeError, match="the copy is incomplete"):
        start()
    assert names(data) == []

    monkeypatch.setattr(upgrade, "verify", checked)
    folder.chmod(0o755)
    with pytest.raises(RuntimeError, match="only the server"):
        start()
    folder.rmdir()
    folder.symlink_to(data)
    with pytest.raises(RuntimeError, match="only the server|not be copied"):
        start()
    folder.unlink()
    folder.write_text("mine")
    with pytest.raises(RuntimeError, match="could not be copied"):
        start()
    assert folder.read_text() == "mine"
    assert schema(data) == before


def test_a_damaged_database_is_not_updated(data):
    page = ask(data / "app.db", "select rootpage from sqlite_master where name='games'")
    with (data / "app.db").open("r+b") as f:
        f.seek((page[0] - 1) * 4096)
        f.write(b"\xff" * 4096)
    with pytest.raises(RuntimeError, match="Nothing was changed"):
        start()
    assert names(data) == []
    assert ask(data / "app.db", "select version_num from alembic_version") == [OLD]


def test_what_a_killed_server_left_is_never_a_backup(data):
    folder = data / upgrade.FOLDER
    folder.mkdir(mode=0o700)
    (folder / upgrade.PARTIAL).write_bytes(b"half")
    (folder / f"{upgrade.PARTIAL}-journal").write_bytes(b"half")
    start()
    [name] = names(data)
    assert upgrade.NAME.fullmatch(name)
    (folder / upgrade.PARTIAL).write_bytes(b"half")
    start()  # also without an update
    assert names(data) == [name]


def test_a_failing_update_changes_nothing_and_keeps_older_copies(
    data, monkeypatch, tmp_path
):
    folder = data / upgrade.FOLDER
    folder.mkdir(mode=0o700)
    older = ["app-018-20260101T000000Z.db", "app-020-20260201T000000Z.db"]
    for name in older:
        (folder / name).write_bytes(b"older")
    broken = tmp_path / "migrations"
    shutil.copytree(upgrade.MIGRATIONS, broken)
    path = broken / "versions" / "revisions.py"
    path.write_text(
        'from alembic import op\nrevision = "023"\ndown_revision = "022"\n'
        "def upgrade():\n"
        '    op.execute("create table half(x)")\n'
        '    op.execute("insert into missing values(1)")\n'
    )
    before = schema(data)
    good = upgrade.MIGRATIONS
    monkeypatch.setattr(upgrade, "MIGRATIONS", broken)
    clock = iter(f"2026030{n}T000000Z" for n in range(1, 9))
    monkeypatch.setattr(upgrade.time, "strftime", lambda *_: next(clock))
    for n in range(1, 5):
        with pytest.raises(Exception, match="no such table: missing"):
            start()
        assert schema(data) == before
        assert names(data) == [*older, f"app-022-2026030{n}T000000Z.db"]
    monkeypatch.setattr(upgrade, "MIGRATIONS", good)
    start()
    assert names(data) == [*older, "app-022-20260305T000000Z.db"]


def test_pruning_removes_only_its_own_older_copies(data, monkeypatch):
    folder = data / upgrade.FOLDER
    folder.mkdir(mode=0o700)
    mine = [
        "app.db",
        "app-010-20200101T000000Z.db.keep",
        "before app-010-20200101T000000Z.db",
        "app-010-20200101.db",
    ]
    for name in mine:
        (folder / name).write_text("mine")
    (folder / "app-009-20200101T000000Z.db").symlink_to(folder / "app.db")
    (folder / "app-008-20200101T000000Z.db").mkdir()
    for version in ("010", "012", "014"):
        (folder / f"app-{version}-20260{version}T000000Z.db").write_text("old")
    # A clock that went backwards must not make the new copy the oldest.
    monkeypatch.setattr(upgrade.time, "strftime", lambda *_: "19700101T000000Z")
    start()
    assert names(data) == sorted(
        [
            *mine,
            "app-009-20200101T000000Z.db",
            "app-008-20200101T000000Z.db",
            "app-012-20260012T000000Z.db",
            "app-014-20260014T000000Z.db",
            "app-022-19700101T000000Z.db",
        ]
    )


def test_an_older_version_says_how_to_go_back(data):
    start()
    [name] = names(data)
    folder = data / upgrade.FOLDER
    (folder / "app-998-20990101T000000Z.db").write_text("newer still")
    with closing(sqlite3.connect(data / "app.db")) as db:
        db.execute("update alembic_version set version_num='999'")
        db.commit()
    with pytest.raises(RuntimeError) as stopped:
        start()
    said = str(stopped.value)
    assert "newer RetroHarbor" in said and "999" in said
    assert str(folder / name) in said and "998" not in said
    # The steps in the README.
    (data / "aside").mkdir()
    for path in data.glob("app.db*"):
        path.rename(data / "aside" / path.name)
    shutil.copy(folder / name, data / "app.db")
    start()
    assert ask(data / "app.db", "select title from games") == ["Star"]


def test_every_version_fits_the_name_of_a_copy():
    for script in scripts().walk_revisions():
        assert upgrade.NAME.fullmatch(f"app-{script.revision}-20260101T000000Z.db")
