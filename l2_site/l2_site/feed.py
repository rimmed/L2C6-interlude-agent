"""The live picture of one game server: its exporter is asked once a second by a thread, the pages only read the last answer."""

from __future__ import annotations

import gzip
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

POLL_S = 1.0
#: after an error the next try waits longer, up to this
SLOWEST_S = 15.0
#: an older picture is no longer shown as live
STALE_S = 10.0
TIMEOUT_S = 5.0
#: a card does not wait longer for the server
DETAIL_S = 2.0


@dataclass(frozen=True)
class Picture:
    """What the server said last. ``at``: when it made the picture, by its own clock."""

    at: float = 0.0
    received: float = 0.0
    players: dict[int, dict] = field(default_factory=dict)
    server: dict = field(default_factory=dict)


class ServerFeed:
    """``state``: ``off`` (no exporter is set), ``live``, ``stale`` (it was there), ``away`` (it never answered)."""

    def __init__(self, url: str, token: str = "", clock=time.time):
        self.url, self._token, self._clock = url, token, clock
        self.picture = Picture()
        self.error = ""
        self._stop = threading.Event()

    @property
    def state(self) -> str:
        if not self.url:
            return "off"
        if not self.picture.received:
            return "away"
        return "live" if self._clock() - self.picture.received <= STALE_S else "stale"

    @property
    def live(self) -> dict[int, dict] | None:
        """The players by their id, ``None`` when nothing fresh is known."""
        return self.picture.players if self.state == "live" else None

    def start(self) -> None:
        if self.url:
            threading.Thread(target=self._run, name="server-feed", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        wait = 0.0
        while not self._stop.wait(wait):
            wait = POLL_S if self.ask() else min(max(wait, POLL_S) * 2, SLOWEST_S)

    def ask(self) -> bool:
        try:
            self.take(self._fetch(self.url))
        except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as e:
            error = f"{type(e).__name__}: {e}"
            if error != self.error:
                log.warning("No answer of %s: %s", self.url, error)
            self.error = error
            return False
        self.error = ""
        return True

    def detail(self, number: int) -> dict | None:
        """One character in full, asked for now; ``None`` when the server does not tell (it is offline, or an older exporter)."""
        if self.state != "live" or number not in self.picture.players:
            return None
        try:
            return self._fetch(f"{self.url.rstrip('/')}/{number}", DETAIL_S)
        except (OSError, ValueError) as e:
            if getattr(e, "code", 0) != 404:
                log.warning("No detail of %d: %s", number, e)
            return None

    def take(self, raw: dict) -> None:
        players = {int(p["objectId"]): p for p in raw["players"]}
        self.picture = Picture(float(raw["time"]) / 1000, self._clock(), players, raw.get("server") or {})

    def _fetch(self, url: str, timeout: float = TIMEOUT_S) -> dict:
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token}", "Accept-Encoding": "gzip"})
        # the game server stands in the same network: never through a proxy
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
            body = answer.read()
            return json.loads(gzip.decompress(body) if answer.headers.get("Content-Encoding") == "gzip" else body)
