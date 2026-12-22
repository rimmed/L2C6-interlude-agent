"""The host: preloads, listens on a Unix socket, forks agents on request and keeps track of them."""

from __future__ import annotations

import json
import logging
import os
import select
import signal
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..config import STATE_DIR
from .child import ChildBoot
from .preload import Preloader

log = logging.getLogger(__name__)

SOCKET = STATE_DIR / "forkhost.sock"
LOG_DIR = STATE_DIR / "logs"
#: how long a stopped agent may take to log out before it is killed
STOP_GRACE_S = 15.0
REQUEST_TIMEOUT_S = 5.0


def account_of(argv: list[str]) -> str | None:
    """The ``--account`` of an agent's command line."""
    for i, arg in enumerate(argv):
        if arg == "--account" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--account="):
            return arg.split("=", 1)[1]
    return None


@dataclass
class Child:
    """An agent forked by the host."""

    account: str
    pid: int
    argv: list[str]
    log: str
    started: float = field(default_factory=time.time)
    returncode: int | None = None
    ended: float | None = None

    def describe(self) -> dict:
        out = {"account": self.account, "pid": self.pid, "alive": self.returncode is None, "log": self.log,
               "returncode": self.returncode, "uptime_s": round((self.ended or time.time()) - self.started, 1)}
        if self.returncode is None:
            out.update(_memory(self.pid))
        return out


def _memory(pid: int) -> dict:
    """RSS / PSS / USS in MB (PSS counts a page shared by n processes as 1/n)."""
    out = {}
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[-1] == "kB":
                out[parts[0].rstrip(":")] = int(parts[1]) / 1024
    except OSError:
        return {}
    return {"rss_mb": round(out.get("Rss", 0), 1), "pss_mb": round(out.get("Pss", 0), 1),
            "uss_mb": round(out.get("Private_Clean", 0) + out.get("Private_Dirty", 0), 1)}


class ForkHost:
    """
    Requests are JSON lines, one per connection, answered with one JSON line ``{"ok": true, ...}`` or
    ``{"ok": false, "error": ...}``: ``spawn {argv, log?}``, ``stop {account | all}``, ``list``, ``ping``, ``shutdown``.
    One thread only, so a fork never copies a lock held by another thread.
    """

    def __init__(self, socket_path: Path | str = SOCKET, preloader: Preloader | None = None,
                 boot: Callable[[str, list[str], Path], ChildBoot] = ChildBoot, log_dir: Path | str = LOG_DIR):
        self.socket_path = Path(socket_path)
        self.preloader = preloader
        self.boot = boot
        self.log_dir = Path(log_dir)
        self.children: dict[str, Child] = {}
        self._server: socket.socket | None = None
        self._conn: socket.socket | None = None
        self._stopping = False

    # ------------------------------------------------------------------
    # The loop
    # ------------------------------------------------------------------

    def serve(self, ready: Callable[[], None] | None = None) -> int:
        if self.preloader is not None:
            self.preloader.load()
        self._listen()
        previous = {sig: signal.signal(sig, self._on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
        log.info("Fork host on %s (pid %d)", self.socket_path, os.getpid())
        if ready is not None:
            ready()
        try:
            while not self._stopping:
                try:
                    readable, _, _ = select.select([self._server], [], [], 1.0)
                except InterruptedError:
                    continue
                if readable:
                    self._accept()
                self.reap()
        finally:
            self.stop_all()
            self._close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
        return 0

    def _listen(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(str(self.socket_path))
                raise RuntimeError(f"a fork host already listens on {self.socket_path}")
            except (ConnectionRefusedError, FileNotFoundError):
                self.socket_path.unlink()  # left by a host that died
            finally:
                probe.close()
        self._server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(self.socket_path))
        self._server.listen(16)

    def _close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
            try:
                self.socket_path.unlink()
            except FileNotFoundError:
                pass

    def _on_signal(self, _signum, _frame) -> None:
        self._stopping = True

    def _accept(self) -> None:
        conn, _ = self._server.accept()
        self._conn = conn
        try:
            conn.settimeout(REQUEST_TIMEOUT_S)
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
            try:
                answer = self.handle(json.loads(data.decode()))
            except (ValueError, UnicodeDecodeError) as exc:
                answer = {"ok": False, "error": f"bad request: {exc}"}
            conn.sendall((json.dumps(answer) + "\n").encode())
        except OSError as exc:
            log.warning("Request failed: %s", exc)
        finally:
            conn.close()
            self._conn = None

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------

    def handle(self, request: dict) -> dict:
        cmd = request.get("cmd")
        try:
            if cmd == "ping":
                return {"ok": True, "pid": os.getpid(), "children": len(self.alive())}
            if cmd == "spawn":
                child = self.spawn(list(request["argv"]), request.get("log"))
                return {"ok": True, **child.describe()}
            if cmd == "stop":
                accounts = list(self.alive()) if request.get("all") else [request["account"]]
                return {"ok": True, "stopped": [a for a in accounts if self.stop(a)]}
            if cmd == "list":
                self.reap()
                return {"ok": True, "children": [c.describe() for c in self.children.values()]}
            if cmd == "shutdown":
                self._stopping = True
                return {"ok": True}
        except (KeyError, TypeError, ValueError) as exc:
            return {"ok": False, "error": f"{cmd}: {exc}"}
        return {"ok": False, "error": f"unknown command {cmd!r}"}

    def alive(self) -> dict[str, Child]:
        return {a: c for a, c in self.children.items() if c.returncode is None}

    def spawn(self, argv: list[str], log_path: str | None = None) -> Child:
        account = account_of(argv)
        if not account:
            raise ValueError("argv has no --account")
        self.reap()
        if account in self.alive():
            raise ValueError(f"{account} is running (pid {self.children[account].pid})")
        path = Path(log_path) if log_path else self.log_dir / f"{account}.log"
        sys.stdout.flush()
        sys.stderr.flush()
        pid = os.fork()
        if pid == 0:  # the agent
            try:
                for sock in (self._conn, self._server):
                    if sock is not None:
                        sock.close()
            finally:
                self.boot(account, argv, path).run()
        child = self.children[account] = Child(account, pid, argv, str(path))
        log.info("Started %s (pid %d), log %s", account, pid, path)
        return child

    def stop(self, account: str, sig: int = signal.SIGTERM) -> bool:
        child = self.children.get(account)
        if child is None or child.returncode is not None:
            return False
        try:
            os.kill(child.pid, sig)
        except ProcessLookupError:
            return False
        return True

    def reap(self) -> None:
        for child in self.children.values():
            if child.returncode is not None:
                continue
            try:
                pid, status = os.waitpid(child.pid, os.WNOHANG)
            except ChildProcessError:
                pid, status = child.pid, 0
            if pid:
                child.returncode = -os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.waitstatus_to_exitcode(status)
                child.ended = time.time()
                log.info("%s (pid %d) exited %s", child.account, child.pid, child.returncode)

    def stop_all(self, grace_s: float = STOP_GRACE_S) -> None:
        """SIGTERM to every agent, SIGKILL to those still there after ``grace_s``."""
        for account in list(self.alive()):
            self.stop(account)
        deadline = time.time() + grace_s
        while self.alive() and time.time() < deadline:
            time.sleep(0.2)
            self.reap()
        for account in list(self.alive()):
            log.warning("%s did not stop: killed", account)
            self.stop(account, signal.SIGKILL)
        deadline = time.time() + 5.0
        while self.alive() and time.time() < deadline:
            time.sleep(0.1)
            self.reap()
