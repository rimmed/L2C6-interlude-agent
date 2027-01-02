"""The site's own memory: once a minute how many were online, for the curves. A small SQLite file."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from .status import StatusBoard

log = logging.getLogger(__name__)

EVERY_S = 60.0
KEEP_DAYS = 400
POINTS = 400
COLUMNS = ("online", "agent", "player", "rl", "offline_shop")


class Sampler:
    def __init__(self, board: StatusBoard, path: Path):
        self.board, self.path = board, path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as c, c:
            c.execute("PRAGMA journal_mode = WAL")
            c.execute(f"CREATE TABLE IF NOT EXISTS online (server TEXT, at INTEGER, {', '.join(f'{k} INTEGER' for k in COLUMNS)}, "
                      "PRIMARY KEY (server, at)) WITHOUT ROWID")
        self._stop = threading.Event()

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def start(self) -> None:
        threading.Thread(target=self._run, name="sampler", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(EVERY_S):
            try:
                self.take(time.time())
            except sqlite3.Error:
                log.exception("A point of the curves is lost")

    def take(self, now: float) -> None:
        """A server that is down is a point with nobody; one whose numbers are unknown is none."""
        rows = [(s["id"], int(now // EVERY_S * EVERY_S), *(0 if s["up"] is False else s["counts"][k] for k in COLUMNS))
                for s in self.board.board["servers"] if s["counts"] or s["up"] is False]
        with closing(self._open()) as c, c:
            c.executemany(f"INSERT OR REPLACE INTO online VALUES ({', '.join(['?'] * (len(COLUMNS) + 2))})", rows)
            c.execute("DELETE FROM online WHERE at < ?", [now - KEEP_DAYS * 86400])

    def curve(self, server: str, hours: float, now: float | None = None) -> dict:
        """At most ``POINTS`` points: the mean of each part of the time."""
        since = (now or time.time()) - hours * 3600
        step = max(int(EVERY_S), int(hours * 3600 / POINTS))
        with closing(self._open()) as c:
            rows = c.execute(f"SELECT at / ? * ? AS t, {', '.join(f'ROUND(AVG({k}), 1)' for k in COLUMNS)} FROM online "
                             "WHERE server = ? AND at >= ? GROUP BY t ORDER BY t", [step, step, server, since]).fetchall()
        return {"step": step, "columns": ["at", *COLUMNS], "rows": rows}
