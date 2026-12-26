"""
The end of a playing session for one agent (:class:`SessionPlan`): when the player behind it has had enough, it says
goodbye to its party, takes its loot to a market, leaves an offline store there and is gone; without anything to sell,
or when the way or the store fails, it just logs out. Who enters the game in its place is the supervisor's business
(:mod:`l2_agent.longrun.supervisor`): it sees only that the process has ended.

    playing -> goodbye -> market -> store -> out
"""

from __future__ import annotations

import itertools
import random
import time

#: how much one evening differs from another (of the persona's stamina)
SPREAD = 0.2
#: as tired as this it ends, whatever was planned
TIRED = 1.0
#: an agent that comes back within this time after a crash goes on with its session
SAME_SESSION_S = 900.0
#: the goodbye, the way to the market, the store and the logout are waited for so long
GOODBYE_S, MARKET_S, STORE_S, OUT_S = 180.0, 1500.0, 240.0, 90.0
PLAYING, GOODBYE, MARKET, STORE, OUT = "playing", "goodbye", "market", "store", "out"

_ids = itertools.count(1)


class SessionPlan:
    """One agent's session; ``scale``: the length of the sessions against the persona's stamina (short test runs)."""

    def __init__(self, persona, rng: random.Random | None = None, scale: float = 1.0):
        self.persona = persona
        self.rng = rng or random.Random()
        self.scale = scale
        self.state = ""
        self.since = self.ends_at = self._seen = 0.0
        self._waits = ""  # the id of the command whose end is waited for

    @property
    def ending(self) -> bool:
        """It is going home: no new party, no new plans."""
        return self.state not in ("", PLAYING)

    def begin(self, now: float) -> None:
        hours = float(self.persona.stamina_h) * self.scale * self.rng.lognormvariate(0.0, SPREAD)
        self.state, self.since, self.ends_at, self._waits = PLAYING, now, now + hours * 3600.0, ""

    def event(self, e: dict, now: float) -> None:
        kind = e.get("kind")
        if kind == "agent_started" and (self.state == OUT or now - self._seen > SAME_SESSION_S):
            self.begin(now)
        elif kind in ("directive_done", "directive_failed") and self._waits and e.get("id") == self._waits:
            self._next(kind == "directive_done", now)

    def step(self, status: dict, now: float) -> list[dict]:
        """The commands that are due; ``status`` must be a fresh one."""
        if not self.state:
            self.begin(now)
        self._seen = now
        if status.get("dead"):
            return []  # up again first
        if self.state == PLAYING:
            tired = self.scale >= 1.0 and float((status.get("mood") or {}).get("fatigue") or 0.0) >= TIRED
            if now < self.ends_at and not tired:
                return []
            self._go(GOODBYE, now)
        if self.state == GOODBYE:
            if status.get("party"):  # the party search says the words and leaves
                if now - self.since < GOODBYE_S:
                    return []
                return [self._command("leave_party", "the session is over")] if self._again(now) else []
            self._go(MARKET if (status.get("market") or {}).get("goods") else OUT, now)
        if self.state == MARKET:
            return self._once("to_market", MARKET_S, now)
        if self.state == STORE:
            return self._once("offline_shop", STORE_S, now)
        return [self._command("log_out", "the session is over")] if self._again(now) else []

    # ------------------------------------------------------------------

    def _go(self, state: str, now: float) -> None:
        self.state, self.since, self._waits, self._sent_at = state, now, "", 0.0

    def _once(self, kind: str, wait_s: float, now: float) -> list[dict]:
        if not self._waits:
            command = self._command(kind, "the session is over", ttl=wait_s)
            self._waits = command["id"]
            return [command]
        if now - self.since > wait_s:
            self._next(False, now)
        return []

    def _next(self, ok: bool, now: float) -> None:
        """At the market: the store; with the store up the process ends by itself. What failed ends with a logout."""
        self._go(STORE if ok and self.state == MARKET else OUT, now)

    def _again(self, now: float) -> bool:
        """At once, and once more when nothing came of it."""
        if now - self._sent_at < OUT_S:
            return False
        self._sent_at = now
        return True

    @staticmethod
    def _command(kind: str, why: str, ttl: float = 0.0, **args) -> dict:
        return {"id": f"e{int(time.time())}-{next(_ids)}", "kind": kind, "args": args, "why": why,
                **({"ttl": ttl} if ttl else {})}
