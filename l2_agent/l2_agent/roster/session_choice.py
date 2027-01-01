"""Whom the player plays this time, and who stands beside in a second window."""

from __future__ import annotations

import logging
import math
import random

from ..persona import clamp
from .book import FELT, NeedBook
from .remedy import MEMBERS
from .roster import Member, Roster

log = logging.getLogger(__name__)

#: the part of the sessions a character has while it is raised (the need is mild, it is bad), once it is raised and is to
#: work, and when nobody needs it any more
RAISED, WORKS, KEPT = (0.3, 0.65), (0.15, 0.4), 0.05
#: while the players look for what the main character makes, its work holds a player who lives for trade (``economy`` 1) back from
#: the others by this much. 2027-01-01 four of 22 crafters stayed away for three hours, with 13 500 shots in their bags
WORK_HOLDS = 0.9
#: hours of ten from which on a need is as bad as can be
BAD = 3.0
#: a character that is there for its own sake
LIKED = 0.5
#: a helper this far from the main character has to come there first
APART = 8000.0


class SessionChoice:
    """The choice at the beginning of a session."""

    def __init__(self, roster: Roster, book: NeedBook, rng: random.Random):
        self.roster = roster
        self.book = book
        self.rng = rng

    def plays(self) -> str:
        """An account of the roster."""
        draw = self.rng.random()
        for member in self.roster.members:
            share = self.share(member)
            if draw < share:
                return member.account
            draw = (draw - share) / (1.0 - share)
        if self.roster.main != self.roster.first.account and draw < KEPT * 2:
            return self.roster.first.account
        return self.roster.main

    def share(self, member: Member) -> float:
        """The part of the sessions that are this one's."""
        held = WORK_HOLDS * self.roster.persona.economy if self.roster.status(self.roster.main).get("sought") else 0.0
        return self._share(member) * (1.0 - held)

    def _share(self, member: Member) -> float:
        if member.given_up or member.account == self.roster.main:
            return 0.0
        if member.kind == "fresh":
            return LIKED
        loss = sum(self.book.loss(kind) for kind in member.needs)
        bad = clamp(loss / BAD)
        if not member.grown:
            return RAISED[0] + (RAISED[1] - RAISED[0]) * bad if loss >= FELT or not member.needs else KEPT
        if MEMBERS[member.kind].window:
            return LIKED if self.apart(member) else 0.0
        return WORKS[0] + (WORKS[1] - WORKS[0]) * bad if loss >= FELT or self._works_for_itself(member) else KEPT

    def beside(self, account: str) -> list[str]:
        """Who stands in a window beside ``account``: the helpers of the main character that are raised and near."""
        if account != self.roster.main:
            return []
        return [m.account for m in self.roster.members
                if MEMBERS[m.kind].window and m.grown and not m.given_up and m.account != account and not self.apart(m)]

    def apart(self, member: Member) -> bool:
        """The two left the game far from one another."""
        here, there = (self.roster.status(a).get("position") for a in (self.roster.main, member.account))
        return bool(here and there) and math.hypot(here[0] - there[0], here[1] - there[1]) > APART

    @staticmethod
    def _works_for_itself(member: Member) -> bool:
        """A crafter keeps its customers: when it helps, the main character does not feel the need any more."""
        return member.kind in ("crafter", "gatherer")
