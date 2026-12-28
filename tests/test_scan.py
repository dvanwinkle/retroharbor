"""One bad file is skipped and reported. Failing storage still fails the scan."""

import errno
import os
import sqlite3
import sys

import pytest
from test_api import AUTH, client, folder, reasons, view  # noqa: F401

from server import library

NOTHING = {
    "total": 0,
    "files": [],
    "unsupported": {"total": 0, "extensions": []},
}


@pytest.fixture
def scan(folder):  # noqa: F811
    with client() as c:
        c.post("/api/v1/auth/setup", json=AUTH)

        def run(state="complete"):
            c.post("/api/v1/scan")
            data = view(c)
            assert data["job"]["state"] == state, data["job"]
            return data

        run.client = c
        yield run


def titles(data):
    return {g["title"]: g["copies"] for g in data["games"]}


def shown_files(folder):  # noqa: F811
    with sqlite3.connect(folder.parents[1] / "data/app.db") as db:
        return db.execute(
            "select path,game,sha,present from files order by path"
        ).fetchall(), db.execute("select * from components order by 1,2").fetchall()


def cue(path, *tracks):
    path.write_text("\n".join(f'FILE "{t}" BINARY' for t in tracks))


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS refuses these names")
def test_a_real_name_that_is_not_utf8(folder, scan):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    bad = os.fsencode(folder) + b"/Pok\xe9.gb"
    with open(bad, "wb") as f:
        f.write(b"bad name")
    os.mkdir(os.fsencode(folder.parent) + b"/\xff")
    with open(os.fsencode(folder.parent) + b"/\xff/Star.gb", "wb") as f:
        f.write(b"bad folder")
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert set(reasons(data)) == {"gb/Pok\\xe9.gb", "\\xff/Star.gb"}
    assert os.path.exists(bad)


def test_a_simulated_name_that_is_not_utf8(folder, scan, monkeypatch):  # noqa: F811
    for name in ("Moon.gb", "Bad.gb", "Back\\slash.gb"):
        (folder / name).write_bytes(name.encode())
    walk, stat = os.fwalk, os.stat

    def renamed(*args, **kwargs):
        for path, dirs, names, fd in walk(*args, **kwargs):
            yield path, dirs, [n.replace("Bad", "Bad\udce9") for n in names], fd

    monkeypatch.setattr(os, "fwalk", renamed)
    monkeypatch.setattr(
        os,
        "stat",
        lambda p, **k: stat(p.replace("\udce9", "") if isinstance(p, str) else p, **k),
    )
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert set(reasons(data)) == {"gb/Bad\\xe9.gb", "gb/Back\\slash.gb"}


def fail_open(monkeypatch, name, code):
    real = os.open

    def broken(path, *args, **kwargs):
        if path == name:
            raise OSError(code, os.strerror(code), path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", broken)


@pytest.mark.parametrize("code", [errno.EACCES, errno.ENOENT])
def test_an_unreadable_file_keeps_its_game(folder, scan, monkeypatch, code):  # noqa: F811
    for name in ("Moon.gb", "Star.gb"):
        (folder / name).write_bytes(name.encode())
    before = scan()
    (folder / "New.gb").write_bytes(b"new")
    fail_open(monkeypatch, "Moon.gb", code)
    data = scan()
    assert titles(data) == {"Moon": 1, "New": 1, "Star": 1}
    assert data["job"]["message"] == "3 files indexed, 1 skipped"
    assert list(reasons(data)) == ["gb/Moon.gb"]
    assert all(g in data["games"] for g in before["games"])


def test_a_file_that_changes_while_read_is_skipped(folder, scan, monkeypatch):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    scan()
    (folder / "New.gb").write_bytes(b"new")
    real = os.fstat
    calls = []

    def fstat(fd):
        info = real(fd)
        if info.st_ino == (folder / "New.gb").stat().st_ino:
            calls.append(fd)
            os.utime(folder / "New.gb", ns=(len(calls), len(calls)))
        return info

    monkeypatch.setattr(os, "fstat", fstat)
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert "changed during the scan" in reasons(data)["gb/New.gb"]


@pytest.mark.parametrize("name", ["Moon.gb", "Moon.gb.json"])
def test_failing_storage_fails_the_scan(folder, scan, monkeypatch, name):  # noqa: F811
    for file in ("Moon.gb", "Star.gb"):
        (folder / file).write_bytes(file.encode())
    scan()
    (folder / "Star.gb").unlink()
    fail_open(monkeypatch, name, errno.EIO)
    data = scan("failed")
    assert name in data["job"]["message"]
    assert titles(data) == {"Moon": 1, "Star": 1}


def test_a_library_with_nothing_readable_fails(folder, scan, monkeypatch):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    scan()
    fail_open(monkeypatch, "Moon.gb", errno.EACCES)
    assert titles(scan("failed")) == {"Moon": 1}


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")
def test_an_unreadable_folder_fails(folder, scan):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    (folder / "sub").mkdir()
    (folder / "sub" / "Star.gb").write_bytes(b"star")
    scan()
    (folder / "sub").chmod(0)
    try:
        assert titles(scan("failed")) == {"Moon": 1, "Star": 1}
    finally:
        (folder / "sub").chmod(0o755)


@pytest.mark.parametrize(
    "text",
    [
        b"Disc 1.cue\nDisc 2.chd\nLost.chd",
        b"disc 1.CUE\nDISC 2.chd",
        b"C:\\games\\Disc 1.cue\n/games/Disc 2.chd",
        b"../gb/Disc 1.cue\n../gb/Disc 2.chd",
        b"Disc 1.cue\nDisc 2.chd\n\xff\xfe",
        b"Disc 1.cue\nDisc 2.chd\nOther.m3u",
        b"Disc 1.cue\nDisc 2.chd\n" + b"#" * 131073,
    ],
)
def test_a_new_broken_playlist_does_not_split_into_games(folder, scan, text):  # noqa: F811
    (folder / "Set.m3u").write_bytes(text)
    cue(folder / "Disc 1.cue", "Track.bin")
    (folder / "Track.bin").write_bytes(b"track")
    (folder / "Disc 2.chd").write_bytes(b"disc")
    (folder / "Moon.gb").write_bytes(b"moon")
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert list(reasons(data)) == ["gb/Set.m3u"]
    (folder / "Set.m3u").write_text("Disc 1.cue\nDisc 2.chd")
    data = scan()
    assert titles(data) == {"Moon": 1, "Set": 1}
    assert data["job"]["skipped"] == NOTHING


def test_a_new_broken_sheet_does_not_split_into_games(folder, scan):  # noqa: F811
    (folder / "Set.cue").write_text("FILE My Disc.iso BINARY")
    (folder / "My Disc.iso").write_bytes(b"disc")
    (folder / "Moon.gb").write_bytes(b"moon")
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert reasons(data) == {"gb/Set.cue": "One of its FILE lines is not valid."}


def test_a_game_stays_when_a_new_broken_playlist_names_it(folder, scan):  # noqa: F811
    (folder / "Disc 1.chd").write_bytes(b"disc")
    before = scan()
    (folder / "Disc 1.chd").rename(folder / "Disc one.chd")
    (folder / "Set.m3u").write_text("Disc one.chd\nLost.chd")
    assert scan()["games"] == before["games"]


@pytest.mark.parametrize("problem", ["track", "sheet", "playlist", "unreadable", "new"])
def test_a_disc_set_in_the_library_stays_as_it_was(
    folder,  # noqa: F811
    scan,
    monkeypatch,
    problem,
):
    (folder / "Set.m3u").write_text("Disc 2.chd\nDisc 1.cue")
    cue(folder / "Disc 1.cue", "B.bin", "A.bin")
    for name in ("A.bin", "B.bin", "Disc 2.chd"):
        (folder / name).write_bytes(name.encode())
    before = scan()
    assert titles(before) == {"Set": 1}
    files = shown_files(folder)
    (folder / "Moon.gb").write_bytes(b"moon")
    # Another part changes too, which must not leave a mix of old and new.
    (folder / "A.bin").write_bytes(b"changed")
    if problem == "track":
        (folder / "B.bin").unlink()
    elif problem == "sheet":
        (folder / "Disc 1.cue").write_text("FILE")
    elif problem == "playlist":
        (folder / "Set.m3u").write_bytes(b"\xff")
    elif problem == "unreadable":
        fail_open(monkeypatch, "Set.m3u", errno.EACCES)
    else:
        (folder / "Disc 3.chd").write_bytes(b"new disc")
        (folder / "Set.m3u").write_text("Disc 2.chd\nDisc 3.chd\nDisc 4.chd")
    for _ in range(2):
        data = scan()
        assert titles(data) == {"Moon": 1, "Set": 1}
        assert before["games"][0] in data["games"]
        assert "gb/Set.m3u" in reasons(data)
        now = shown_files(folder)
        assert now[1] == files[1]
        assert set(files[0]) <= set(now[0])
    monkeypatch.undo()


def test_bad_details_keep_the_last_good_ones(folder, scan):  # noqa: F811
    for name in ("One", "Two"):
        (folder / f"{name}.gb").write_bytes(b"identical")
        (folder / f"{name}.gb.json").write_text(f'{{"title":"{name}"}}')
    # No room for an extra ending in this name.
    (folder / ("L" * 250 + ".gb")).write_bytes(b"long")
    assert "Two" in titles(scan())
    (folder / "Two.gb.json").write_text("{" * 65537)
    (folder / "Two.gb.png").write_bytes(b"not a picture")
    data = scan()
    assert "Two" in titles(data)
    assert set(reasons(data)) == {"gb/Two.gb.json", "gb/Two.gb.png"}


def test_the_skipped_list_is_bounded_and_private(folder, scan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(library, "LISTED", 2)
    (folder / "Moon.gb").write_bytes(b"moon")
    (folder / "Star.xyz").write_bytes(b"star")
    for i in range(5):
        (folder / f"Set {i}.m3u").write_text("Lost.chd")
    skipped = scan()["job"]["skipped"]
    assert skipped["total"] == 5
    assert [f["path"] for f in skipped["files"]] == ["gb/Set 0.m3u", "gb/Set 1.m3u"]
    c = scan.client
    child = {"name": "junior", "password": "synthetic child pass", "role": "child"}
    assert c.post("/api/v1/people", json=child).is_success
    c.post("/api/v1/logout")
    child.pop("role")
    assert c.post("/api/v1/auth/login", json=child).is_success
    assert view(c)["job"]["skipped"] == {
        "total": 5,
        "files": [],
        "unsupported": {"total": 1, "extensions": []},
    }


def unsupported(data):
    found = data["job"]["skipped"]["unsupported"]
    return found["total"], {e["extension"]: e["count"] for e in found["extensions"]}


def test_formats_for_systems_the_app_names(folder, scan):  # noqa: F811
    formats = "ngp ngc ws wsc 32x lnx a26 fds pbp cso rvz cdi vb sg col D64".split()
    for kind in formats:
        (folder / f"Game {kind}.{kind}").write_bytes(kind.encode())
    data = scan()
    assert set(titles(data)) == {f"Game {kind}" for kind in formats}
    assert data["job"]["message"] == "16 files indexed"
    assert data["job"]["skipped"] == NOTHING


def test_an_update_that_adds_formats_keeps_every_game(folder, scan, monkeypatch):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    (folder / "Star.rvz").write_bytes(b"star")
    cue(folder / "Disc.cue", "A.bin")
    (folder / "A.bin").write_bytes(b"track")
    with monkeypatch.context() as old:
        old.setattr(library, "FORMATS", {"gb"})
        before = scan()
    assert titles(before) == {"Disc": 1, "Moon": 1}
    assert unsupported(before) == (1, {".rvz": 1})
    data = scan()
    assert titles(data) == {"Disc": 1, "Moon": 1, "Star": 1}
    assert all(g in data["games"] for g in before["games"])


def test_the_scan_counts_formats_it_does_not_know(folder, scan):  # noqa: F811
    for name in (
        "Moon.gb",
        "Moon.gb.json",
        "Moon.gb.png",
        "Moon.srm",
        "Moon.state2",
        "gamelist.xml",
        "_info.txt",
        ".hidden.xyz",
        "One.xyz",
        "Two.XYZ",
        "Lone.bin",
        "Plain",
        "Mr. <b>Star",
        "Long." + "x" * 60,
    ):
        body = b'{"title":"Moon"}' if name.endswith(".json") else name.encode()
        (folder / name).write_bytes(body)
    (folder / "Moon.gb.png").unlink()
    (folder / "cover.png").write_bytes(b"cover")
    data = scan()
    assert titles(data) == {"Moon": 1}
    assert unsupported(data) == (6, {"": 3, ".xyz": 2, ".bin": 1})
    assert data["job"]["message"].endswith("indexed, 6 skipped")


def test_the_list_of_formats_is_bounded(folder, scan):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    for i in range(30):
        (folder / f"Star.x{i}").write_bytes(b"star")
    total, kinds = unsupported(scan())
    assert total == 30 and len(kinds) == library.KINDS


def gdi(path, *tracks, count=None):
    lines = [f"{i} {i * 450} 4 2352 {t} 0" for i, t in enumerate(tracks, 1)]
    path.write_text("\n".join([str(count or len(tracks)), *lines]) + "\n")


def test_a_gdi_is_one_game(folder, scan):  # noqa: F811
    (folder / "Set.m3u").write_text("Disc 1.gdi\nDisc 2.gdi")
    gdi(folder / "Disc 1.gdi", "track01.bin", "track02.raw", '"track 03.bin"')
    gdi(folder / "Disc 2.gdi", "d2.iso")
    gdi(folder / "Alone.gdi", "alone.bin")
    names = ("track01.bin", "track02.raw", "track 03.bin", "d2.iso", "alone.bin")
    for name in names:
        (folder / name).write_bytes(name.encode())
    before = scan()
    assert titles(before) == {"Alone": 1, "Set": 1}
    assert before["job"]["skipped"] == NOTHING
    # A track that goes missing later leaves the set as it was.
    (folder / "track02.raw").unlink()
    data = scan()
    assert data["games"] == before["games"]
    assert set(reasons(data)) == {"gb/Disc 1.gdi", "gb/Set.m3u"}


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("1\n1 0 4 2352 ../gb/disc.iso 0", "not a relative path"),
        ("1\n1 0 4 2352 /gb/disc.iso 0", "not a relative path"),
        ("1\n1 0 4 2352 Lost.bin 0\n", "missing"),
        ("2\n1 0 4 2352 disc.iso 0", "should name 2 tracks but names 1"),
        ("1 0 4 2352 disc.iso 0", "not the number of tracks"),
        ("1\n1 0 4 2352 My disc.iso 0", "track lines is not valid"),
        ("1\n1 0 4 2352 Other.cue 0", "another list"),
        ("129\n" + "1 0 4 2352 disc.iso 0\n" * 129, "more than 128"),
        ("1\n1 0 4 2352 disc.iso 0\n" + "#" * 131073, "larger than 128 KiB"),
        ("0", "names no files"),
        ("", "names no files"),
    ],
)
def test_a_broken_gdi_is_skipped_with_a_reason(folder, scan, text, reason):  # noqa: F811
    (folder / "Moon.gb").write_bytes(b"moon")
    name = "My disc.iso" if "My disc.iso" in text else "disc.iso"
    if name in text:
        (folder / name).write_bytes(b"disc")
    (folder / "Set.gdi").write_text(text)
    data = scan()
    assert titles(data) == {"Moon": 1}, "its tracks are not games"
    assert list(reasons(data)) == ["gb/Set.gdi"]
    assert reason in reasons(data)["gb/Set.gdi"]


def test_a_lone_bin_is_a_game_only_for_cartridges(folder, scan):  # noqa: F811
    for system in ("Megadrive", "atari2600", "psx"):
        (folder.parent / system).mkdir()
        (folder.parent / system / f"{system}.bin").write_bytes(system.encode())
    cue(folder.parent / "Megadrive" / "Disc.cue", "Track.bin")
    (folder.parent / "Megadrive" / "Track.bin").write_bytes(b"track")
    data = scan()
    assert titles(data) == {"Megadrive": 1, "atari2600": 1, "Disc": 1}
    assert unsupported(data) == (1, {".bin": 1})
