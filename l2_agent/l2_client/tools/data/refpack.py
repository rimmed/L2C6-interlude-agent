"""
Reference tables that every process of the machine reads from one file, instead of each keeping its own copy.

A pack is written once and mapped read only: the pages are the system's cache, shared by all processes. A table is
``id -> record`` (plain JSON values); :class:`RefTable` finds a record in the sorted ids and decodes it when it is asked
for, keeping only the last few. :class:`Column` shows one field of the records as a mapping of its own.

:func:`cached` gives the pack of a source file (the game reference, a table next to a module). It is built on first use
in a process of its own, because reading the source takes several times the memory of what is left of it; one that
cannot be kept on disk is built in memory. ``L2_PACK_DIR`` names the folder.
"""

from __future__ import annotations

import importlib
import json
import logging
import mmap
import os
import subprocess
import sys
import time
import zlib
from array import array
from bisect import bisect_left
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

#: the layout of the file and of the tables the builders make: another number, another file
FORMAT = 1
MAGIC = b"L2PACK01"
ALIGN = 64
PACK_DIR = Path(os.environ.get("L2_PACK_DIR", Path.home() / ".cache" / "l2agent" / "packs"))
#: records a table keeps decoded: more than an agent has around it, far less than the tables hold
KEPT = 1024
#: packs of a source that changed are removed when a new one is written and they are this old
STALE_S = 7 * 86400.0
BUILD_TIMEOUT_S = 120.0
#: where ``python -m l2_client...`` runs
ROOT = Path(__file__).resolve().parents[3]


class RefPackBuilder:
    """Collects tables, arrays and a small ``meta`` and writes them as one file."""

    def __init__(self, meta: dict | None = None):
        self.meta = meta or {}
        self._parts: list[bytes] = []
        self._size = 0
        self._tables: dict[str, list] = {}
        self._arrays: dict[str, list] = {}

    def table(self, name: str, records: Mapping[int, Any]) -> RefPackBuilder:
        ids, starts, blob = array("i"), array("I", [0]), bytearray()
        for i in sorted(records):
            ids.append(i)
            blob += json.dumps(records[i], separators=(",", ":"), ensure_ascii=False).encode()
            starts.append(len(blob))
        self._tables[name] = [len(ids), self._add(ids.tobytes()), self._add(starts.tobytes()), self._add(bytes(blob)), len(blob)]
        return self

    def array(self, name: str, values: np.ndarray) -> RefPackBuilder:
        values = np.ascontiguousarray(values)
        self._arrays[name] = [values.dtype.str, list(values.shape), self._add(values.tobytes())]
        return self

    def _add(self, part: bytes) -> int:
        at = self._size
        padded = part + b"\0" * (-len(part) % ALIGN)
        self._parts.append(padded)
        self._size += len(padded)
        return at

    def to_bytes(self) -> bytes:
        head = json.dumps({"format": FORMAT, "meta": self.meta, "tables": self._tables, "arrays": self._arrays}).encode()
        start = MAGIC + len(head).to_bytes(8, "little") + head
        return start + b"\0" * (-len(start) % ALIGN) + b"".join(self._parts)

    def write(self, path: Path) -> Path:
        """In place at once: a reader sees the old file or the whole new one."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_bytes(self.to_bytes())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
        return path


class RefPack:
    """A pack to read from: a file (mapped) or the bytes of one."""

    def __init__(self, source: Path | bytes):
        if isinstance(source, bytes):
            self._data: Any = source
        else:
            with open(source, "rb") as f:
                self._data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        if self._data[:len(MAGIC)] != MAGIC:
            raise ValueError(f"{source if isinstance(source, Path) else 'pack'}: not a reference pack")
        size = int.from_bytes(self._data[8:16], "little")
        head = json.loads(self._data[16:16 + size])
        if head["format"] != FORMAT:
            raise ValueError(f"reference pack format {head['format']}, this code reads {FORMAT}")
        self.meta: dict = head["meta"]
        self._tables, self._arrays = head["tables"], head["arrays"]
        self._at = 16 + size + (-(16 + size) % ALIGN)
        self._view = memoryview(self._data)

    def table(self, name: str, decode: Callable[[Any], Any] | None = None) -> RefTable:
        count, ids, starts, blob, size = self._tables[name]
        return RefTable(self._part(ids, 4 * count).cast("i"), self._part(starts, 4 * (count + 1)).cast("I"),
                        self._part(blob, size), decode)

    def array(self, name: str) -> np.ndarray:
        """Read only, of the mapped pages."""
        dtype, shape, at = self._arrays[name]
        return np.frombuffer(self._data, np.dtype(dtype), int(np.prod(shape)), self._at + at).reshape(shape)

    def _part(self, at: int, size: int) -> memoryview:
        return self._view[self._at + at:self._at + at + size]


class RefTable(Mapping):
    """``id -> record``, decoded when asked for. The records are shared with whoever asked before: read only."""

    def __init__(self, ids: memoryview, starts: memoryview, blob: memoryview, decode: Callable[[Any], Any] | None = None):
        self._ids, self._starts, self._blob = ids, starts, blob
        self._decode = decode
        self._kept: dict[int, Any] = {}

    def decoded(self, decode: Callable[[Any], Any]) -> RefTable:
        """The same table with its records passed through ``decode``."""
        return RefTable(self._ids, self._starts, self._blob, decode)

    def _find(self, key: Any) -> int:
        try:
            i = bisect_left(self._ids, key)
        except TypeError:  # not a number
            return -1
        return i if i < len(self._ids) and self._ids[i] == key else -1

    def get(self, key: Any, default: Any = None) -> Any:
        record = self._kept.get(key, self)
        if record is not self:
            return record
        i = self._find(key)
        if i < 0:
            return default
        record = json.loads(bytes(self._blob[self._starts[i]:self._starts[i + 1]]))
        if self._decode is not None:
            record = self._decode(record)
        if len(self._kept) >= KEPT:
            self._kept = {}  # a new one: another thread may be reading the old
        self._kept[key] = record
        return record

    def __getitem__(self, key: int) -> Any:
        record = self.get(key, self)
        if record is self:
            raise KeyError(key)
        return record

    def __contains__(self, key: object) -> bool:
        return self._find(key) >= 0

    def __iter__(self) -> Iterator[int]:
        return iter(self._ids.tolist())

    def __len__(self) -> int:
        return len(self._ids)


class Column(Mapping):
    """One field of a table's records by id; an id whose field is ``None`` is not in it."""

    def __init__(self, table: Mapping[int, Any], index: int):
        self._table, self._index = table, index

    def get(self, key: Any, default: Any = None) -> Any:
        record = self._table.get(key)
        value = None if record is None else record[self._index]
        return default if value is None else value

    def __getitem__(self, key: int) -> Any:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __contains__(self, key: object) -> bool:
        return self.get(key) is not None

    def __iter__(self) -> Iterator[int]:
        return (i for i in self._table if self.get(i) is not None)

    def __len__(self) -> int:
        return sum(1 for _ in self)


def cached(source: Path, builder: str) -> RefPack:
    """The pack of ``source``, made by ``builder`` (``"module:function"``: the file -> :class:`RefPackBuilder`)."""
    path = _path_of(source, builder)
    try:
        return RefPack(path)
    except (OSError, ValueError):
        pass
    try:
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(ROOT), os.environ.get("PYTHONPATH"))))}
        run = subprocess.run([sys.executable, "-W", "ignore", "-m", __name__, builder, str(Path(source).resolve()), str(path)],
                             env=env, cwd=ROOT, capture_output=True, text=True, timeout=BUILD_TIMEOUT_S, check=False)
        if run.returncode == 0:
            return RefPack(path)
        log.warning("Reference pack %s not built: %s", path, run.stderr.strip()[-500:])
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        log.warning("Reference pack %s not built: %s", path, e)
    return RefPack(_build(builder, source).to_bytes())


def _path_of(source: Path, builder: str) -> Path:
    """By the content's age and size, and by the builder: a changed source or format is another file."""
    source = Path(source).resolve()
    st = source.stat()
    where = f"{zlib.crc32(f'{source}|{builder}'.encode()):08x}"
    return PACK_DIR / f"{source.stem}-{where}-{FORMAT}-{st.st_mtime_ns:x}-{st.st_size:x}.pack"


def _build(builder: str, source: Path) -> RefPackBuilder:
    module, function = builder.split(":")
    return getattr(importlib.import_module(module), function)(Path(source))


def drop_old(path: Path, prefix: str) -> None:
    """Remove the packs beside ``path`` that begin with ``prefix`` and are long out of use (who maps one keeps it)."""
    for other in path.parent.glob(f"{prefix}*.pack"):
        try:
            if other != path and time.time() - other.stat().st_mtime > STALE_S:
                other.unlink()
        except OSError:
            pass


def main(argv: list[str]) -> int:
    builder, source, out = argv
    path = _build(builder, Path(source)).write(Path(out))
    drop_old(path, path.name.rsplit("-", 3)[0] + "-")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
