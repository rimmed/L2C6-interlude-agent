"""
The party as an agreement (:class:`PartyContract`: leader, roles, loot, spot) and how an agent finds one
(:class:`PartyFinder`): whether it takes a stranger's invitation, its "LFP" line in the open chat (rarely), which
friends it calls when they come online.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

#: Ukrainian names of the roles in the LFP lines
ROLE_WORDS = {"tank": "танк", "healer": "хіл", "dps": "дд", "spoiler": "спойлер"}
#: loot by the PartySmallWindow distribution number
LOOT = {0: "хто знайшов", 1: "рандом", 2: "рандом зі спойлом", 3: "по черзі", 4: "по черзі зі спойлом"}
#: one LFP line per agent at most this often; a friend is called at most this often
LFP_EVERY_S, CALL_EVERY_S = 300.0, 900.0


@dataclass
class PartyContract:
    """Who leads, who plays what, how the loot goes, where the party plays."""

    leader: str = ""
    roles: dict[str, str] = field(default_factory=dict)
    loot: int = 1
    spot: str = ""
    since: float = field(default_factory=time.time)

    @classmethod
    def from_status(cls, me: str, my_role: str, status: dict, role_of) -> "PartyContract":
        """The contract of the party the agent is in now (``role_of`` maps a class id to a role)."""
        members = status.get("party") or []
        leader = me if status.get("party_leader") == "me" else next(
            (m["name"] for m in members if m.get("leader")), status.get("party_leader") or "")
        roles = {me: my_role, **{m["name"]: role_of(int(m.get("class_id") or 0)) for m in members}}
        return cls(leader=leader, roles=roles, spot=str(status.get("area") or ""))

    def missing(self) -> list[str]:
        """The roles a party of this level wants and has not: a healer and a tank."""
        have = set(self.roles.values())
        return [r for r in ("healer", "tank") if r not in have]

    def describe(self) -> str:
        roles = ", ".join(f"{n} {ROLE_WORDS.get(r, r)}" for n, r in self.roles.items())
        return f"лідер {self.leader}; {roles}; лут {LOOT.get(self.loot, self.loot)}; спот {self.spot}"


class PartyFinder:
    """The party-seeking side of one persona."""

    def __init__(self, persona, rng: random.Random | None = None):
        self.persona = persona
        self.rng = rng or random.Random()
        self._lfp_at = 0.0
        self._called: dict[str, float] = {}

    def trait(self, name: str) -> float:
        try:
            return float(getattr(self.persona, name))
        except (AttributeError, TypeError, ValueError):
            return 0.5

    def accept_chance(self, attitude: float, friend: bool) -> float:
        """How likely the persona takes an invitation: a friend always, an enemy never, a stranger by its character."""
        if friend:
            return 1.0
        if attitude <= -0.2:
            return 0.0
        return max(0.0, min(1.0, 0.1 + 0.4 * self.trait("teamplay") + 0.3 * self.trait("extraversion") + attitude))

    def should_accept(self, attitude: float, friend: bool) -> bool:
        return self.rng.random() < self.accept_chance(attitude, friend)

    def lfp_line(self, status: dict, role: str, now: float | None = None) -> str | None:
        """A line looking for a party, at most every :data:`LFP_EVERY_S`; ``None`` when in a party or too soon."""
        now = time.time() if now is None else now
        if status.get("party") or now - self._lfp_at < LFP_EVERY_S:
            return None
        self._lfp_at = now
        level, area, word = status.get("level", "?"), status.get("area") or "", ROLE_WORDS.get(role, role)
        return self.rng.choice((f"LFP {level} {word}", f"LFP {level} {word}, {area}", f"шукаю паті, {level} {word}",
                                f"{word} {level} шукає паті в {area}"))

    def seek_line(self, status: dict, missing: list[str], now: float | None = None) -> str | None:
        """A leader's line looking for the roles its party misses ("шукаю хіла в Necropolis")."""
        now = time.time() if now is None else now
        if not missing or now - self._lfp_at < LFP_EVERY_S:
            return None
        self._lfp_at = now
        words = " і ".join(ROLE_WORDS.get(r, r) + ("а" if r in ("healer", "tank") else "") for r in missing)
        return f"шукаю {words}, {status.get('level', '?')}+, {status.get('area') or ''}".rstrip(", ")

    def whom_to_call(self, online: set[str], friends: set[str], party: set[str], now: float | None = None) -> list[str]:
        """Friends who came in sight and are not in the party, each at most every :data:`CALL_EVERY_S`."""
        now = time.time() if now is None else now
        out = []
        for name in sorted((online & friends) - party):
            if now - self._called.get(name, float("-inf")) >= CALL_EVERY_S:
                self._called[name] = now
                out.append(name)
        return out
