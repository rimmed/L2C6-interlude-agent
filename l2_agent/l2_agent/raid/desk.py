"""
What one character thinks and knows of the raid bosses, for the status the society reads (:class:`..society.raid_outing`),
and what it notices of them as it plays: bosses it passes, places that are empty, how its trips end.

    RaidDesk  ->  RaidWish, RaidChoice  ->  RaidJudge, RaidPrize  ->  RaidMemory
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from .book import Boss, boss, bosses
from .choice import RaidChoice, Tempting
from .judge import RaidJudge, Verdict, seats_of
from .memory import ALIVE, GONE, KILLED, RaidMemory
from .prize import RaidPrize
from .wish import LEAST_LEVEL, RaidWish

log = logging.getLogger(__name__)

#: between two looks around; the list of the bosses is made anew after so long
LOOK_S, LIST_S = 3.0, 900.0
#: what fell is given to who asked for it within this time
SPOILS_S = 240.0
#: who stood so near to the place of a boss for so long and saw none knows that it is gone
NEAR, MISSED_S = 1000.0, 20.0
#: the words a trip ended with that tell something of the strength of the party
FOUGHT = ("killed", "beaten")


class RaidDesk:
    """``lift``: what the player's aims add to the wish; ``note``: tells them what happened."""

    def __init__(self, session, persona, mood, memory: RaidMemory, prices, rater=None, geomap=None,
                 lift: Callable[[], float] = lambda: 0.0, note: Callable[[str], None] = lambda event: None,
                 clock: Callable[[], float] = time.time):
        self.session = session
        self.memory = memory
        self.clock = clock
        self.note = note
        self.judge = RaidJudge(persona, memory, geomap)
        self.wish = RaidWish(persona, mood, memory, lift)
        self.choice = RaidChoice(persona, memory, self.judge, RaidPrize(session.knowledge, prices, rater),
                                 lambda: session.position)
        self._ids: frozenset[int] = frozenset()
        self._looked = 0.0
        #: (level, class, when) and the list made then
        self._list: tuple[tuple, list[Tempting]] = ((0, 0, 0.0), [])
        #: who is in the party -> what it thinks of this party
        self._party: tuple[tuple, dict[int, Verdict]] = ((), {})
        #: boss -> since when it stands near its place and does not see it
        self._missed: dict[int, float] = {}
        #: the trip under way, what was counted before its fight, and the last one written down
        self._trip, self._strain, self._told = None, 0.0, None
        #: what it had of the boss's drop before the fight; (the boss killed last, when)
        self._bag: dict[int, int] = {}
        self._kill: tuple[Boss | None, float] = (None, 0.0)
        session.raid_limit = 1.0 / memory.factor

    # -- what it notices ----------------------------------------------------------------------------------------------------

    def tick(self, now: float) -> None:
        if now - self._looked < LOOK_S or not self.session.world.ready:
            return
        self._looked = now
        self._look(now)
        self._follow()

    def _look(self, now: float) -> None:
        self._ids = self._ids or frozenset(bosses())
        world, seen = self.session.world, set()
        for oid, e in [*world._ignored_entries.items(), *world.char.radar.entries.items()]:
            npc_id = e.get("npc_id")
            if npc_id in self._ids and (npc := self.session.npcs.get(oid)) is not None:
                seen.add(npc_id)
                self.memory.saw(npc_id, KILLED if npc.dead else ALIVE, at=now)
        x, y = self.session.position[:2]
        near = {t.boss.npc_id for t in self._list[1] if t.boss.spot.distance(x, y) <= NEAR} - seen
        self._missed = {b: self._missed.get(b, now) for b in near}
        for b, since in self._missed.items():
            sight = self.memory.sights.get(b)
            if now - since >= MISSED_S and (sight is None or sight.state == ALIVE):
                self.memory.saw(b, GONE, at=now)

    def _follow(self) -> None:
        trip = getattr(self.session, "raid", None)
        if trip is None or trip is self._told:
            return
        if trip is not self._trip:
            self._trip, self._strain = trip, 0.0
            self._bag = {d.item_id: self.session.item_count(d.item_id) for d in trip.boss.drops}
        if trip.fights and not self._strain:
            self._strain = trip.forecast().strain
        if trip.on:
            return
        self._told = trip
        b = trip.boss.npc_id
        if trip.why == "absent":
            self.memory.saw(b, GONE)
        elif trip.why == "killed":
            self.memory.saw(b, KILLED)
            self.note("raid_killed")
            self._kill = trip.boss, self.clock()
        if trip.why in FOUGHT:
            self.memory.went(b, trip.why, self._strain, trip.party, trip.deaths, trip._hp_left)
            self.session.raid_limit = 1.0 / self.memory.factor
        self._list = ((0, 0, 0.0), self._list[1])

    # -- what it thinks -----------------------------------------------------------------------------------------------------

    def list(self) -> list[Tempting]:
        char, now = self.session.char, self.clock()
        (level, class_id, at), found = self._list
        if (level, class_id) != (char.level, char.class_id) or now - at > LIST_S:
            found = self.choice.all(char.level, char.class_id)
            self._list = ((char.level, char.class_id, now), found)
        return found

    def party(self) -> dict[int, Verdict]:
        """What the party it is in may take, by boss; empty without one."""
        s = self.session
        if s.party is None or not s.party.members:
            return {}
        char = s.char
        members = [{"class_id": char.class_id, "level": char.level, "max_hp": char.max_hp, "max_mp": char.max_mp},
                   *s.party.members.values()]
        key = tuple(sorted((m.get("class_id") or 0, m.get("level") or 1) for m in members))
        if self._party[0] != (key, self.memory.factor):
            seats = seats_of(members)
            self._party = ((key, self.memory.factor), {t.boss.npc_id: self.judge.of(seats, t.boss) for t in self.list()})
        return self._party[1]

    def status(self) -> dict:
        """``wish`` and every boss of its levels, the most tempting first."""
        level = self.session.char.level
        wish = self.wish.value(level)
        if level < LEAST_LEVEL:
            return {}
        party = self.party()
        return {"wish": round(wish, 2), "bosses": [self._brief(t, party.get(t.boss.npc_id)) for t in self.list()],
                **({"spoils": spoils} if (spoils := self.spoils()) else {})}

    def spoils(self) -> list[dict]:
        """What of the drop it holds since the last kill, for a while: who asked for a piece may get it."""
        b, at = self._kill
        if b is None or self.clock() - at > SPOILS_S:
            return []
        got = {i for i, had in self._bag.items() if self.session.item_count(i) > had}
        items = self.choice.prize.items(b, self.session.char.level) if got else []
        return [{"id": i.item_id, "name": i.name, "worth": round(i.worth), "wears": i.wears} for i in items if i.item_id in got]

    def _brief(self, t: Tempting, party: Verdict | None) -> dict:
        b, sight = t.boss, self.memory.sights.get(t.boss.npc_id)
        out = {"id": b.npc_id, "name": b.name, "level": b.level, "score": round(t.score, 3), "fits": t.verdict.fits,
               "up": round(self.memory.up(b), 2), "distance": round(t.distance), "wants": [list(w) for w in t.wants]}
        if t.own:
            out["own"] = [{"id": i.item_id, "name": i.name, "worth": round(i.worth)} for i in t.own]
        if sight is not None:
            out["seen"] = [sight.state, round(sight.at), sight.who]
        if party is not None:
            out["party"] = [party.fits, round(min(party.strain, 9.0), 2), party.missing]
        return out

    def heard(self, boss_id: int, state: str, who: str) -> bool:
        """Somebody told about a boss; ``True``: that is news."""
        return boss(boss_id) is not None and self.memory.saw(boss_id, state, who)
