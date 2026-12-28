"""Resolve descriptor references only against files already scanned."""

import hashlib
import re
from pathlib import Path

TRACKS = {".bin", ".wav", ".flac", ".img"}
DESCRIPTORS = {".m3u", ".cue"}


class InvalidDisc(ValueError):
    """Why a descriptor can't be used, and every file it seems to name, so that
    its discs are not taken for separate games."""

    def __init__(self, reason: str = "", names: list[str] | None = None):
        super().__init__(reason)
        self.names = names or []


def references(path: Path, raw: bytes) -> list[Path]:
    sheet = path.suffix.lower() == ".cue"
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
        if sheet:
            if name.split()[0].upper() != "FILE":
                continue
            match = re.fullmatch(r'FILE\s+(?:"([^"]+)"|(\S+))\s+\w+', name, re.I)
            if not match:
                problem = problem or "One of its FILE lines is not valid."
                guess = len(name) < 1024 and re.fullmatch(
                    r'FILE\s+"?(.+?)"?(\s+\w+)?', name, re.I
                )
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
        elif suffix == ".m3u" or (sheet and suffix == ".cue"):
            problem = problem or f"It can't include another list, {name}."
        else:
            refs.append(path.parent / relative)
    if len(refs) > 128:
        problem = problem or "It names more than 128 files."
    if not refs:
        problem = problem or "It names no files."
    if problem:
        raise InvalidDisc(problem, names)
    return refs


def identities(
    hashes: dict[Path, str], links: dict[Path, list[Path]]
) -> dict[Path, str]:
    # Only M3U -> CUE -> track nesting is accepted by references().
    children = {ref for refs in links.values() for ref in refs}
    if not children.issubset(hashes):
        raise InvalidDisc
    result = hashes.copy()
    for suffix in (".cue", ".m3u"):
        for path, refs in links.items():
            if path.suffix.lower() == suffix:
                contents = hashes[path] + "".join(result[child] for child in refs)
                result[path] = hashlib.sha256(contents.encode()).hexdigest()
    return {
        p: h
        for p, h in result.items()
        if p not in children and p.suffix.lower() not in TRACKS
    }
