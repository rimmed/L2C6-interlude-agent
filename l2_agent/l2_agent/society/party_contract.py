"""
The party as an agreement (:class:`PartyContract`): who leads, who plays what and which roles are missing, how the loot
goes, where the party plays. An agent makes its own from what the game shows it of the party.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

#: Ukrainian names of the roles in the LFP lines
ROLE_WORDS = {"tank": "танк", "healer": "хіл", "dps": "дд", "spoiler": "спойлер", "support": "саппорт"}
#: a party of so many wants a support too
SUPPORT_FROM = 5
#: loot by the PartySmallWindow distribution number
LOOT = {0: "хто знайшов", 1: "рандом", 2: "рандом зі спойлом", 3: "по черзі", 4: "по черзі зі спойлом"}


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

    @property
    def puller(self) -> str:
        """Who goes first: the tank, else the leader, but not its healer while somebody else can."""
        tanks = sorted(n for n, r in self.roles.items() if r == "tank")
        if tanks:
            return self.leader if self.leader in tanks else tanks[0]
        if self.roles.get(self.leader) in ("healer", "support"):
            others = {"healer": ("dps", "spoiler", "support")}.get(self.roles[self.leader], ("dps", "spoiler"))
            fit = [(others.index(r) == 2, n) for n, r in self.roles.items() if r in others]
            return min(fit)[1] if fit else self.leader
        return self.leader

    def wants(self, size: int) -> list[str]:
        """The roles to look for until the party has ``size``: a healer, a tank, in a big one a support, then who hits."""
        free = size - len(self.roles)
        support = ["support"] if size >= SUPPORT_FROM and "support" not in self.roles.values() else []
        return [*self.missing(), *support, *["dps"] * size][:max(free, 0)]

    def describe(self) -> str:
        roles = ", ".join(f"{n} {ROLE_WORDS.get(r, r)}" for n, r in self.roles.items())
        return f"лідер {self.leader}; {roles}; лут {LOOT.get(self.loot, self.loot)}; спот {self.spot}"
