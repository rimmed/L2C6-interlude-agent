"""
A raw log of an agent: one JSON line per event, appended to a file that is open only for the moment of writing.

``LogKeeper`` (:mod:`.logkeeper`) takes the file away once a day and keeps it compressed for a while beside it,
in ``old/<day>/<name>.gz``. The writer begins a new one without noticing; :meth:`RawJournal.lines` reads them all.
"""

from __future__ import annotations

import gzip
import json
import os
import time
import zlib
from collections.abc import Iterator
from pathlib import Path

#: the folder of the days before, beside the live files
OLD = "old"
DAY = "%Y-%m-%d"
DAY_S = 24 * 3600.0
#: a file is known by so many bytes of its beginning, where the time of the first line is
HEAD = 256


def day_of(t: float) -> str:
    return time.strftime(DAY, time.localtime(t))


class RawJournal:
    """``path``: the live file."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def append(self, *lines: dict) -> None:
        if not lines:
            return
        text = "".join(json.dumps(line, ensure_ascii=False, default=str) + "\n" for line in lines)
        try:
            self._write(text)
        except FileNotFoundError:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(text)

    def _write(self, text: str) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(text)

    def files(self, since: float = 0.0) -> list[Path]:
        """Those that may hold lines from ``since`` on, the oldest first."""
        # a day's file goes on till the keeper comes by, shortly after midnight
        first = day_of(since - DAY_S) if since > DAY_S else ""
        found = []
        for day in sorted((self.path.parent / OLD).glob("*/")):
            if day.name >= first:
                # both for a moment: it is being compressed
                packed, plain = day / f"{self.path.name}.gz", day / self.path.name
                found += [packed] if packed.exists() else [plain] if plain.exists() else []
        return [*found, *([self.path] if self.path.exists() else [])]

    def lines(self, since: float = 0.0, until: float = float("inf")) -> Iterator[dict]:
        """The lines written between the two times (their ``time``); what a crash cut off is left out."""
        for path in self.files(since):
            with _open(path) as f:
                for raw in f:
                    for line in parse(raw):
                        if since <= float(line.get("time") or 0.0) <= until:
                            yield line

    def tail(self, size: int) -> list[dict]:
        """The last ``size`` bytes of lines; shortly after midnight most of them are from the day before."""
        data = b""
        for path in reversed(self.files()[-2:]):
            with _open(path) as f:
                # a compressed file does not know its length: it is read through
                whole = f.seek(0, 2) if path.suffix != ".gz" else sum(map(len, iter(lambda: f.read(1 << 20), b"")))
                f.seek(max(0, whole - (size - len(data))))
                data = f.read() + data
            if len(data) >= size:
                break
        return parse(data)


def journals(folder: Path) -> list[RawJournal]:
    """All of a folder, those with nothing but days before too."""
    names = {p.name for p in folder.glob("*.jsonl")} | {p.name for p in folder.glob(f"{OLD}/*/*.jsonl")}
    names |= {p.name.removesuffix(".gz") for p in folder.glob(f"{OLD}/*/*.jsonl.gz")}
    return [RawJournal(folder / name) for name in sorted(names)]


def parse(data: bytes) -> list[dict]:
    """The lines that are whole."""
    out = []
    for raw in data.decode("utf-8", "replace").splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict):
            out.append(line)
    return out


class Follower:
    """Reads what is new in a raw log, also when the log was put away since: the rest of it first, then the new one."""

    def __init__(self, path: Path, offset: int = 0, head: int = 0):
        self.path = Path(path)
        self.offset = offset
        #: the checksum of the beginning of the file the offset is in, 0: not known. An inode would not do: the file
        #: system gives the number of the file put away to the next one.
        self.head = head

    @classmethod
    def at_end(cls, path: Path) -> Follower:
        follower = cls(path)
        try:
            with open(path, "rb") as f:
                follower.offset = f.seek(0, 2)
                follower.head = follower._head(f)
        except FileNotFoundError:
            pass
        return follower

    def _head(self, f) -> int:
        f.seek(0)
        return zlib.crc32(f.read(min(self.offset, HEAD)))

    def read(self) -> bytes:
        """The new whole lines."""
        try:
            f = open(self.path, "rb")
        except FileNotFoundError:
            return b""  # put away and nothing written since: the next call finds the rest of it
        rest = b""
        with f:
            if os.fstat(f.fileno()).st_size < self.offset or (self.head and self._head(f) != self.head):
                rest, self.offset = self._rest(), 0
            f.seek(self.offset)
            data = f.read()
            end = data.rfind(b"\n") + 1  # after it a line is still being written
            self.offset += end
            if end:
                self.head = self._head(f)
        return rest + data[:end]

    def _rest(self) -> bytes:
        before = RawJournal(self.path).files()[:-1]
        if not before:
            return b""
        try:
            with _open(before[-1]) as f:
                f.seek(self.offset)
                return f.read()
        except FileNotFoundError:  # compressed this very moment
            with gzip.open(f"{before[-1]}.gz", "rb") as f:
                f.seek(self.offset)
                return f.read()


def _open(path: Path):
    return gzip.open(path, "rb") if path.suffix == ".gz" else open(path, "rb")
