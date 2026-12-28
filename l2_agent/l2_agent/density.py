"""
How many aggressive monsters live around a spot, and how many of them a lone hunter or a party of a size can take
(:class:`Density`). Aggressive monsters help each other and come along: where they stand close the character fights three
or four at once, however well each of them suits its level.

Measured over 130 agent-hours of lone hunting outside the towns in three runs (levels 22-39, deaths per hour): 0.6 with at
most one of them within 1500, 1.8 with two, 2.3 with three, over 4 with four and more. A party of three does no better, one
of four holds three, one of five holds seven.

Being aggressive is not all: a monster that is hit calls those of its clan near by, the peaceful ones too. Deaths per hour
and head by how many come at once (eight runs, levels 20-40): in company of three or four 0.1 with one, 0.4 with two, 1.3
with three, 2 to 3 with five and six; of five and more 0.04, 0.06, 0.6, 4 to 8. The Fortress of Resistance has packs of
three to six Talakin and Ol Mahum: 27 deaths of parties in 15 hours there against 15 in 69 at Windy Hill.
"""

from __future__ import annotations

from .knowledge import Point

#: the most aggressive monsters around the spot for so many characters: (members, monsters)
MOST = ((5, 7), (4, 3), (1, 2))
#: for each member over five so many more (an estimate: the runs had no bigger party)
EACH_MORE = 2
#: the biggest pack (monsters that come at once for one that is hit) for anybody: a fifth member did not help
PACK = 2
#: under this level the rule does not hold: it was not measured there, and beginners' monsters are weak
FROM_LEVEL = 20
#: spots this near to each other have one answer
CELL = 200
#: so many answers are kept
KEPT = 5000


def most_fierce(members: int) -> int:
    """How many aggressive monsters around a spot ``members`` characters can take."""
    return next(most for size, most in MOST if max(members, 1) >= size) + EACH_MORE * max(members - MOST[0][0], 0)


class Density:
    """The aggressive monsters around the spots one character thinks of."""

    def __init__(self, session):
        self.session = session
        self._known: dict[str, dict[tuple[int, int, int, int], int]] = {"fierce_at": {}, "packs_at": {}}

    @property
    def members(self) -> int:
        party = getattr(self.session, "party", None)
        return 1 + (len(party.members) if party is not None else 0)

    def fierce(self, points: list[tuple[float, float, float]]) -> list[int]:
        """How many aggressive monsters live around each of ``points``; 0 while the knowledge service is away."""
        return self._ask("fierce_at", points)

    def packs(self, points: list[tuple[float, float, float]]) -> list[int]:
        """How many come at once for one that is hit around each of ``points``; 0 as with :meth:`fierce`."""
        return self._ask("packs_at", points)

    def _ask(self, question: str, points: list[tuple[float, float, float]]) -> list[int]:
        level = self.session.char.level
        if level < FROM_LEVEL:
            return [0] * len(points)
        cells = [(round(x / CELL), round(y / CELL), round(z / CELL), level) for x, y, z in points]
        known = self._known[question]
        new = [c for c in dict.fromkeys(cells) if c not in known]
        if new:
            if len(known) > KEPT:
                known.clear()
                new = list(dict.fromkeys(cells))
            found = getattr(self.session.knowledge, question)([Point(*(int(v * CELL) for v in c[:3])) for c in new], level)
            if found is None:
                return [0] * len(points)
            known.update(zip(new, found))
        return [known[c] for c in cells]

    def too_much(self, points: list[tuple[float, float, float]], fewer: int = 0) -> list[bool]:
        """Whether each of ``points`` has more of them than the character with its party can take (or ``fewer`` than that)."""
        most = max(most_fierce(self.members) - fewer, 0)
        return [n > most for n in self.fierce(points)]

    def quiet(self, points: list[tuple[float, float, float]]) -> list[bool]:
        """Whether each of ``points`` is a place for the weakest: hardly an aggressive monster, and none helps another."""
        return [n < most_fierce(1) and pack <= 1 for n, pack in zip(self.fierce(points), self.packs(points))]

    def closed_to_one(self, spot: tuple[float, float, float]) -> bool:
        """Whether one alone has too many aggressive monsters or too big packs around ``spot``."""
        return self.fierce([spot])[0] > most_fierce(1) or self.packs([spot])[0] > PACK
