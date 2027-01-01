"""
The store of an agent whose memory is in the database: it talks to the service of its machine (:mod:`.server`).

``save`` only puts the piece down; a thread sends it, and of a piece saved several times meanwhile the last. So the play
never waits for the service. ``load`` does wait, however long it takes: a player without its memory would begin a new
life.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import threading
import time
from typing import Any

from .base import Store
from .tablekinds import OF_CHARACTER

log = logging.getLogger(__name__)

#: seconds an answer may take, and between two tries: the first, the longest
ANSWER_S, AGAIN_S, AGAIN_MOST_S = 30.0, 0.5, 15.0
#: how long the play waits for a piece to be safe; an account is waited for until it is
COMMIT_S = 10.0
#: at the end of the process: to send what is left
LAST_S = 20.0
VERSION_S = 30.0
#: rows of the history that wait while the service is away; then the oldest events go, never a deal or a milestone
HISTORY = 5000


class AgentTaken(RuntimeError):
    """Somebody plays this agent already."""


class Refused(ValueError):
    """The service will not have it, now or later."""


class StoreClient(Store):
    """``agent``: whose process this is, "" for one that looks after many (the society)."""

    def __init__(self, address: str, agent: str = ""):
        self.address = address
        self.agent = agent
        #: pieces to send, in the order they were saved first
        self._outbox: dict[tuple[str, str], Any] = {}
        self._versions: dict[tuple[str, str], Any] = {}
        #: when the service was asked for it last
        self._version_at: dict[tuple[str, str], float] = {}
        #: what happened: (account, row)
        self._told: list[tuple[str, Any]] = []
        #: the rows under way with their number, so that the service takes none twice: (number, account, rows)
        self._telling: tuple[int, str, list] | None = None
        self._parts, self._name = 0, secrets.token_hex(8)
        self._same: dict[str, str] = {}
        self._lock = threading.Lock()
        #: one request at a time on the connection
        self._line = threading.RLock()
        self._socket: socket.socket | None = None
        self._file = None
        self._number = 0
        self._was_up = True
        self._retry_at, self._again = 0.0, AGAIN_S
        self._wake, self._closed = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._send_all, name="store", daemon=True)
        self._thread.start()

    def same(self, name: str, account: str) -> None:
        """A character's pieces that go by the player's name are those of ``account``."""
        if name != account:
            self._same[name] = account

    # -- Store ---------------------------------------------------------------------------------------------------------------

    def _key(self, kind: str, key: str) -> str:
        return self._same.get(key, key) if kind in OF_CHARACTER else key

    def load(self, kind: str, key: str) -> Any | None:
        key = self._key(kind, key)
        while True:
            try:
                with self._line:
                    self._send_one((kind, key))
                    return self._ask("load", kind=kind, key=key)
            except ConnectionError as exc:
                self._wait(exc)

    def save(self, kind: str, key: str, data: Any) -> None:
        # as JSON at once: the caller goes on changing it
        text = json.dumps(data, ensure_ascii=False, default=str)
        with self._lock:
            self._outbox[kind, self._key(kind, key)] = text
        self._wake.set()

    def commit(self, kind: str, key: str, data: Any) -> None:
        key = self._key(kind, key)
        until = time.monotonic() + COMMIT_S
        with self._lock:
            self._outbox.pop((kind, key), None)
        while True:
            try:
                with self._line:
                    self._versions[kind, key] = self._ask("commit", kind=kind, key=key, agent=self.agent or key, data=data)
                return
            except ConnectionError as exc:
                if kind != "account" and time.monotonic() > until:
                    log.warning("%s of %s is not safe yet, the play goes on", kind, key)
                    self.save(kind, key, data)
                    return
                self._wait(exc)

    def remove(self, kind: str, key: str) -> None:
        with self._lock:
            self._outbox[kind, self._key(kind, key)] = None
        self._wake.set()

    history = True

    def append(self, account: str, rows: list) -> None:
        with self._lock:
            self._told += [(account, row) for row in rows]
            if len(self._told) > HISTORY:
                spare = len(self._told) - HISTORY * 9 // 10
                kept = []
                for account_row in self._told:
                    if spare > 0 and account_row[1][0] == "event":
                        spare -= 1
                    else:
                        kept.append(account_row)
                self._told = kept
        self._wake.set()

    def version(self, kind: str, key: str) -> Any | None:
        """
        While the service is away: as it was last, so nobody reads anew what cannot be read. The change of another process is
        seen after :data:`VERSION_S`: some ask every two seconds.
        """
        record = kind, self._key(kind, key)
        with self._lock:
            waits = record in self._outbox
        if not waits and record in self._versions and time.monotonic() - self._version_at.get(record, -VERSION_S) < VERSION_S:
            return self._versions[record]
        if record not in self._versions and not self._up():
            self._wait_up()
        try:
            with self._line:
                if self._up():
                    self._send_one(record)
                    self._versions[record] = self._ask("version", kind=record[0], key=record[1])
                    self._version_at[record] = time.monotonic()
        except ConnectionError:
            pass
        return self._versions.get(record)

    # -- sending -------------------------------------------------------------------------------------------------------------

    def _send_one(self, record: tuple[str, str]) -> None:
        """Nothing may be read before what was written of it is there."""
        with self._lock:
            if record not in self._outbox:
                return
            text = self._outbox.pop(record)
        kind, key = record
        try:
            if text is None:
                self._ask("remove", kind=kind, key=key, agent=self.agent or key)
                self._versions[record] = None
            else:
                self._versions[record] = self._ask("save", text, kind=kind, key=key, agent=self.agent or key)
        except ConnectionError:
            with self._lock:
                self._outbox.setdefault(record, text)
            raise
        except Refused as exc:
            log.error("%s of %s was not taken: %s", kind, key, exc)

    def _tell(self) -> None:
        """Send the history that waits, each time of one character."""
        while True:
            with self._line:
                with self._lock:
                    if self._telling is None:
                        if not self._told:
                            return
                        account = self._told[0][0]
                        self._parts += 1
                        self._telling = self._parts, account, [row for a, row in self._told if a == account]
                        self._told = [(a, row) for a, row in self._told if a != account]
                number, account, rows = self._telling
                try:
                    self._ask("append", key=account, agent=self.agent or account, data=rows, part=[self._name, number])
                except Refused as exc:
                    log.error("The history of %s was not taken: %s", account, exc)
                self._telling = None

    def _waiting(self) -> bool:
        return bool(self._outbox or self._told or self._telling)

    def _send_all(self) -> None:
        while not self._closed.is_set():
            self._wake.wait()
            self._wake.clear()
            while self._waiting() and not self._closed.is_set():
                try:
                    self._send_some()
                except ConnectionError as exc:
                    self._wait(exc)
                except AgentTaken as exc:  # the service was away, and somebody else came first
                    log.error("%s", exc)
                    self._failed()
                    self._wait(exc)

    def _send_some(self) -> None:
        with self._lock:
            records = list(self._outbox)
        for record in records:
            with self._line:
                self._send_one(record)
        self._tell()

    def close(self, last_s: float = LAST_S) -> bool:
        """Send what is left; whether all of it went."""
        until = time.monotonic() + last_s
        self._closed.set()
        self._wake.set()
        while self._waiting() and time.monotonic() < until:
            try:
                self._send_some()
            except ConnectionError:
                time.sleep(AGAIN_S)
                self._retry_at = 0.0
        if self._outbox:
            log.error("The store is away: the last changes of %s are lost", ", ".join(f"{k} of {w}" for k, w in self._outbox))
        if self._told or self._telling:
            log.error("The store is away: %d rows of the history are lost",
                      len(self._told) + len(self._telling[2] if self._telling else ()))
        with self._line:
            self._hang_up()
        return not self._waiting()

    # -- the connection ------------------------------------------------------------------------------------------------------

    def _up(self) -> bool:
        return self._socket is not None or time.monotonic() >= self._retry_at

    def _wait(self, exc: Exception) -> None:
        if self._was_up:
            log.warning("The store is away (%s)", exc)
            self._was_up = False
        self._closed.wait(max(0.05, self._retry_at - time.monotonic()))

    def _wait_up(self) -> None:
        while not self._up():
            time.sleep(0.05)

    def _connect(self) -> None:
        if time.monotonic() < self._retry_at:
            raise ConnectionError("not tried again yet")
        try:
            if self.address.startswith("unix://"):
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                where: Any = self.address[len("unix://"):]
            else:
                host, port = self.address.removeprefix("tcp://").rsplit(":", 1)
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                where = (host, int(port))
            s.settimeout(ANSWER_S)
            s.connect(where)
        except OSError as exc:
            s.close()
            self._failed()
            raise ConnectionError(str(exc)) from exc
        self._socket, self._file = s, s.makefile("rb")
        answer = self._exchange("hello", None, {"agent": self.agent, "pid": os.getpid() if self.agent else 0})
        if "taken" in answer:
            self._hang_up()
            raise AgentTaken(f"{self.agent} is played already: {answer['taken']}")
        self._again = AGAIN_S
        if not self._was_up:
            log.info("The store is back")
            self._was_up = True

    def _hang_up(self) -> None:
        for end in (self._file, self._socket):
            if end is not None:
                end.close()
        self._socket = self._file = None

    def _failed(self) -> None:
        self._hang_up()
        self._retry_at = time.monotonic() + self._again
        self._again = min(self._again * 2, AGAIN_MOST_S)

    def _ask(self, method: str, text: str | None = None, **fields) -> Any:
        """``ConnectionError``: the service or its database is away."""
        if self._socket is None:
            self._connect()
        return self._exchange(method, text, fields)

    def _exchange(self, method: str, text: str | None, fields: dict) -> Any:
        """``text``: the piece, if it is JSON already."""
        self._number += 1
        request = json.dumps({"id": self._number, "m": method, **fields}, ensure_ascii=False, default=str)
        if text is not None:
            request = f'{request[:-1]}, "data": {text}}}'
        try:
            self._socket.sendall(request.encode() + b"\n")
            line = self._file.readline()
            if not line.endswith(b"\n"):
                raise ConnectionError("closed by the service")
            answer = json.loads(line)
            if answer["id"] != self._number:
                raise ConnectionError("an answer to something else")
        except (OSError, ValueError) as exc:
            self._failed()
            raise ConnectionError(str(exc)) from exc
        if answer["ok"]:
            return answer["r"]
        if answer.get("away"):
            self._failed()
            raise ConnectionError(answer["err"])
        raise Refused(answer["err"])
