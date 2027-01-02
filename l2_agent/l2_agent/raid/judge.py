"""
Whom a party can beat, as one of its players sees it: the forecast of the fight (:mod:`.forecast`), put right by what the
player went through, against what it dares. And what the party is short of for a boss.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Knowledge, Point
from ..roles import role_of
from ..tactics.facts.party import PartyProfile, Seat
from .book import Boss
from .forecast import RaidForecast
from .memory import RaidMemory
from .permit import CURSE

#: the most careful player wants so much in hand
CARE = 0.15
#: a full party, and the classes a player counts on who knows only how many will come: young and grown
FULL = 9
GROWN = 40
USUAL = {"tank": (4, 5), "healer": (15, 16), "dps": (1, 9, 45, 11, 35, 22), "dps_grown": (2, 9, 46, 12, 36, 24)}


@dataclass(frozen=True)
class Verdict:
    """What the player thinks of one party against one boss."""

    fits: bool
    #: of what the party holds the fight takes, as the player feels it
    strain: float
    fight_s: float
    #: the role that would help most, "": it does not lack any, or none would help enough
    missing: str = ""


def usual(level: int, own_class: int = 0, people: int = FULL, tanks: int = 1, healers: int = 2) -> list[Seat]:
    """A party as players gather it for a boss: a tank, healers, who hits; the player itself is one of them."""
    grown = level >= GROWN
    want = ["tank"] * tanks + ["healer"] * healers
    want += ["dps"] * max(people - len(want), 0)
    seats = []
    if own_class:
        role = role_of(own_class)
        role = role if role in ("tank", "healer") else "dps"
        if role in want:
            want.remove(role)
        else:
            want.pop()
        seats.append(Seat(own_class, level))
    hitters = USUAL["dps_grown" if grown else "dps"]
    for i, role in enumerate(want):
        seats.append(Seat(hitters[i % len(hitters)] if role == "dps" else USUAL[role][grown], level))
    return seats


class RaidJudge:
    """One player's eye for the strength of a party. ``geomap``: for the ground under a boss."""

    def __init__(self, persona, memory: RaidMemory, geomap=None):
        self.persona = persona
        self.memory = memory
        self.geomap = geomap
        self._around: dict[int, int] = {}

    @property
    def dares(self) -> float:
        """The strain it goes with: a careful one wants some in hand."""
        return 1.0 - CARE * (1.0 - self.persona.risk)

    def of(self, seats: list[Seat], boss: Boss) -> Verdict:
        """The party as it stands; when it does not do, the role that helps most."""
        cast = self._cast(seats, boss)
        if max((s.level for s in seats), default=0) > boss.level + CURSE:
            return Verdict(False, cast, 0.0)
        fight = self._forecast(seats, boss).fight_s
        if cast <= self.dares:
            return Verdict(True, cast, fight)
        return Verdict(False, cast, fight, self._missing(seats, boss, cast))

    def _missing(self, seats: list[Seat], boss: Boss, strain: float) -> str:
        if not seats or len(seats) >= FULL:
            return ""
        level = round(sum(s.level for s in seats) / len(seats))
        if not any(role_of(s.class_id) == "tank" for s in seats):
            return "tank"  # without one the blows fall on whoever hits hardest: no forecast tells how that ends
        grown = level >= GROWN
        more = {r: self._cast([*seats, Seat(c, level)], boss) for r, c in
                (("healer", USUAL["healer"][grown]), ("dps", USUAL["dps"][1 if grown else 0]))}
        return min(more, key=more.get) if min(more.values()) < strain else "healer"

    def _cast(self, seats: list[Seat], boss: Boss) -> float:
        return self._forecast(seats, boss).strain * self.memory.factor

    def _forecast(self, seats: list[Seat], boss: Boss) -> RaidForecast:
        return RaidForecast.of(PartyProfile.of(seats), boss, strangers=self.around(boss))

    def around(self, boss: Boss) -> int:
        """How many other monsters that attack on sight live around the boss."""
        if boss.npc_id not in self._around:
            found = strangers(boss, self.geomap)
            if found is None:
                return 0  # the knowledge service does not answer: asked again
            self._around[boss.npc_id] = found
        return self._around[boss.npc_id]


def strangers(boss: Boss, geomap=None) -> int | None:
    """
    How many other monsters that attack on sight live around the boss, ``None``: nobody tells. A boss's own height in the
    table may be far off the ground.
    """
    at = boss.spot
    ground = geomap.height_near(at.x, at.y, at.z) if geomap is not None else None
    found = Knowledge.shared().fierce_at([Point(at.x, at.y, int(at.z if ground is None else ground))], boss.level)
    return found[0] if found else None


def seats_of(members: list[dict]) -> list[Seat]:
    """The party window as seats (``class_id``, ``level``, ``max_hp``, ``max_mp`` of each)."""
    return [Seat(m.get("class_id") or 0, m.get("level") or 1, 0, "", m.get("max_hp") or 0.0, m.get("max_mp") or 0.0)
            for m in members]

