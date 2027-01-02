"""
Whether a party can take a tier of the Rift: the first wave of each room, which comes all at once, and the raid boss in the
time the server gives for it. The blows are the formulas of :mod:`..tactics.forecast` and :mod:`..raid.forecast`. An estimate:
those are put right by fights with one or two monsters at once, the rooms have up to eight that attack by themselves.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Point
from ..raid.book import Boss
from ..raid.forecast import RaidForecast
from ..tactics.facts.pack import PackProfile
from ..tactics.facts.party import PartyProfile
from ..tactics.facts.situation import Situation
from ..tactics.forecast import Course, TacticForecast
from ..tactics.tactic import Amount, Control, Hit, Pull, Tactic
from .book import RiftBook, Room, Tier

#: of the monsters that do not attack by themselves so many join: all of a room are of one kin and help each other (estimate)
JOIN = 0.5
#: blows that hit so many at once are worth gathering them for
AT_ONCE = 3
#: the one in front keeps at least this share of its HP, else the room is too hard: the leader changes it for another one ...
LOW = 0.15
#: ... and of the eight so many may be too hard, each costs the trip one of its four rooms
HARD_ROOMS = 2
#: the boss has to be dead in this share of the time the server gives at the least
IN_TIME = 0.9


@dataclass(frozen=True)
class RiftForecast:
    """A tier against one party."""

    #: room -> how its first wave goes, without the boss's
    waves: dict[int, Course]
    boss: RaidForecast
    #: seconds the server gives for the boss at the least
    boss_time_s: float

    @property
    def worst(self) -> tuple[int, float]:
        """The hardest room and the share of HP the one in front is left with there."""
        return min(((n, c.low) for n, c in self.waves.items()), key=lambda x: x[1], default=(0, 1.0))

    @property
    def fits(self) -> bool:
        """The party gets through nearly every room but the boss's, which it may leave alone."""
        return bool(self.waves) and sum(c.low < LOW for c in self.waves.values()) <= HARD_ROOMS

    @property
    def takes_boss(self) -> bool:
        return self.boss.fits and self.boss.fight_s <= self.boss_time_s * IN_TIME

    @classmethod
    def of(cls, party: PartyProfile, tier: Tier, book: RiftBook) -> RiftForecast:
        rooms, trip = book.rooms(tier.number), book.trip
        waves = {r.number: wave(party, r) for r in rooms if not r.boss}
        lair = next((r for r in rooms if r.boss), None)
        time_s = trip.stay[0] * trip.boss_stay if trip else 0.0
        cast = RaidForecast.of(party, boss_of(lair)) if lair else RaidForecast(0.0, float("inf"), 0.0, 0.0)
        return cls(waves, cast, time_s)


def wave(party: PartyProfile, room: Room) -> Course:
    """The fight with all of a room that come at once, as soon as they are there."""
    pack = PackProfile(tuple((w.kind, w.count) for w in room.waves), min((w.back_s for w in room.waves), default=60))
    n = pack.wild + JOIN * pack.calm
    how = Tactic(Amount(round(n)), None, Pull("show"), Hit("all" if party.hits_at_once >= AT_ONCE else "one"), Control("hold"))
    return TacticForecast().course(Situation(party, None, pack), how, n)


def boss_of(room: Room) -> Boss:
    """The raid boss of a room as the raid code knows one: no guards, back only with the next party."""
    return Boss(room.waves[0].kind, Point(room.at.x, room.at.y, room.at.z), (), (), (0, 0))


__all__ = ["RiftForecast", "boss_of", "wave"]
