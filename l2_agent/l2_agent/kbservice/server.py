"""
The knowledge service's server: JSON lines over a Unix socket (agents on this machine) and TCP (agents elsewhere).

A request is ``{"id": 17, "m": "spawn_points", "a": {"npc_id": 20120}}``; the answer
``{"id": 17, "ok": true, "r": ..., "v": "kb-..."}`` (``v``: the reference's version, the clients' caches follow it) or
``{"id": 17, "ok": false, "err": "..."}``. A connection may send the next request before the answer came; the answers
keep the order. Run it with ``python -m l2_agent.kbservice serve``.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import socketserver
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import codec
from .store import METHODS, UNCACHED, KbStore

log = logging.getLogger(__name__)

#: answers kept (they are small: a few hundred bytes on average)
CACHE_SIZE = 50_000
#: the longest request line taken (a tool's arguments are the longest)
MAX_LINE = 1 << 20


class KbServer:
    """Serves one :class:`KbStore` on a Unix socket and/or a TCP port, a thread per connection."""

    def __init__(self, store: KbStore, unix: str | Path | None = None, tcp: tuple[str, int] | None = None):
        self.store = store
        self.unix = Path(unix) if unix else None
        self.tcp = tcp
        self.lock = threading.Lock()  # the tables are read by one request at a time (pandas' lazy caches)
        self.cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self.cache_lock = threading.Lock()
        self.calls: dict[str, list[float]] = {}  # method -> [calls, cache hits, seconds]
        self.started = time.time()
        self._servers: list[socketserver.BaseServer] = []
        self._threads: list[threading.Thread] = []
        self._conns: set[socket.socket] = set()

    # -- answering ---------------------------------------------------------------------------------------------------

    def answer(self, line: bytes) -> bytes:
        """The answer line to a request line."""
        rid = None
        try:
            req = json.loads(line)
            rid, method, raw_args = req.get("id"), req.get("m"), req.get("a") or {}
            stat = self.calls.setdefault(str(method), [0, 0, 0.0])
            stat[0] += 1
            if method == "hello":
                return self._ok(rid, {"version": self.store.version, "methods": sorted(METHODS)})
            if method == "stats":
                return self._ok(rid, self.stats())
            if method not in METHODS:
                return codec.dumps({"id": rid, "ok": False, "err": f"unknown method {method!r}"})
            key = (method, json.dumps(raw_args, sort_keys=True, separators=(",", ":")))
            if method not in UNCACHED:
                with self.cache_lock:
                    hit = self.cache.get(key)
                    if hit is not None:
                        self.cache.move_to_end(key)
                        stat[1] += 1
                        return b'{"id":' + json.dumps(rid).encode() + hit
            started = time.perf_counter()
            args = codec.loads(json.dumps(raw_args))
            with self.lock:
                result = getattr(self.store, method)(**args)
            stat[2] += time.perf_counter() - started
            body = codec.dumps({"ok": True, "r": result, "v": self.store.version})
            tail = b"," + body[1:]  # ',"ok":true,...}\n' after the id
            if method not in UNCACHED:
                with self.cache_lock:
                    self.cache[key] = tail
                    if len(self.cache) > CACHE_SIZE:
                        self.cache.popitem(last=False)
            return b'{"id":' + json.dumps(rid).encode() + tail
        except Exception as e:  # noqa: BLE001 - a bad request must not stop the server
            log.warning("Request failed: %s (%s)", e, line[:200])
            return codec.dumps({"id": rid, "ok": False, "err": f"{type(e).__name__}: {e}"})

    def _ok(self, rid, result) -> bytes:
        return codec.dumps({"id": rid, "ok": True, "r": result, "v": self.store.version})

    def stats(self) -> dict:
        return {"uptime_s": round(time.time() - self.started), "cached": len(self.cache),
                "calls": {m: {"n": int(c), "hits": int(h), "s": round(t, 3)} for m, (c, h, t) in sorted(self.calls.items())}}

    # -- serving -----------------------------------------------------------------------------------------------------

    def _handler(self):
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                server._conns.add(self.connection)
                try:
                    self._serve()
                finally:
                    server._conns.discard(self.connection)

            def _serve(self):
                if isinstance(self.connection, socket.socket) and self.connection.family != socket.AF_UNIX:
                    self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                while True:
                    line = self.rfile.readline(MAX_LINE)
                    if not line:
                        return
                    if not line.strip():
                        continue
                    self.wfile.write(server.answer(line))
                    self.wfile.flush()

        return Handler

    def start(self) -> None:
        """Listen in background threads."""
        handler = self._handler()
        if self.unix is not None:
            self.unix.parent.mkdir(parents=True, exist_ok=True)
            if self.unix.exists():
                self.unix.unlink()  # a socket left by a killed server

            class Unix(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
                daemon_threads = True

            srv = Unix(str(self.unix), handler)
            os.chmod(self.unix, 0o660)
            self._servers.append(srv)
            log.info("Listening on %s", self.unix)
        if self.tcp is not None:
            class Tcp(socketserver.ThreadingMixIn, socketserver.TCPServer):
                daemon_threads = True
                allow_reuse_address = True

            srv = Tcp(self.tcp, handler)
            self.tcp = srv.server_address[:2]  # the port when 0 was asked
            self._servers.append(srv)
            log.info("Listening on tcp://%s:%d", *self.tcp)
        for srv in self._servers:
            t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        for srv in self._servers:
            srv.shutdown()
            srv.server_close()
        for conn in list(self._conns):  # the agents see the service gone, as when its process ends
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self.unix is not None and self.unix.exists():
            self.unix.unlink()
        self._servers.clear()
