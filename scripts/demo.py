"""Generate harmless text fixtures in a new directory."""

import sys
from pathlib import Path

root = Path(sys.argv[1])
root.mkdir(parents=True)
for system, titles in {
    "gb": ["Moon Bay", "Seabird", "Pocket Pier"],
    "gba": ["Night Ferry", "Coral Run", "Drift Circuit"],
    "nes": ["Sky Port", "Harbor Lights", "Tiny Tides", "Lighthouse Trail"],
}.items():
    (root / system).mkdir()
    for title in titles:
        (root / system / f"{title}.{system}").write_text(
            f"Synthetic test data for {title}"
        )
