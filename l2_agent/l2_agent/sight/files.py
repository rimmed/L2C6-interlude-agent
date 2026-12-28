"""
The two files between an agent and the page, in ``<state dir>/sight/``: ``<account>.watch``, which the server touches
while somebody watches, and ``<account>.json``, the picture the agent writes meanwhile.
"""

from __future__ import annotations

import time
from pathlib import Path

#: the mark is touched this often, and counts for so long
TOUCH_S, WATCHED_S = 2.0, 8.0


def watch_file(state_dir: Path, account: str) -> Path:
    return state_dir / "sight" / f"{account}.watch"


def sight_file(state_dir: Path, account: str) -> Path:
    return state_dir / "sight" / f"{account}.json"


def watched(path: Path, now: float | None = None) -> bool:
    """Whether the mark is fresh."""
    try:
        return (time.time() if now is None else now) - path.stat().st_mtime < WATCHED_S
    except OSError:
        return False
