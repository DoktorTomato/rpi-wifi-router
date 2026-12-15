from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

# wireless-regdb 2026.09.03-1, "country UA" (MHz ranges, DFS flag):
# https://sources.debian.org/data/main/w/wireless-regdb/2026.09.03-1/db.txt
REGDB = {
    "UA": [
        (2400, 2483.5, False),
        (5150, 5250, False),
        (5250, 5350, True),
        (5470, 5725, True),
        (5725, 5850, False),
    ],
}

# 20 MHz channel number -> centre frequency
CANDIDATES = {
    "2.4": {n: 2407 + 5 * n for n in range(1, 14)},
    "5": {n: 5000 + 5 * n for n in (*range(36, 65, 4), *range(100, 145, 4), *range(149, 166, 4))},
}


@dataclass(frozen=True)
class Capabilities:
    """What the Wi-Fi hardware can do."""

    ap: bool = True
    dfs: bool = False  # not yet confirmed on the Pi 4


def regulatory_channels(country: str, band: str) -> Dict[int, bool]:
    """Channels allowed by law: {channel: needs DFS}."""
    allowed = {}
    for number, centre in CANDIDATES[band].items():
        for low, high, dfs in REGDB.get(country, []):
            if low <= centre - 10 and centre + 10 <= high:
                allowed[number] = dfs
    return allowed
