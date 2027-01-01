"""Nobody starts an agent that already plays, here or on another machine: two of it would undo each other's memory."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .base import StoreUnavailable
from .database import Database
from .namebook import NameBook

log = logging.getLogger(__name__)

#: an agent whose service is gone may be started elsewhere after this
LASTS_S = 90.0
RENEW_S = 30.0


class LeaseDesk:
    """The leases of this service's agents. ``host``: this machine."""

    def __init__(self, database: Database, host: str, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.database = database
        self.host = host
        self.clock = clock
        #: agent -> its process
        self.mine: dict[str, int] = {}
        self._lock = threading.Lock()

    def take(self, agent: str, pid: int) -> str:
        """``""`` when the agent is this process's now, else who has it."""
        with self._lock:
            other = self.mine.get(agent)
            if other not in (None, pid):
                return f"process {other} on {self.host}"
            with self.database.transaction() as t:
                number = NameBook(self.clock).agent(t, agent)
                held = t.row("SELECT * FROM agent_lease WHERE agent_id = %s FOR UPDATE", [number])
                now = self.clock().replace(tzinfo=None)
                if held and held["until_at"] > now and held["host"] != self.host:
                    return f"process {held['pid']} on {held['host']}"
                t.insert_all("agent_lease", ("agent_id", "host", "pid", "until_at"),
                             [(number, self.host, pid, now + timedelta(seconds=LASTS_S))], ("host", "pid", "until_at"))
            self.mine[agent] = pid
            return ""

    def give_back(self, agent: str, pid: int) -> None:
        with self._lock:
            if self.mine.get(agent) != pid:
                return
            del self.mine[agent]
            try:
                with self.database.transaction() as t:
                    t.execute("DELETE l FROM agent_lease l JOIN agent a USING (agent_id) "
                              "WHERE a.code = %s AND l.host = %s AND l.pid = %s", [agent, self.host, pid])
            except StoreUnavailable:
                log.info("The lease of %s runs out by itself", agent)

    def renew(self) -> None:
        with self._lock:
            if not self.mine:
                return
            marks = ", ".join(["%s"] * len(self.mine))
            until = self.clock().replace(tzinfo=None) + timedelta(seconds=LASTS_S)
            try:
                with self.database.transaction() as t:
                    t.execute(f"UPDATE agent_lease l JOIN agent a USING (agent_id) SET l.until_at = %s "
                              f"WHERE l.host = %s AND a.code IN ({marks})", [until, self.host, *self.mine])
            except StoreUnavailable:
                pass  # they play on; whoever else wants them needs the database too
