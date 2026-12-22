"""The other end of the host's socket."""

from __future__ import annotations

import json
import socket
import time
from pathlib import Path

from .host import SOCKET


class ForkHostError(RuntimeError):
    """No host, or the host refused the request."""


class ForkHostClient:
    """Sends one request per connection (see :class:`~l2_agent.forkhost.host.ForkHost`)."""

    def __init__(self, socket_path: Path | str = SOCKET, timeout: float = 10.0):
        self.socket_path = Path(socket_path)
        self.timeout = timeout

    def request(self, payload: dict) -> dict:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(self.timeout)
            try:
                sock.connect(str(self.socket_path))
            except (FileNotFoundError, ConnectionRefusedError) as exc:
                raise ForkHostError(f"no fork host on {self.socket_path}") from exc
            sock.sendall((json.dumps(payload) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        if not data:
            raise ForkHostError("the fork host closed the connection without an answer")
        answer = json.loads(data.decode())
        if not answer.get("ok"):
            raise ForkHostError(answer.get("error", "failed"))
        return answer

    def ping(self) -> bool:
        try:
            self.request({"cmd": "ping"})
            return True
        except (ForkHostError, OSError):
            return False

    def wait_ready(self, timeout: float = 300.0, every: float = 1.0) -> bool:
        """Wait for a host that is still preloading (about a minute)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.ping():
                return True
            time.sleep(every)
        return False

    def spawn(self, argv: list[str], log: Path | str | None = None) -> dict:
        return self.request({"cmd": "spawn", "argv": list(argv), "log": str(log) if log else None})

    def stop(self, account: str) -> list[str]:
        return self.request({"cmd": "stop", "account": account})["stopped"]

    def stop_all(self) -> list[str]:
        return self.request({"cmd": "stop", "all": True})["stopped"]

    def list(self) -> list[dict]:
        return self.request({"cmd": "list"})["children"]

    def shutdown(self) -> None:
        self.request({"cmd": "shutdown"})
