"""
The store service of a machine: the agents' memory over a Unix socket (or TCP), JSON lines both ways.

A request is ``{"id": 7, "m": "save", "kind": "prices", "key": "aden401", "agent": "aden401", "data": {...}}``, the answer
``{"id": 7, "ok": true, "r": ...}`` or ``{"id": 7, "ok": false, "err": "...", "away": true}`` (``away``: ask again later).

======== ======================================================================================
hello    ``agent``, ``pid``: take the agent's lease; answers ``{"taken": "by whom"}`` when it is played already
load     the piece, ``null``: none
save     answered at once, written within a second
commit   answered when it is safe
remove   the same for nothing instead of the piece
append   what happened to the character ``key``; ``part``: [who, number], a part that came already is not taken again
version  changes with every save, ``null``: no such piece
stats    numbers for who looks after it
======== ======================================================================================
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .base import StoreUnavailable
from .lease import RENEW_S, LeaseDesk
from .tablemap import PIECES
from .vault import PasswordVault
from .writequeue import WriteQueue

log = logging.getLogger(__name__)

SOCKET = Path.home() / ".cache" / "l2store" / "store.sock"
#: the longest request: the social memory of an agent is the biggest piece
LINE = 64 << 20
#: so many processes are remembered
PARTS = 20000


class StoreServer:
    """``queue`` is started and stopped with it. ``run`` in the main thread or ``start`` / ``stop`` from a test."""

    def __init__(self, queue: WriteQueue, vault: PasswordVault, leases: LeaseDesk, unix: Path | None = SOCKET,
                 tcp: tuple[str, int] | None = None):
        self.queue = queue
        self.vault = vault
        self.leases = leases
        self.unix = Path(unix) if unix else None
        self.tcp = tcp
        #: a version is good for one life of the service
        self._life = secrets.token_hex(4)
        #: negative: it was removed
        self._versions: dict[tuple[str, str], int] = {}
        #: process -> the number of its last part of the history; who was heard of last stands last
        self._parts: dict[str, int] = {}
        self._pool = ThreadPoolExecutor(4, "asks")
        self._connections: set[asyncio.StreamWriter] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._over: asyncio.Event | None = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self.calls: dict[str, int] = {}
        self.started = time.time()

    # -- answering -----------------------------------------------------------------------------------------------------------

    async def _answer(self, request: dict, mine: dict) -> Any:
        method = request["m"]
        self.calls[method] = self.calls.get(method, 0) + 1
        if method == "hello":
            return await self._hello(request, mine)
        if method == "stats":
            return {**self.queue.counts, "waiting": len(self.queue.waiting), "calls": self.calls,
                    "connections": len(self._connections), "up_s": round(time.time() - self.started)}
        if method == "append":
            return self._append(request)
        kind, key = request["kind"], request["key"]
        if kind not in PIECES or not isinstance(key, str) or not key:
            raise ValueError(f"no such piece: {kind!r}")
        if method == "load":
            return self._open(kind, key, await self._aside(self.queue.load, kind, key))
        if method == "version":
            return await self._version(kind, key)
        if method not in ("save", "commit", "remove"):
            raise ValueError(f"no such method: {method!r}")
        data = self._close(kind, key, request.get("data")) if method != "remove" else None
        if method != "remove" and data is None:
            raise ValueError("nothing to save")
        agent = request.get("agent") or ""
        if method == "save":
            self.queue.save(kind, key, agent, data)
        else:
            await asyncio.wrap_future(self.queue.commit(kind, key, agent, data))
        number = self._versions[kind, key] = abs(self._versions.get((kind, key), 0)) + 1
        if data is None:
            self._versions[kind, key] = -number
            return None
        return f"{self._life}.{number}"

    def _append(self, request: dict) -> None:
        key, rows, (who, number) = request["key"], request["data"], request["part"]
        if not isinstance(key, str) or not key or not isinstance(rows, list):
            raise ValueError("no history")
        if number <= self._parts.pop(who, 0):
            self._parts[who] = number
            return
        self.queue.append(key, request.get("agent") or "", rows)
        self._parts[who] = number
        if len(self._parts) > PARTS:
            del self._parts[next(iter(self._parts))]

    async def _aside(self, call, *args):
        """In a thread: the database takes its time, the others do not wait."""
        return await asyncio.get_running_loop().run_in_executor(self._pool, call, *args)

    async def _version(self, kind: str, key: str) -> str | None:
        number = self._versions.get((kind, key))
        if number is None:
            if await self._aside(self.queue.load, kind, key) is None:
                return None
            number = self._versions.setdefault((kind, key), 0)
        return f"{self._life}.{number}" if number >= 0 else None

    async def _hello(self, request: dict, mine: dict) -> dict:
        agent, pid = request.get("agent"), int(request.get("pid") or 0)
        if agent and pid:
            by = await self._aside(self.leases.take, agent, pid)
            if by:
                return {"taken": by}
            mine[agent] = pid
        return {"life": self._life}

    # the password is plain between the agent and here, and nowhere behind

    def _close(self, kind: str, key: str, data: Any) -> Any:
        if kind != "account" or data is None:
            return data
        secret, version = self.vault.encrypt(data["password"], key)
        return {**data, "password": [secret.hex(), version]}

    def _open(self, kind: str, key: str, data: Any) -> Any:
        if kind != "account" or data is None:
            return data
        secret, version = data["password"]
        return {**data, "password": self.vault.decrypt(bytes.fromhex(secret), version, key)}

    # -- serving -------------------------------------------------------------------------------------------------------------

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        mine: dict[str, int] = {}
        self._connections.add(writer)
        try:
            while line := await reader.readline():
                number = None
                try:
                    request = json.loads(line)
                    number = request.get("id")
                    answer = {"id": number, "ok": True, "r": await self._answer(request, mine)}
                except StoreUnavailable as exc:
                    answer = {"id": number, "ok": False, "err": str(exc), "away": True}
                except Exception as exc:  # noqa: BLE001 - a bad request must not stop the service
                    # never the request itself: it may hold a password
                    log.warning("A request failed: %s", type(exc).__name__)
                    answer = {"id": number, "ok": False, "err": f"{type(exc).__name__}: {exc}"}
                writer.write(json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
                await writer.drain()
        except (ConnectionError, ValueError):
            pass  # gone in the middle, or a line without an end
        finally:
            self._connections.discard(writer)
            writer.close()
            for agent, pid in mine.items():
                self._pool.submit(self.leases.give_back, agent, pid)

    async def _main(self) -> None:
        self._loop, self._over = asyncio.get_running_loop(), asyncio.Event()
        servers = []
        if self.unix is not None:
            self.unix.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.unix.unlink(missing_ok=True)
            servers.append(await asyncio.start_unix_server(self._serve, str(self.unix), limit=LINE, backlog=1024))
            self.unix.chmod(0o600)
        if self.tcp is not None:
            servers.append(await asyncio.start_server(self._serve, *self.tcp, limit=LINE, backlog=1024))
            self.tcp = servers[-1].sockets[0].getsockname()[:2]
        self.queue.start()
        self._ready.set()
        log.info("The store is open")
        while not self._over.is_set():
            try:
                await asyncio.wait_for(self._over.wait(), RENEW_S)
            except TimeoutError:
                await self._aside(self.leases.renew)
        for server in servers:
            server.close()
        for writer in list(self._connections):
            writer.close()
        await asyncio.sleep(0)
        if self.unix is not None:
            self.unix.unlink(missing_ok=True)

    def run(self) -> None:
        """Until :meth:`close`."""
        try:
            asyncio.run(self._main())
        finally:
            self._pool.shutdown()
            self.queue.stop()

    def close(self) -> None:
        if self._loop is not None and self._over is not None:
            try:
                self._loop.call_soon_threadsafe(self._over.set)
            except RuntimeError:
                pass  # closed already

    def start(self) -> StoreServer:
        self._thread = threading.Thread(target=self.run, name="store", daemon=True)
        self._thread.start()
        if not self._ready.wait(10.0):
            raise RuntimeError("the store service did not start")
        return self

    def stop(self) -> None:
        self.close()
        if self._thread is not None:
            self._thread.join(30.0)
