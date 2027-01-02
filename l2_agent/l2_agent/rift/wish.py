"""
How much a player feels like the Dimensional Rift, and what the society has to know for it (:meth:`RiftWish.status`): its
character, its mood, what may fall there. Never its race or class.

    RiftWish  ->  FragmentStock   does it have the price, and if not, does it gather or buy it
              ->  RiftForecast    is the party it is in strong enough
              ->  RaidPrize       would it wear something of what falls
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace

from ..persona import clamp
from ..raid.judge import seats_of
from ..raid.prize import RaidPrize
from ..tactics.facts.party import PartyProfile
from .book import RiftBook, Tier
from .forecast import RiftForecast, boss_of
from .fragments import LEAST_LEVEL, FragmentStock

#: what the traits and motives count for; together 1
LIKES = {"teamplay": 0.25, "exploration": 0.2, "economy": 0.2, "risk": 0.15, "progress": 0.1, "openness": 0.1}
#: after a trip one has had enough for about so long
SATED_S, SATED, TIRED, BORED, ANGRY = 6 * 3600.0, 0.3, 0.4, 0.2, 0.3
#: something to wear may fall there
WEARS = 0.1
#: from this on it gathers fragments, goes along
WANTS_FROM = 0.45
#: the prize is reckoned anew after so long
PRIZE_S = 1800.0
#: whether the priests let it go is looked at so often
OPEN_S = 20.0


class RiftWish:
    """One player's mind about the Rift. ``lift``: what its aims add."""

    def __init__(self, session, persona, mood, gate, prices=None, rater=None, lift: Callable[[], float] = lambda: 0.0,
                 clock: Callable[[], float] = time.time):
        self.session = session
        self.persona = persona
        self.mood = mood
        self.gate = gate
        self.lift = lift
        self.clock = clock
        self.book: RiftBook = gate.book
        self.fragments = FragmentStock(session, self.book, lambda: self.value() >= WANTS_FROM)
        self.prize = RaidPrize(session.knowledge, prices, rater) if prices is not None else None
        self.last_trip = 0.0
        self._open = (-1e9, False)
        #: (tier, level, when) and whether it would wear something of its drop
        self._wears: tuple[tuple, bool] = ((0, 0, 0.0), False)
        #: who is in the party -> whether it is strong enough
        self._fits: tuple[tuple, bool] = ((), False)

    def tier(self) -> Tier | None:
        return self.book.tier(self.session.char.level)

    def value(self) -> float:
        """0-1, about 0.5 for a typical player with a fresh head and no trip of late."""
        if self.session.char.level < LEAST_LEVEL:
            return 0.0
        p, m = self.persona, self.mood
        likes = 0.5 + 1.5 * (sum(getattr(p, name) * weight for name, weight in LIKES.items()) - 0.5)
        sated = SATED * max(1.0 - (self.clock() - self.last_trip) / SATED_S, 0.0)
        return clamp(likes + self.lift() + (WEARS if self.wears() else 0.0) + BORED * m.boredom - TIRED * m.fatigue ** 2
                     - ANGRY * m.tilt - sated)

    def open(self) -> bool:
        """Whether there is a way in now."""
        now = self.clock()
        if now - self._open[0] > OPEN_S:
            self._open = now, self.gate.open()
        return self._open[1]

    def wears(self) -> bool:
        """Whether a piece of its tier's drop or spoil would suit it better than its own."""
        tier = self.tier()
        if tier is None or self.prize is None:
            return False
        level, now = self.session.char.level, self.clock()
        (number, at, when), found = self._wears
        if (number, at) != (tier.number, level) or now - when > PRIZE_S:
            lair = next((r for r in self.book.rooms(tier.number) if r.boss), None)
            drops = {d.item_id: d for loot in self.book.loot(tier.number).values() for d in (*loot.drops, *loot.spoil)}
            found = lair is not None and any(p.wears for p in self.prize.items(replace(boss_of(lair), drops=tuple(drops.values())), level))
            self._wears = (tier.number, level, now), found
        return found

    def strong(self, tier: Tier) -> bool | None:
        """Whether the party it is in gets through the tier, ``None``: it is in none."""
        s = self.session
        if s.party is None or not s.party.members:
            return None
        c = s.char
        members = [{"class_id": c.class_id, "level": c.level, "max_hp": c.max_hp, "max_mp": c.max_mp}, *s.party.members.values()]
        key = (tier.number, *sorted((m.get("class_id") or 0, m.get("level") or 1) for m in members))
        if self._fits[0] != key:
            self._fits = key, RiftForecast.of(PartyProfile.of(seats_of(members)), tier, self.book).fits
        return self._fits[1]

    def status(self) -> dict:
        """What the society reads; empty for who is too young."""
        level, tier = self.session.char.level, self.tier()
        if level < LEAST_LEVEL or not self.book.tiers:
            return {}
        out = {"wish": round(self.value(), 2), "have": self.fragments.have, "open": self.open(),
               "where": "" if not self.gate.inside() else "waiting" if self.gate.waits() else "room", **self._trip()}
        if tier is not None:
            out |= {"tier": tier.number, "name": tier.name, "need": tier.fragments, "levels": list(tier.levels)}
            if (strong := self.strong(tier)) is not None:
                out["strong"] = strong
        return out

    def _trip(self) -> dict:
        """The trip under way or just over."""
        trip = getattr(self.session, "rift", None)
        if trip is None:
            return {}
        if not trip.on and trip.rooms:
            self.last_trip = max(self.last_trip, trip.since)
        return {"trip": {"tier": trip.tier.number, "phase": trip.phase, "why": trip.why, "began": round(trip._began, 1)}}


__all__ = ["RiftWish"]
