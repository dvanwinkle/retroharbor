"""Resolve descriptor references only against files already scanned."""

import hashlib
import re
from pathlib import Path

TRACKS = {".bin", ".raw", ".wav", ".flac", ".img"}
DESCRIPTORS = {".m3u", ".cue", ".gdi"}
# Folders of consoles whose games KNULLI also takes as a lone .bin and not as a
# CUE, by KNULLI's name and the other names used for them (decision 047).
CARTRIDGES = set(
    """
    nds megadrive genesis mastersystem sms gamegear sg1000 multivision pico
    sega32x sega32 pcengine tg16 colecovision atari2600 atari5200 atari7800
    channelf vectrex o2em videopacplus intellivision scv advision megaduck
    pv1000 gamate crvision socrates vsmile supracan gamecom gamepock arcadia
    gmaster astrocde vc4000
    """.split()
)
# The number, start, type and sector size of a track, its file and an offset.
GDI_TRACK = re.compile(r'\d+\s+\d+\s+\d+\s+\d+\s+(?:"([^"]+)"|(\S+))\s+\d+')
GDI_GUESS = re.compile(r'\d+\s+\d+\s+\d+\s+\d+\s+"?(.+?)"?(\s+\S+)?')
CUE_TRACK = re.compile(r'FILE\s+(?:"([^"]+)"|(\S+))\s+\w+', re.I)
CUE_GUESS = re.compile(r'FILE\s+"?(.+?)"?(\s+\w+)?', re.I)


class InvalidDisc(ValueError):
    """Why a descriptor can't be used, and every file it seems to name, so that
    its discs are not taken for separate games."""

    def __init__(self, reason: str = "", names: list[str] | None = None):
        super().__init__(reason)
        self.names = names or []


def track(path: Path) -> bool:
    """Whether a file only counts as part of a disc."""
    suffix = path.suffix.lower()
    lone = len(path.parts) > 1 and path.parts[0].lower() in CARTRIDGES
    return suffix in TRACKS and not (suffix == ".bin" and lone)


def references(path: Path, raw: bytes) -> list[Path]:
    kind = path.suffix.lower()
    sheet = kind != ".m3u"
    valid, likely = (GDI_TRACK, GDI_GUESS) if kind == ".gdi" else (CUE_TRACK, CUE_GUESS)
    count = None  # tracks a GDI says it has
    problem = "It is larger than 128 KiB." if len(raw) > 131072 else ""
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeError:
        problem = problem or "It is not UTF-8 text."
        # Wrong guesses match no file, so every likely encoding is tried.
        lines = [
            line
            for encoding in ("utf-8", "cp1252", "cp932")
            for line in raw.decode(encoding, "ignore").splitlines()
        ]
    refs = []
    names = []
    for line in lines:
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        if kind == ".gdi" and count is None:
            count = int(name) if re.fullmatch("[0-9]{1,3}", name) else -1
            if count >= 0:
                continue
            problem = problem or "Its first line is not the number of tracks."
        if sheet:
            if kind == ".cue" and name.split()[0].upper() != "FILE":
                continue
            match = valid.fullmatch(name)
            if not match:
                problem = problem or (
                    "One of its track lines is not valid."
                    if kind == ".gdi"
                    else "One of its FILE lines is not valid."
                )
                guess = len(name) < 1024 and likely.fullmatch(name)
                if guess:
                    names.append(guess[1])
                continue
            name = match[1] or match[2]
        relative = Path(name.replace(chr(92), "/"))
        names.append(str(relative))
        suffix = relative.suffix.lower()
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or ":" in name
            or not relative.name
        ):
            problem = problem or f"{name} is not a relative path inside its folder."
        elif suffix == ".m3u" or (sheet and suffix in DESCRIPTORS):
            problem = problem or f"It can't include another list, {name}."
        else:
            refs.append(path.parent / relative)
    if len(refs) > 128:
        problem = problem or "It names more than 128 files."
    if not refs:
        problem = problem or "It names no files."
    if kind == ".gdi" and count != len(refs):
        problem = problem or f"It should name {count} tracks but names {len(refs)}."
    if problem:
        raise InvalidDisc(problem, names)
    return refs


def identities(
    hashes: dict[Path, str], links: dict[Path, list[Path]]
) -> dict[Path, str]:
    # Only M3U -> CUE or GDI -> track nesting is accepted by references().
    children = {ref for refs in links.values() for ref in refs}
    if not children.issubset(hashes):
        raise InvalidDisc
    result = hashes.copy()
    for suffix in (".cue", ".gdi", ".m3u"):
        for path, refs in links.items():
            if path.suffix.lower() == suffix:
                contents = hashes[path] + "".join(result[child] for child in refs)
                result[path] = hashlib.sha256(contents.encode()).hexdigest()
    return {p: h for p, h in result.items() if p not in children and not track(p)}
