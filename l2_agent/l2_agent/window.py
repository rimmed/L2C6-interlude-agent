"""
One more game window of an agent process: a character that is online beside the main one (a buffer), served by the
:class:`~l2_agent.pilot.Pilot` from the main window's packet pump without ever waiting itself.

A window reads what arrived (the keep-alive ping goes with it), lets its role take one step (``role.step(now)``: stand,
follow, park, buff) and writes its status now and then. It enters the game on a thread of its own, so the main
window plays on meanwhile; a window that lost its connection enters again later, the others are not touched.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

from . import logctx
from .config import STATE_DIR
from .session import Session, SessionConfig

log = logging.getLogger(__name__)

#: seconds before the next try to enter the game after a failure: doubles each time, up to the last
RETRY_S = (10.0, 20.0, 40.0, 80.0, 160.0, 300.0)
STATUS_EVERY_S = 30.0
DOWN, CONNECTING, UP, LEFT = "down", "connecting", "up", "left"


class Role(Protocol):
    """What a window does each time it is served (``BufferPlay``: follow, park, buff)."""

    def step(self, now: float) -> None: ...


class Stand:
    """The character only stays online where it is."""

    def __init__(self, window: Window):
        self.window = window

    def step(self, now: float) -> None:
        pass

    def describe(self) -> dict:
        return {"role": "stand"}


def _connect(login: SessionConfig) -> Session:
    s = Session(login)
    s.connect()
    return s


class Window:
    """A character of the process beside the main one."""

    def __init__(self, login: SessionConfig, role: Callable[[Window], Role] = Stand, state_dir: Path = STATE_DIR,
                 connect: Callable[[SessionConfig], Session] = _connect, pilot: str = ""):
        self.login = login
        self.make_role = role
        self.role: Role | None = None
        self.state_dir = state_dir
        self.connect = connect
        #: the main window's account: whose window this is
        self.pilot = pilot
        self.session: Session | None = None
        self.state = DOWN
        self.failures = 0
        self.next_try = 0.0
        self.error = ""
        self.logins = 0
        self.lost = 0
        self._status_at = 0.0
        #: what is still true of the character once it has left the game: the player's next session starts from it
        self._last = self._read_last()
        self._thread: threading.Thread | None = None

    @property
    def account(self) -> str:
        return self.login.account

    @property
    def up(self) -> bool:
        return self.state == UP

    # ------------------------------------------------------------------
    # Entering and leaving
    # ------------------------------------------------------------------

    def enter(self, now: float) -> None:
        """Enter the game on a thread: the window is ``up`` when the character is in the world."""
        if self.state != DOWN:
            return
        self.state = CONNECTING
        self._thread = threading.Thread(target=self._enter, name=f"enter-{self.account}", daemon=True)
        self._thread.start()

    def _enter(self) -> None:
        with logctx.playing(self.account):
            try:
                session = self.connect(self.login)
            except Exception as e:  # noqa: BLE001 - any failure: try again later
                self.failures += 1
                self.error = f"{type(e).__name__}: {e}"
                self.next_try = time.time() + RETRY_S[min(self.failures, len(RETRY_S)) - 1]
                log.warning("Could not enter the game (%s): again in %.0f s", self.error, self.next_try - time.time())
                self.state = DOWN
                return
            self.session = session
            self.role = self.make_role(self)
            self.failures, self.error = 0, ""
            self.logins += 1
            self.state = UP  # last: the pilot serves it from now on
            log.info("Window of %s is up beside %s", self.account, self.pilot or "nobody")

    def leave(self) -> None:
        """Leave the game (the Logout button)."""
        if self._thread is not None and self.state == CONNECTING:
            self._thread.join(timeout=40.0)
        if self.session is not None:
            with logctx.playing(self.account):
                try:
                    self.session.leave()
                except (ConnectionError, OSError, ValueError):
                    self.session.close()
        self.session = None
        self.state = LEFT
        self._status(time.time())

    def _lost(self, error: Exception, now: float) -> None:
        log.warning("Window of %s lost its connection (%s): enters again", self.account, error)
        if self.session is not None:
            self.session.close()
        self.session, self.role = None, None
        self.lost += 1
        self.failures = 1
        self.error = f"{type(error).__name__}: {error}"
        self.next_try = now + RETRY_S[0]
        self.state = DOWN

    # ------------------------------------------------------------------
    # Serving
    # ------------------------------------------------------------------

    def serve(self, now: float) -> None:
        """Read what arrived and let the role take a step; never waits."""
        if self.state != UP:
            return
        with logctx.playing(self.account):
            try:
                self.session.pump(0.0)
                self.role.step(now)
            except (ConnectionError, OSError, ValueError) as e:
                self._lost(e, now)
                return
            if now - self._status_at >= STATUS_EVERY_S:
                self._status(now)

    @property
    def status_path(self) -> Path:
        return self.state_dir / "status" / f"{self.account}.json"

    def _read_last(self) -> dict:
        try:
            kept = json.loads(self.status_path.read_text(encoding="utf-8"))
            return {k: kept[k] for k in ("name", "class_id", "level", "position") if k in kept}
        except (OSError, ValueError, TypeError):
            return {}

    def _status(self, now: float) -> None:
        self._status_at = now
        status = {"account": self.account, "pilot": self.pilot, "window": self.state, "time": now,
                  "logins": self.logins, "lost": self.lost, "error": self.error}
        s = self.session
        if s is not None and s.world is not None and s.conn is not None:
            char = s.char
            if char.level:  # the character is there, not only the connection
                self._last = {"name": s.conn.character_name, "class_id": char.class_id, "level": char.level,
                              "position": list(s.position)}
            status.update(hp=[round(char.cur_hp), char.max_hp], mp=[round(char.cur_mp), char.max_mp],
                          party=bool(s.party), dead=bool(s.world.dead))
        status.update(self._last)
        if self.role is not None and hasattr(self.role, "describe"):
            status.update(self.role.describe())
        path = self.status_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(status))
        tmp.replace(path)
