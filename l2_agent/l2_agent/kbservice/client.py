"""
The knowledge service's client: one connection per process, answers cached, never blocking long.

The address is ``L2_KB`` (``unix:///path/kb.sock`` or ``tcp://host:port``), by default the Unix socket of this
machine's service (:data:`DEFAULT_SOCKET`). When the service does not answer (not started, restarted, the network),
:meth:`KbClient.call` raises :class:`KbUnavailable` at once - from a cached answer it still answers - and tries again
after 1, 2, 4 ... 30 s; the play goes on without what it asked (:class:`l2_agent.knowledge.Knowledge`).
"""

from __future__ import annotations

import json
import logging
import os
import random
import socket
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import codec

log = logging.getLogger(__name__)

DEFAULT_SOCKET = Path.home() / ".cache" / "l2kb" / "kb.sock"
#: seconds an answer may take (a first big answer is built in the service once)
TIMEOUT_S = 2.0
SLOW_TIMEOUT_S = {"localref": 60.0, "gatekeepers": 60.0, "signs_dungeons": 60.0, "tool": 30.0}
#: the longest wait before the next try to connect
RETRY_MAX_S = 30.0
CACHE_SIZE = 20_000
#: big answers whose caller keeps them itself
NOT_KEPT = frozenset({"localref"})


class KbUnavailable(RuntimeError):
    """The service did not answer (and the answer was not cached)."""


def address() -> str:
    return os.environ.get("L2_KB") or f"unix://{DEFAULT_SOCKET}"


class KbClient:
    """Calls the service's methods (:data:`l2_agent.kbservice.store.METHODS`)."""

    def __init__(self, addr: str | None = None, timeout: float = TIMEOUT_S, cache_size: int = CACHE_SIZE,
                 name: str = ""):
        self.addr = addr or address()
        self.timeout = timeout
        self.cache_size = cache_size
        self.name = name or f"pid {os.getpid()}"
        self.cache: OrderedDict[tuple[str, str], Any] = OrderedDict()
        self.version: str | None = None
        self.lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._file = None
        self._next_id = 0
        self._retry_at = 0.0
        self._backoff = 1.0
        self._was_up: bool | None = None
        self.calls = self.hits = self.failures = 0

    # -- the connection -----------------------------------------------------------------------------------------------

    def _connect(self) -> None:
        if self.addr.startswith("unix://"):
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            target: Any = self.addr[len("unix://"):]
        elif self.addr.startswith("tcp://"):
            host, port = self.addr[len("tcp://"):].rsplit(":", 1)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            target = (host, int(port))
        else:
            raise ValueError(f"L2_KB: unix:///path or tcp://host:port, not {self.addr!r}")
        sock.settimeout(self.timeout)
        try:
            sock.connect(target)
        except OSError:
            sock.close()
            raise
        self._sock, self._file = sock, sock.makefile("rb")
        hello = self._request("hello", {"client": self.name}, self.timeout)
        self._set_version(hello["version"])

    def _set_version(self, version: str) -> None:
        if self.version is not None and version != self.version:
            log.info("Knowledge service: the reference changed (%s -> %s), cache dropped", self.version, version)
            self.cache.clear()
        self.version = version

    def _drop(self) -> None:
        for f in (self._file, self._sock):
            try:
                if f is not None:
                    f.close()
            except OSError:
                pass
        self._sock = self._file = None

    def _down(self, why: str) -> None:
        self._drop()
        self.failures += 1
        self._retry_at = time.monotonic() + self._backoff * random.uniform(0.8, 1.2)
        self._backoff = min(self._backoff * 2, RETRY_MAX_S)
        if self._was_up is not False:
            log.warning("Knowledge service %s unavailable (%s): playing on without it", self.addr, why)
        self._was_up = False

    def _up(self) -> None:
        self._backoff = 1.0
        if self._was_up is False:
            log.info("Knowledge service %s is back", self.addr)
        self._was_up = True

    def _request(self, method: str, args: dict, timeout: float) -> Any:
        self._next_id += 1
        rid = self._next_id
        self._sock.settimeout(timeout)
        self._sock.sendall(json.dumps({"id": rid, "m": method, "a": json.loads(codec.dumps(args))},
                                      separators=(",", ":")).encode() + b"\n")
        line = self._file.readline()
        if not line:
            raise ConnectionError("closed by the service")
        answer = codec.loads(line)
        if answer.get("id") != rid:
            raise ConnectionError(f"answer {answer.get('id')} to request {rid}")
        if not answer.get("ok"):
            raise KbError(answer.get("err", "error"))
        if "v" in answer and answer["v"] != self.version:
            self._set_version(answer["v"])
        return answer["r"]

    # -- calls -------------------------------------------------------------------------------------------------------

    @property
    def available(self) -> bool:
        """Connected, or due to try again."""
        return self._sock is not None or time.monotonic() >= self._retry_at

    def current_version(self) -> str:
        """The version of the reference the service has (:class:`KbUnavailable`)."""
        with self.lock:
            self._ensure_connected("version")
            return self.version

    def _ensure_connected(self, method: str) -> None:
        if self._sock is not None:
            return
        if time.monotonic() < self._retry_at:
            raise KbUnavailable(f"{method}: the service is down (next try in {self._retry_at - time.monotonic():.0f} s)")
        try:
            self._connect()
        except (OSError, ValueError, ConnectionError, KbError) as e:
            self._down(f"connect: {e}")
            raise KbUnavailable(f"{method}: {e}") from e
        self._up()

    def call(self, method: str, **args) -> Any:
        """The service's answer to ``method(**args)``: from the cache, else asked (:class:`KbUnavailable`)."""
        key = (method, codec.dumps(args).decode())
        with self.lock:
            self.calls += 1
            if key in self.cache:
                self.cache.move_to_end(key)
                self.hits += 1
                return self.cache[key]
            self._ensure_connected(method)
            try:
                result = self._request(method, args, SLOW_TIMEOUT_S.get(method, self.timeout))
            except KbError:
                raise
            except (OSError, ConnectionError, ValueError) as e:
                self._down(f"{method}: {e}")
                raise KbUnavailable(f"{method}: {e}") from e
            if method in NOT_KEPT:
                return result
            self.cache[key] = result
            if len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
            return result

    def stats(self) -> dict:
        return {"calls": self.calls, "hits": self.hits, "failures": self.failures, "cached": len(self.cache),
                "connected": self._sock is not None}

    def close(self) -> None:
        with self.lock:
            self._drop()


class KbError(RuntimeError):
    """The service answered with an error (a bad method or arguments): a bug, not an outage."""
