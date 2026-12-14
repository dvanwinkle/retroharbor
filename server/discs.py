"""Resolve descriptor references only against files already scanned."""

import hashlib
import re
from pathlib import Path

TRACKS = {".bin", ".wav", ".flac", ".img"}
DESCRIPTORS = {".m3u", ".cue"}


class InvalidDisc(ValueError):
    pass


def references(path: Path, raw: bytes) -> list[Path]:
    if len(raw) > 131072:
        raise InvalidDisc
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeError as error:
        raise InvalidDisc from error
    refs = []
    for line in lines:
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        if path.suffix.lower() == ".cue":
            if name.split()[0].upper() != "FILE":
                continue
            match = re.fullmatch(r'FILE\s+(?:"([^"]+)"|(\S+))\s+\w+', name, re.I)
            if not match:
                raise InvalidDisc
            name = match[1] or match[2]
        relative = Path(name.replace(chr(92), "/"))
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or ":" in name
            or not relative.name
        ):
            raise InvalidDisc
        suffix = relative.suffix.lower()
        if suffix == ".m3u" or (path.suffix.lower() == ".cue" and suffix == ".cue"):
            raise InvalidDisc
        refs.append(path.parent / relative)
        if len(refs) > 128:
            raise InvalidDisc
    if not refs:
        raise InvalidDisc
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
