"""
The connections to the agents' schema in MariaDB. Only the store service and the tools run by hand import this, never an
agent (``tests/test_imports.py``).

Who it is and the password stand in an option file (``[client]`` with host, user, password), as the ``mariadb`` program
reads it: neither is ever on a command line or in a log.
"""

from __future__ import annotations

import queue
import re
import threading
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pymysql
from pymysql.constants import CLIENT
from pymysql.cursors import DictCursor, SSDictCursor

from .base import StoreUnavailable

SCHEMA = "aden_agents"
OPTIONS = Path.home() / ".config" / "aden-db"
CONNECT_S, READ_S, WRITE_S = 5, 60, 60
#: how long one waits for a free connection
FREE_S = 30.0
#: rows in one INSERT
ROWS = 500
#: the server is not there, turns us away or has gone: what was asked may be asked again later
GONE = {1040, 1053, 1077, 1079, 1080, 1152, 1203, 1226, 1927, 2002, 2003, 2006, 2013, 2055}
#: two writers met: the same again at once does
AGAIN = {1205, 1213}
NAME = re.compile(r"[a-z_][a-z0-9_]*\Z")


def name(word: str) -> str:
    """A table or a column for an SQL text; they come from the code alone, and this makes sure of it."""
    if not NAME.match(word):
        raise ValueError(f"no name for a table or a column: {word!r}")
    return f"`{word}`"


class Transaction:
    """What can be done in one; its changes are there together or not at all."""

    def __init__(self, connection):
        self.connection = connection

    def rows(self, sql: str, args: Sequence | None = None) -> list[dict]:
        with self.connection.cursor() as c:
            c.execute(sql, args)
            return list(c.fetchall())

    def stream(self, sql: str, size: int) -> Iterator[list[dict]]:
        """So many rows at a time, for more of them than the memory holds. Nothing else may be asked meanwhile."""
        with self.connection.cursor(SSDictCursor) as c:
            c.execute(sql)
            while part := c.fetchmany(size):
                yield list(part)

    def row(self, sql: str, args: Sequence | None = None) -> dict | None:
        return next(iter(self.rows(sql, args)), None)

    def execute(self, sql: str, args: Sequence | None = None) -> int:
        """How many rows it touched."""
        with self.connection.cursor() as c:
            return c.execute(sql, args)

    def insert(self, table: str, row: dict[str, Any]) -> int:
        """The number the row was given."""
        columns = ", ".join(map(name, row))
        with self.connection.cursor() as c:
            c.execute(f"INSERT INTO {name(table)} ({columns}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))
            return c.lastrowid

    def insert_numbered(self, table: str, columns: Sequence[str], rows: list[Sequence]) -> list[int]:
        """Rows that the table numbers itself; their numbers (InnoDB gives those of one INSERT in a row)."""
        out, one = [], f"({', '.join(['%s'] * len(columns))})"
        sql = f"INSERT INTO {name(table)} ({', '.join(map(name, columns))}) VALUES "
        with self.connection.cursor() as c:
            for at in range(0, len(rows), ROWS):
                part = rows[at:at + ROWS]
                c.execute(sql + ", ".join([one] * len(part)), [v for row in part for v in row])
                out += range(c.lastrowid, c.lastrowid + len(part))
        return out

    def delete(self, table: str, columns: Sequence[str], keys: list[tuple]) -> None:
        """The rows with these keys."""
        one = f"({', '.join(['%s'] * len(columns))})"
        for at in range(0, len(keys), ROWS):
            part = keys[at:at + ROWS]
            self.execute(f"DELETE FROM {name(table)} WHERE ({', '.join(map(name, columns))}) IN "
                         f"({', '.join([one] * len(part))})", [v for key in part for v in key])

    def insert_all(self, table: str, columns: Sequence[str], rows: Iterable[Sequence], update: Sequence[str] = ()) -> int:
        """Many rows in few round trips; where the key is there already, the columns ``update`` are overwritten."""
        rows = list(rows)
        one = f"({', '.join(['%s'] * len(columns))})"
        sql = f"INSERT INTO {name(table)} ({', '.join(map(name, columns))}) VALUES "
        tail = ""
        if update:
            tail = " ON DUPLICATE KEY UPDATE " + ", ".join(f"{name(c)} = VALUES({name(c)})" for c in update)
        with self.connection.cursor() as c:
            for at in range(0, len(rows), ROWS):
                part = rows[at:at + ROWS]
                c.execute(sql + ", ".join([one] * len(part)) + tail, [v for row in part for v in row])
        return len(rows)


class Database:
    """A pool of connections; each is opened when it is needed first and opened anew after the server was away."""

    def __init__(self, options: Path | None = None, schema: str | None = SCHEMA, size: int = 8, **connect):
        """``options``: the option file; ``connect`` goes to ``pymysql.connect`` (tests: a socket, a user)."""
        self.schema = schema
        self._connect = dict(connect)
        if options is not None:
            self._connect["read_default_file"] = str(options)
        self._free: queue.LifoQueue = queue.LifoQueue()
        for _ in range(size):
            self._free.put(None)
        self._closed = threading.Event()

    def _open(self):
        return pymysql.connect(**{
            "database": self.schema, "charset": "utf8mb4", "cursorclass": DictCursor, "autocommit": False,
            "connect_timeout": CONNECT_S, "read_timeout": READ_S, "write_timeout": WRITE_S,
            "client_flag": CLIENT.FOUND_ROWS, "init_command": "SET time_zone = '+00:00'", **self._connect})

    @contextmanager
    def transaction(self) -> Iterator[Transaction]:
        """Committed at the end, rolled back by an exception; :class:`StoreUnavailable` when the server is away."""
        if self._closed.is_set():
            raise StoreUnavailable("closed")
        try:
            connection = self._free.get(timeout=FREE_S)
        except queue.Empty:
            raise StoreUnavailable("all connections are busy") from None
        sound = False
        try:
            if connection is not None and not _alive(connection):
                _close(connection)
                connection = None
            if connection is None:
                connection = self._open()
            yield Transaction(connection)
            connection.commit()
            sound = True
        except (pymysql.err.OperationalError, pymysql.err.InterfaceError, pymysql.err.InternalError) as exc:
            code = exc.args[0] if exc.args else 0
            if code in GONE or isinstance(exc, pymysql.err.InterfaceError):
                raise StoreUnavailable(f"the database is away ({code})") from exc
            raise
        finally:
            if not sound and connection is not None:
                try:
                    connection.rollback()
                except Exception:  # noqa: BLE001 - it is thrown away, whatever is wrong with it
                    _close(connection)
                    connection = None
            if self._closed.is_set() and connection is not None:
                _close(connection)
                connection = None
            self._free.put(connection)

    def close(self) -> None:
        self._closed.set()
        while True:
            try:
                connection = self._free.get_nowait()
            except queue.Empty:
                return
            if connection is not None:
                _close(connection)


def _alive(connection) -> bool:
    try:
        connection.ping(reconnect=False)
    except (pymysql.err.Error, OSError):
        return False
    return True


def _close(connection) -> None:
    try:
        connection.close()
    except pymysql.err.Error:
        pass


def may_repeat(exc: Exception) -> bool:
    """Two writers met and this one was sent back: the whole transaction can be done again at once."""
    return isinstance(exc, pymysql.err.OperationalError) and bool(exc.args) and exc.args[0] in AGAIN
