"""
What a player decides about a clan for itself: take an invitation, ask to join, stay or leave, how much to give.

:class:`ClanChoice` has no game in it: it gets the leanings, the memory and the facts of the moment and answers. The
society's :class:`~l2_agent.society.clan_talk.ClanTalk` asks it and turns the answers into words and commands.
"""

from __future__ import annotations

import random

from .charter import ACADEMY_BELOW
from .leaning import OPEN, SEEKER, SOLO, ClanLeaning
from .memory import ClanMemory

#: an attitude to the inviter from which it is a friend (society.memory.FRIEND_FROM)
FRIEND_FROM = 0.3
#: a clan the player thinks this badly of is never joined
NEVER_BELOW = -0.3
#: the chance to take an invitation of a stranger, by kind; a friend's is taken far more often
STRANGER = {SOLO: 0.03, OPEN: 0.35, SEEKER: 0.8}
FRIEND = {SOLO: 0.25, OPEN: 0.85, SEEKER: 0.97}
#: a seeker asks a clan at most this often, and the same clan again only after this long
ASKS_EVERY_S, SAME_CLAN_S = 1800.0, 6 * 3600.0
#: a new member gives the clan a chance for this long whatever happens
SETTLES_S = 2 * 3600.0
#: hours of an empty clan that a typical player bears (more for a loyal one)
QUIET_HOURS = 20.0
#: adena below which nothing is given, and the share of what is above the reserve a typical member gives
GIVES_FROM, GIVES_SHARE = 30000, 0.05
#: ... and never more than about an hour's hunt brings: so much by the square of the level (measured on 2026-12-27: 140 000
#: an hour at 40, 270 000 at 76). One with 67 million gave 3.8 in a go
GIVES_MOST = 80
#: at most one gift in this long
GIVES_EVERY_S = 6 * 3600.0


class ClanChoice:
    """The decisions of one player about its membership."""

    def __init__(self, leaning: ClanLeaning, memory: ClanMemory, rng: random.Random | None = None):
        self.leaning = leaning
        self.memory = memory
        self.rng = rng or random.Random()
        self._asked_at = 0.0

    def accept_chance(self, clan: str, attitude: float, expected: bool = False) -> float:
        """How likely the player takes an invitation into ``clan`` from somebody it has this ``attitude`` to."""
        m = self.memory
        if not m.can_join() or m.opinion(clan) <= NEVER_BELOW:
            return 0.0
        if expected:  # it asked for this invitation itself
            return 1.0
        kind = self.leaning.kind
        base = FRIEND[kind] if attitude >= FRIEND_FROM else STRANGER[kind]
        chance = base + 0.3 * m.opinion(clan) + 0.2 * max(attitude, -1.0) * (attitude < FRIEND_FROM)
        if m.was_in(clan):
            chance -= 0.2
        return max(0.0, min(1.0, chance))

    def accepts(self, clan: str, attitude: float, expected: bool = False) -> bool:
        return self.rng.random() < self.accept_chance(clan, attitude, expected)

    def asks(self, level: int, now: float) -> str | None:
        """The clan a player without one asks to take it now (the best it heard an ad of), ``None``: not now."""
        m = self.memory
        if self.leaning.kind == SOLO or not m.can_join(now) or now - self._asked_at < ASKS_EVERY_S:
            return None
        # an open player answers an ad only of a clan it already thinks well of; a seeker any decent one
        floor = 0.0 if self.leaning.kind == SEEKER else 0.1
        ads = [(known.opinion, name) for name, known in m.clans.items()
               if known.recruiter and now - known.heard < 1800.0 and now - known.asked > SAME_CLAN_S
               and known.opinion >= floor and (level >= known.min_level or known.academy and level < ACADEMY_BELOW)]
        if not ads:
            return None
        self._asked_at = now
        clan = max(ads)[1]
        m.clan(clan).asked = now
        return clan

    def leaves(self, quiet_s: float, leader_attitude: float, now: float) -> str | None:
        """Why the player leaves its clan now (``quiet``: it is dead, ``angry``: a quarrel), ``None``: it stays."""
        m = self.memory
        if not m.current or now - float(m.current.get("joined", now)) < SETTLES_S:
            return None
        if leader_attitude <= -0.3 - 0.4 * self.leaning.loyalty:
            return "angry"
        # a loyal player bears an empty clan three times as long as a fickle one
        bears = QUIET_HOURS * 3600.0 * (0.5 + 2.0 * self.leaning.loyalty)
        if quiet_s > bears:
            return "quiet"
        return None

    def gift(self, adena: int, reserve: int, now: float, level: int = 0) -> int:
        """Adena the member puts into the clan's warehouse now (0: nothing)."""
        m = self.memory
        if not m.current or now - float(m.current.get("gave_at", 0.0)) < GIVES_EVERY_S:
            return 0
        spare = adena - max(reserve, GIVES_FROM)
        if spare <= 0:
            return 0
        share = GIVES_SHARE * (0.4 + 1.2 * self.leaning.loyalty) * (0.6 + 0.8 * self.leaning.affinity)
        amount = min(int(spare * share), GIVES_MOST * level ** 2 or spare)
        return amount - amount % 1000 if amount >= 5000 else 0
