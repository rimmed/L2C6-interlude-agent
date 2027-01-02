"""Connections that can only read, and a short memory for what many pages ask."""

from __future__ import annotations

import queue
import re
import threading
import time
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymysql
from pymysql.cursors import DictCursor

#: a query that takes longer is stopped by the database: the game and the agents come first
LONGEST_S = 5
CONNECT_S = 3


class DbAway(Exception):
    """The database does not answer."""


class ReadDb:
    """A few connections, opened when needed. Every session is read only, whatever rights the user has."""

    def __init__(self, options: Path | None, schema: str, size: int = 4, **connect: Any):
        self.schema = schema
        self._connect = {**({"read_default_file": str(options)} if options else {}), **connect}
        self._free: queue.LifoQueue = queue.LifoQueue()
        for _ in range(size):
            self._free.put(None)

    def _open(self):
        return pymysql.connect(**{
            "database": self.schema, "charset": "utf8mb4", "cursorclass": DictCursor, "autocommit": True,
            "connect_timeout": CONNECT_S, "read_timeout": LONGEST_S + 5,
            "init_command": f"SET SESSION tx_read_only = 1, max_statement_time = {LONGEST_S}", **self._connect})

    @staticmethod
    def _alive(c):
        """The connection, if the other side has not closed it meanwhile."""
        try:
            if c is not None:
                c.ping(reconnect=False)
            return c
        except pymysql.err.Error:
            c.close()
            return None

    @contextmanager
    def _connection(self):
        try:
            c = self._free.get(timeout=LONGEST_S)
        except queue.Empty:
            raise DbAway("all connections are busy") from None
        try:
            c = self._alive(c) or self._open()
            yield c
        except (pymysql.err.OperationalError, pymysql.err.InterfaceError) as e:
            if c is not None:
                c.close()
            c = None
            raise DbAway(f"{self.schema}: {e.args[-1] if e.args else e}") from e
        finally:
            self._free.put(c)

    def close(self) -> None:
        """Closes the connections nobody uses; the next question opens one again."""
        taken = []
        while not self._free.empty():
            try:
                taken.append(self._free.get_nowait())
            except queue.Empty:
                break
        for c in taken:
            if c is not None:
                c.close()
            self._free.put(None)

    def rows(self, sql: str, args: Sequence | None = None) -> list[dict]:
        with self._connection() as c, c.cursor() as cursor:
            cursor.execute(sql, args)
            return list(cursor.fetchall())

    def row(self, sql: str, args: Sequence | None = None) -> dict | None:
        return next(iter(self.rows(sql, args)), None)


class Cache:
    """Keeps an answer for some seconds. Who asks for the same thing meanwhile waits for the first."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, most: int = 2000):
        self._clock, self._most = clock, most
        self._kept: dict[Hashable, tuple[float, Any]] = {}
        self._locks: dict[Hashable, threading.Lock] = {}
        self._lock = threading.Lock()
        self._asking: set[Hashable] = set()
        #: two, as the game server answers two at a time
        self._workers = ThreadPoolExecutor(2, "soon")

    def get(self, key: Hashable, seconds: float, make: Callable[[], Any]) -> Any:
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            kept = self._kept.get(key)
            if kept is not None and self._clock() < kept[0]:
                return kept[1]
            value = make()
            with self._lock:
                if len(self._kept) >= self._most:
                    self._tidy()
                self._kept[key] = (self._clock() + seconds, value)
            return value

    def soon(self, key: Hashable, seconds: float, make: Callable[[], Any]) -> Any:
        """What is known now, ``None`` if nothing is. What is missing or old is asked for meanwhile, for the next time."""
        with self._lock:
            kept, asked = self._kept.get(key), key in self._asking
            fresh = kept is not None and self._clock() < kept[0]
            if not fresh and not asked:
                self._asking.add(key)
        if not fresh and not asked:
            self._workers.submit(self._ask, key, seconds, make)
        return kept[1] if kept else None

    def _ask(self, key: Hashable, seconds: float, make: Callable[[], Any]) -> None:
        try:
            self.get(key, seconds, make)
        except DbAway:
            pass
        finally:
            with self._lock:
                self._asking.discard(key)

    def _tidy(self) -> None:
        now = self._clock()
        for key in [k for k, (until, _) in self._kept.items() if until <= now] or list(self._kept)[:self._most // 2]:
            self._kept.pop(key, None)
            self._locks.pop(key, None)


def stamp(value: datetime | None) -> float | None:
    """A time of the agents' schema (UTC without saying so) as seconds since 1970."""
    return value.replace(tzinfo=UTC).timestamp() if value else None


def many(values: Sequence) -> str:
    """The placeholders of an ``IN``."""
    return ", ".join(["%s"] * len(values))


def like(text: str, anywhere: bool = True) -> str:
    """The pattern for names that hold this text, or begin with it."""
    safe = re.sub(r"([\\%_])", r"\\\1", text)
    return f"%{safe}%" if anywhere else f"{safe}%"
