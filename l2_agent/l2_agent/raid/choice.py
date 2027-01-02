"""
Which boss a player would like to go to: what falls there and who wants it, whether it is likely to stand there, the way,
the risk, the name one makes with it. The scores go into the status; who gathers the party draws by them.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from ..aims.view import usual_adena
from .book import Boss, boss, bosses
from .judge import FULL, RaidJudge, Verdict, usual
from .memory import RaidMemory
from .permit import CURSE
from .prize import Prized, RaidPrize

#: levels above its own at which a player still thinks of a boss
ABOVE = 2
#: a share of this much of the usual purse of the level is a good prize
GOOD = 0.1
#: so far away a boss is worth a third of one beside it
FAR = 80000.0
#: a boss that beat it is half as tempting, each time
LOST = 0.5
#: items told to the others
NAMED = 3


@dataclass(frozen=True)
class Tempting:
    """One boss in the eyes of the player."""

    boss: Boss
    #: 0-1
    score: float
    #: of a party as players usually gather it, with this player in it
    verdict: Verdict
    up: float
    distance: float
    #: (name, whether the player would wear it): what it would come for
    wants: tuple[tuple[str, bool], ...]
    #: of those what it would wear, with the item and what it is worth to this player
    own: tuple[Prized, ...] = ()


class RaidChoice:
    """``here``: where the character is."""

    def __init__(self, persona, memory: RaidMemory, judge: RaidJudge, prize: RaidPrize, here: Callable[[], tuple]):
        self.persona = persona
        self.memory = memory
        self.judge = judge
        self.prize = prize
        self.here = here

    def all(self, level: int, class_id: int) -> list[Tempting]:
        """Every boss of its levels, the most tempting first."""
        party = usual(level, class_id)
        found = [self.of(b, level, party) for i in bosses(level - CURSE, level + ABOVE) if (b := boss(i)) is not None]
        return sorted(found, key=lambda t: -t.score)

    def of(self, b: Boss, level: int, party: list) -> Tempting:
        p, verdict = self.persona, self.judge.of(party, b)
        items = self.prize.items(b, level)
        share = sum(i.chance * i.worth for i in items) / FULL / (GOOD * usual_adena(level))
        own = 1.0 - math.prod(1.0 - i.chance for i in items if i.wears)  # something for itself falls so likely
        prize = (0.4 + 0.6 * p.economy) * share / (1.0 + share) + (0.3 + 0.7 * p.progress) * own
        fame = p.status * min(max(1.0 - (level - b.level) / (CURSE + ABOVE), 0.0), 1.0)
        up, distance = self.memory.up(b), b.spot.distance(*self.here()[:2])
        score = 0.0
        if verdict.fits:
            risk = 1.0 - 0.4 * (1.0 - p.risk) * verdict.strain
            score = up * 3.0 ** (-distance / FAR) * risk * (0.25 + 0.5 * min(prize, 1.0) + 0.25 * fame)
            score *= LOST ** self.memory.lost(b.npc_id)
        # a player names what it would wear, and what is dear
        best = sorted(items, key=lambda i: (not i.wears, -i.worth * i.chance))[:NAMED]
        return Tempting(b, min(score, 1.0), verdict, up, distance, tuple((i.name, i.wears) for i in best if i.worth > 0),
                        tuple(i for i in best if i.wears))
