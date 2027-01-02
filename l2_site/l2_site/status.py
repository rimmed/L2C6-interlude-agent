"""What runs: ports, databases, the exporter and the agents' machines. A thread looks every few seconds, the pages read."""

from __future__ import annotations

import logging
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from .agentdb import AgentDb
from .config import Probe
from .db import DbAway
from .world import World

log = logging.getLogger(__name__)

EVERY_S = 15.0
CONNECT_S = 2.0
#: the exporter's first answer comes before the first look
FIRST_S = 1.0


def answers(probe: Probe) -> tuple[bool, float]:
    """Whether the port takes a connection, and in how many milliseconds. Nothing is sent: the game sees no login."""
    began = time.monotonic()
    try:
        socket.create_connection((probe.host, probe.port), CONNECT_S).close()
        return True, round((time.monotonic() - began) * 1000, 1)
    except OSError:
        return False, 0.0


class StatusBoard:
    def __init__(self, worlds: dict[str, World], login: tuple[Probe, ...], agents: AgentDb | None,
                 look: Callable[[Probe], tuple[bool, float]] = answers, clock: Callable[[], float] = time.time):
        self.worlds, self.login, self.agents, self._look, self._clock = worlds, login, agents, look, clock
        #: empty: none play here
        self.agents_server = next((w.config.id for w in worlds.values() if w.agents), "")
        self.board: dict = {"at": 0.0, "agents_server": self.agents_server, "login": {"up": None, "ports": []}, "servers": [], "agents": None}
        #: name of a thing -> (is it up, since when the site sees it so)
        self._since: dict[str, tuple[bool | None, float]] = {}
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="status-board", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        self._stop.wait(FIRST_S)
        while True:
            try:
                self.look()
            except Exception:  # the board must go on whatever one look met
                log.exception("The look at the servers failed")
            if self._stop.wait(EVERY_S):
                return

    def _seen(self, key: str, up: bool | None) -> dict:
        was = self._since.get(key)
        if was is None or was[0] != up:
            self._since[key] = (up, self._clock())
        return {"up": up, "since": self._since[key][1]}

    def look(self) -> dict:
        probes = [*self.login, *(p for w in self.worlds.values() for p in w.config.probes)]
        with ThreadPoolExecutor(max(1, len(probes))) as pool:
            found = dict(zip(probes, pool.map(self._look, probes)))

        def ports(of: tuple[Probe, ...], key: str) -> list[dict]:
            return [{"name": p.name, "port": p.port, "ms": found[p][1], **self._seen(f"{key}:{p.name}", found[p][0])} for p in of]

        login = ports(self.login, "login")
        self.board = {
            "agents_server": self.agents_server,
            "at": self._clock(), "login": {**self._seen("login", all(p["up"] for p in login) if login else None), "ports": login},
            "servers": [self._server(w, ports(w.config.probes, w.config.id)) for w in self.worlds.values()],
            "agents": self._agents(),
        }
        return self.board

    def _server(self, w: World, ports: list[dict]) -> dict:
        key, error = w.config.id, ""
        try:
            counts, characters, database = w.counts(), w.cache.get("count", 60.0, w.game.count), True
        except DbAway as e:
            counts, characters, database, error = None, None, False, str(e)
        up = all(p["up"] for p in ports) if ports else w.feed.state == "live" if w.feed.url else None  # None: nothing tells
        return {"id": key, "name": w.config.name, **self._seen(key, up), "ports": ports, "counts": counts, "characters": characters,
                "database": {**self._seen(f"{key}:db", database), "error": error},
                "feed": {"state": w.feed.state, "age": w.age(), "error": w.feed.error}, "java": w.feed.picture.server if up else {}}

    def _agents(self) -> dict | None:
        if self.agents is None:
            return None
        try:
            return {**self._seen("agents:db", True), **self.agents.health()}
        except DbAway as e:
            return {**self._seen("agents:db", False), "error": str(e), "agents": None, "hosts": []}
