"""
Keeps the logs small: what was written till midnight goes to ``old/<day>/`` beside the live file, is compressed there
(6 to 13 times smaller, measured 2027-01-01) and deleted after :data:`KEEP_DAYS` days.

Nobody has to know: the writers of the JSON lines open their file anew for every line, so it can be renamed under them.
What a process writes to its standard output goes through an open handle; such a file is copied and cut to nothing.

The supervisor of a long run starts it (``python -m l2_agent.store tidy``), and it can be run by hand at any time.
"""

from __future__ import annotations

import fcntl
import gzip
import logging
import os
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ..config import STATE_DIR
from .rawjournal import DAY_S, OLD, day_of

log = logging.getLogger(__name__)

KEEP_DAYS = 7
#: the files of JSON lines below ``<STATE_DIR>``, and those behind the standard output of a process
LINES = ("journal/*.jsonl", "market/*.jsonl", "signs/*.jsonl", "mind/*/events.jsonl", "mind/*/commands.jsonl")
OUTPUTS = ("logs/*.log",)
#: the day the live files were begun
MARK = "logs/.begun"
CHUNK = 1 << 20


@dataclass
class Tidied:
    """What one round did."""

    moved: int = 0
    packed: int = 0
    deleted: int = 0
    #: bytes of the packed files before and after
    before: int = 0
    after: int = 0


class LogKeeper:
    """``root``: the folder the agents keep their state in."""

    def __init__(self, root: Path = STATE_DIR, keep_days: int = KEEP_DAYS, clock: Callable[[], float] = time.time):
        self.root = Path(root)
        self.keep_days = keep_days
        self.clock = clock
        self.mark = self.root / MARK

    def tidy(self) -> Tidied | None:
        """One round; ``None``: another keeper is at it."""
        self.mark.parent.mkdir(parents=True, exist_ok=True)
        with open(self.mark.with_suffix(".lock"), "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None
            done = Tidied()
            self._put_away(done)
            self._pack(done)
            self._forget(done)
            return done

    # -- midnight --------------------------------------------------------------------------------------------------------

    def _put_away(self, done: Tidied) -> None:
        today = day_of(self.clock())
        try:
            if self.mark.read_text() == today:
                return
        except OSError:
            pass  # the first round ever
        yesterday = day_of(self.clock() - DAY_S)
        for path, by_copy in [*((p, False) for p in self._find(LINES)), *((p, True) for p in self._find(OUTPUTS))]:
            try:
                size, day = path.stat().st_size, min(day_of(path.stat().st_mtime), yesterday)
                if not size:
                    continue
                aside = path.parent / OLD / day / path.name
                aside.parent.mkdir(parents=True, exist_ok=True)
                if aside.exists():  # left by a round that was broken off
                    self._compress(aside, done)
                if by_copy:
                    _cut(path, aside)
                else:
                    path.rename(aside)
                done.moved += 1
            except OSError as exc:  # one file must not keep the others from it
                log.warning("%s stays: %s", path, exc)
        self.mark.write_text(today)

    def _find(self, patterns: tuple[str, ...]) -> Iterator[Path]:
        for pattern in patterns:
            yield from sorted(self.root.glob(pattern))

    # -- afterwards ------------------------------------------------------------------------------------------------------

    def _days(self) -> Iterator[Path]:
        for folder in sorted({str(Path(p).parent / OLD) for p in (*LINES, *OUTPUTS)}):
            yield from (d for d in self.root.glob(f"{folder}/*") if d.is_dir())

    def _pack(self, done: Tidied) -> None:
        for day in self._days():
            for path in sorted(day.iterdir()):
                try:
                    if path.suffix == ".tmp":
                        path.unlink()
                    elif path.suffix != ".gz":
                        self._compress(path, done)
                except OSError as exc:
                    log.warning("%s is not compressed: %s", path, exc)

    def _compress(self, path: Path, done: Tidied) -> None:
        packed, new = path.with_name(f"{path.name}.gz"), path.with_name(f"{path.name}.gz.tmp")
        with open(new, "wb") as out:
            if packed.exists():  # the same day's, put away before: gzip reads one after the other
                with open(packed, "rb") as f:
                    shutil.copyfileobj(f, out, CHUNK)
            with open(path, "rb") as f, gzip.open(out, "wb", compresslevel=6) as gz:
                shutil.copyfileobj(f, gz, CHUNK)
            size = _size(path)
        new.replace(packed)
        path.unlink()
        done.packed += 1
        done.before += size
        done.after += _size(packed)

    def _forget(self, done: Tidied) -> None:
        oldest = day_of(self.clock() - self.keep_days * DAY_S)
        for day in self._days():
            if day.name < oldest:
                shutil.rmtree(day, ignore_errors=True)
                done.deleted += 1


def _size(path: Path) -> int:
    return path.stat().st_size


def _cut(path: Path, aside: Path) -> None:
    """Copy a file somebody holds open for appending and cut it to nothing; only what comes in between the two is lost."""
    with open(path, "r+b") as f, open(aside, "wb") as out:
        while True:
            shutil.copyfileobj(f, out, CHUNK)
            if f.tell() >= os.fstat(f.fileno()).st_size:
                f.truncate(0)
                return
