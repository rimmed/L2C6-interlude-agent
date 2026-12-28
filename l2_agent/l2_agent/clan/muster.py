"""
The clan comes together before a hunt that is nothing for one alone (:class:`Muster`): who has come, who goes in which
party and when they set out. No game in here: the leader's side (:class:`~.ambition.ClanAmbition`) says whom it sees.

2026-12-28 eleven members of levels 61-76 went to the Giants' Cave one by one, by different ways: seventeen deaths in half
an hour, and only the leader got near the giants, once. A healer heals its party only.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Point

#: who takes part in the hunts: the monsters are level 54 to 65
HUNTER_LEVEL = 55
#: the part of a member called to a muster, and the word that it is over
MUSTER, LATER = "muster", "later"
#: the most a party holds; enough to set out when the first have waited PATIENT_S; the fewest once the time is over
FULL, ENOUGH, LEAST = 9, 6, 4
#: the first wait so long for more than enough, and nobody longer than this
PATIENT_S, WAITS_S = 420.0, 1200.0
#: without a tank or a healer, or when a party came back with nothing, the leader calls again after so long
PUT_OFF_S = 1800.0
#: a party of so many takes a second healer along
TWO_HEALERS_FROM = 7


@dataclass(frozen=True)
class Ground:
    """Where a part of the quest is played: its name in the chat, where the clan meets, where the gatekeeper lets it out."""

    name: str
    town: str
    meets: Point
    exit: Point


@dataclass(frozen=True)
class Comer:
    """One who stands at the muster; ``role`` as :func:`l2_agent.roles.party_role` has it."""

    name: str
    level: int
    role: str


def line_up(leader: Comer, others: list[Comer], most: int = FULL) -> list[Comer]:
    """The party of ``leader``: a tank and a healer first, from TWO_HEALERS_FROM on a second one, who hits, then anybody; the strongest of each."""
    left = sorted(others, key=lambda c: (-c.level, c.name))
    party = [leader]

    def take(role: str, count: int) -> None:
        for comer in [c for c in left if c.role == role][:max(count - sum(c.role == role for c in party), 0)]:
            if len(party) < most:
                party.append(comer)
                left.remove(comer)

    take("tank", 1)
    take("healer", 1 if min(len(others) + 1, most) < TWO_HEALERS_FROM else 2)
    take("support", 1)
    for comer in [c for c in left if c.role in ("dps", "spoiler")] + [c for c in left if c.role not in ("dps", "spoiler")]:
        if len(party) < most:
            party.append(comer)
    return party


def able(party: list[Comer]) -> bool:
    """Whether it has a tank and a healer."""
    return {"tank", "healer"} <= {c.role for c in party}


class Muster:
    """One muster after the other, as the clan's leader holds them."""

    def __init__(self):
        #: the part of the quest it is for, since when it is held ("" and 0: none is)
        self.part, self.since = "", 0.0
        self.came: list[Comer] = []
        #: the names of each party, its leader first; since when they are on their way
        self.parties: list[list[str]] = []
        self.gone_at = 0.0
        self.put_off_until = 0.0

    def hold(self, part: str, now: float) -> None:
        """The leader stands at the place and waits, for ``part``."""
        if self.part != part:
            self.part, self.since, self.came, self.parties, self.gone_at = part, now, [], [], 0.0

    def rests(self, now: float) -> bool:
        return now < self.put_off_until

    def ready(self, leader: Comer, others: list[Comer], called: int, now: float) -> bool:
        """
        Whether they set out now: ``others`` are here, ``called`` of the clan are in the game and could be. At once with a
        full party or all of them, with enough after a while, with a few once the time is over; never without a tank and a
        healer: then the muster is put off (:meth:`rests`).
        """
        self.came = [leader, *(c for c in others if c.level >= HUNTER_LEVEL and c.name != leader.name)]
        party, waited = line_up(leader, self.came[1:]), now - self.since
        size = len(party)
        go = able(party) and (size >= FULL or size >= LEAST and len(self.came) > called
                              or size >= ENOUGH and waited >= PATIENT_S or size >= LEAST and waited >= WAITS_S)
        if go:
            names = {c.name for c in party}
            rest = [c for c in self.came if c.name not in names]
            self.parties, self.gone_at = [[c.name for c in party]], now
            if rest:  # the others only as a party that can pass the monsters by itself; else they stay as a reserve
                first = max(rest, key=lambda c: (c.role != "healer", c.level))
                second = line_up(first, [c for c in rest if c is not first])
                if able(second) and len(second) >= LEAST:
                    self.parties.append([c.name for c in second])
        elif waited >= WAITS_S:
            self.put_off(now)
        return go

    def put_off(self, now: float) -> None:
        self.end()
        self.put_off_until = now + PUT_OFF_S

    def end(self) -> None:
        self.part, self.since, self.came, self.parties, self.gone_at = "", 0.0, [], [], 0.0
