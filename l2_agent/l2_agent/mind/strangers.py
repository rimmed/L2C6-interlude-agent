"""
The other parties on the same ground (:class:`Strangers`): whose monster it is.

2026-12-30 the owner saw twelve characters run after the same monsters in the Ruins of Agony. They were three parties:
their leaders saw a monster die at the same moment, both took the nearest one left, killed it together and chose alike
again. Every fifth pull was on a monster another party had just chosen.

As players do: a monster is of the party that hit it first, and the next one is taken on one's own side.
"""

from __future__ import annotations

import math

from ..rooms.watch import FIGHTS_S, RoomWatch
from ..servitors import owners

#: a stranger that fought within this long hunts here, others only pass by or rest
HUNTS_S = 30.0
#: strangers who have fought this long and this near to the party hold the spot, two of them at least (no more than PAIR
#: apart: a healer fights nothing); who fought here within ARRIVES_S of our coming was here first
STAYS_S, NEAR, PAIR, ARRIVES_S = 60.0, 1500.0, 600.0, 45.0
#: a new ground: so far from where the last one began, or so long not looked at (a journey)
GROUND, AWAY_S = 2500.0, 60.0


class Strangers(RoomWatch):
    """Who fights around the party without belonging to it, and who began with which monster."""

    def __init__(self, session):
        super().__init__(session)
        #: monster -> [when this fight began, the last blow]: the strangers' one, and ours
        self._theirs: dict[int, list[float]] = {}
        self._ours: dict[int, list[float]] = {}
        #: stranger -> [when it began to fight in our sight, the last blow]
        self._met: dict[int, list[float]] = {}
        #: the ground we are on: where and when we came, when that was last looked at
        self._ground, self._came, self._looked = (0.0, 0.0), 0.0, 0.0

    @classmethod
    def of(cls, session) -> Strangers:
        """Those of a session: every play of the party goes on with them."""
        found = getattr(session, "strangers", None)
        if not isinstance(found, cls):
            found = session.strangers = cls(session)
        return found

    def _blow(self, attacker: int, targets: list[int], now: float) -> None:
        super()._blow(attacker, targets, now)
        s, friends = self.session, self.friends()
        attacker = owners(s).get(attacker, attacker)
        for mob in targets:
            if mob not in s.npcs:
                continue
            if attacker in s.players and attacker not in friends:
                met = self._met.get(attacker)
                self._met[attacker] = [met[0] if met and now - met[1] <= STAYS_S else now, now]
            fights = self._ours if attacker in friends else self._theirs if attacker in s.players else None
            if fights is not None:
                began = fights.get(mob)
                if began is None or now - began[1] > FIGHTS_S * 2:
                    fights[mob] = [now, now]
                else:
                    began[1] = now

    def forget(self, now: float) -> None:
        """What is long over; a monster that comes back has the same id."""
        self._fights = {p: t for p, t in self._fights.items() if now - t <= HUNTS_S}
        self.their_mobs = {m: t for m, t in self.their_mobs.items() if now - t <= FIGHTS_S * 2}
        npcs = self.session.npcs
        for fights in (self._theirs, self._ours):
            for mob in [m for m, (_, last) in fights.items() if now - last > FIGHTS_S * 2 or m not in npcs or npcs[m].dead]:
                del fights[mob]

    def began(self, mob: int, now: float) -> bool:
        """Whether strangers fight the monster and hit it before any of us did."""
        theirs, ours = self._theirs.get(mob), self._ours.get(mob)
        if theirs is None or now - theirs[1] > FIGHTS_S * 2:
            return False
        return ours is None or now - ours[1] > FIGHTS_S * 2 or theirs[0] < ours[0]

    def hunting(self, now: float) -> list[tuple[float, float]]:
        """Where the strangers stand that fight around here."""
        friends, players = self.friends(), self.session.players
        return [players[p] for p, t in self._fights.items() if now - t <= HUNTS_S and p in players and p not in friends]

    def hold_the_spot(self, now: float) -> bool:
        """
        Whether another party hunts where we came to, and was here first. Not our clan, not one hunter alone, not who passes
        by; those who come after us are the ones to go.
        """
        s = self.session
        x, y = s.position[:2]
        if now - self._looked > AWAY_S or math.hypot(x - self._ground[0], y - self._ground[1]) > GROUND:
            self._ground, self._came = (x, y), now
        self._looked = now
        self._met = {p: m for p, m in self._met.items() if now - m[1] <= STAYS_S}
        friends, clan = self.friends(), getattr(s.char, "clan_id", 0)
        others = {p: at for p, at in s.players.items() if p not in friends and math.hypot(at[0] - x, at[1] - y) <= NEAR
                  and not (clan and (s.player_info.get(p) or {}).get("clan_id") == clan)}
        stay = [p for p, (began, last) in self._met.items() if p in others and now - last <= HUNTS_S and last - began >= STAYS_S
                and any(o != p and math.dist(others[p][:2], at[:2]) <= PAIR for o, at in others.items())]
        return bool(stay) and min(self._met[p][0] for p in stay) <= self._came + ARRIVES_S

    @staticmethod
    def nearer(x: float, y: float, theirs: list, ours: list) -> bool:
        """Whether one of ``theirs`` stands nearer to the spot than all of ``ours``."""
        away = lambda spots: min((math.hypot(p[0] - x, p[1] - y) for p in spots), default=math.inf)
        return away(theirs) < away(ours)
