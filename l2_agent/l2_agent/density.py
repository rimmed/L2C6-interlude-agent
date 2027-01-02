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

And from level :data:`HIGH` on all of it is less, for a death costs hours there. Deaths per hour and head of 115 characters of
levels 40-78 in four hours of 2026-12-28: alone 1.0 under level 61; from 61 on 2.5 with at most one aggressive monster around,
9 with two and three; 13 to 16 where the monsters have twice to four times the usual HP (1.5 in company of one or two more), at
a third of the kills. Where they are as weak as elsewhere four and five of level 61-69 did not die once in nine hours.
"""

from __future__ import annotations

import math
import random

from .knowledge import Point

#: the most aggressive monsters around the spot for so many characters: (members, monsters)
MOST = ((5, 7), (4, 3), (1, 2))
#: one alone from this level up to HIGH takes none of them around the spot it hunts at. 2027-01-02, 13.5 hours of some 200
#: characters of 40-45: 0.6 deaths an hour with none within 1500 (314 hours), 2.1 with one, 3.7 with two, 5 with more
ALONE_NONE_FROM = 40
#: for each member over five so many more (an estimate: the runs had no bigger party)
EACH_MORE = 2
#: the biggest pack (monsters that come at once for one that is hit) for anybody: a fifth member did not help
PACK = 2
#: a place with more monsters around its spot than CROWD_BASE + CROWD_EACH for each member is too much for the party.
#: Set by one run (100 agents, 10 h): parties of 3-5 died 6 times an hour at the one place they went to with 11-15 of
#: them together (a raid boss near by had a third of it), 0-1 times an hour at the others, most of them with 1-9
CROWD_BASE, CROWD_EACH = 3.0, 1.5
#: where every monster comes by itself (no pack), three and more stand so many aggressive ones more: 0.2-0.3 deaths an hour
#: and head with 3-5 of them, 0.3-0.8 where they come by twos
LONERS_MORE = 2
#: from this level on so many instead
HIGH = 61
#: ... up to this one: what was measured for levels 61-69 only
TOP = 70
HIGH_MOST = ((5, 6), (4, 3), (3, 2), (1, 1))
#: one alone of these levels hunts monsters well under its own (``Hunter``), which :data:`..knowledge.FIERCE_BELOW` leaves
#: out of the count: so many levels deeper it looks for itself, and takes so many of them. 2026-12-28, 8.5 hours of such
#: hunting: 1.0 deaths an hour with up to one there, 1.6 with two and three, 3.2 with four and more, where 9 of the 13 who
#: died in the last hour had none by the old count
DEEPER, DEEP_MOST = 8, 3
#: how many times the usual HP the monsters around a spot may have on the average for so many characters: with one's
#: hits it takes as many times as long, and the next one comes meanwhile
TOUGH = ((5, 9.0), (4, 3.5), (3, 2.5), (1, 1.5))
#: deaths per hour and head by the members, with at most one aggressive monster around; so many times that from HIGH on,
#: for each further aggressive one, and where the monsters are tough
DEATHS_AN_HOUR = ((4, 0.1), (2, 0.25), (1, 1.0))
HIGH_TIMES, FIERCE_TIMES, TOUGH_TIMES = 2.5, 1.35, 3.0
#: a death costs the experience of so many hours of fighting from a level on (4 % of the level, 2026-12-28)
DEATH_HOURS = ((70, 2.1), (61, 0.5), (52, 0.2), (1, 0.1))
#: monsters so many levels under the character give this share of the experience for each level more under it
FULL_EXP, LESS_EXP = 5, 0.83
#: a party looks at places with monsters for so many levels under its own too: where those of its level are too many or too
#: tough for its size, there is an easier spot (2026-12-28: at 76-78 none of the places was for a party of up to five)
STEPS = (0, 4, 7)
#: ... but only from a level on so many under it, while :data:`ENOUGH` places are left without the easier ones. 2026-12-28,
#: experience an hour in parties at 52-60: 1.6-2.0 M among monsters up to five levels lower, 1.0-1.1 M among those lower yet,
#: and a quarter of all the time went there, for the easy places hold the most monsters. At 61-69 those 3-5 lower gave the most
EASIER_FROM, ENOUGH = ((TOP, 7), (HIGH, 4), (1, 0)), 2
#: under this level the rule does not hold: it was not measured there, and beginners' monsters are weak. From 8 on it was,
#: 92 hours of hunting at levels 8-16 on 2026-12-29: 0.9 deaths an hour with up to two aggressive ones around, 2.3 with three
#: to five, 6.5 with more; 40 characters died among the werewolves around the Stone Golems of one quest
FROM_LEVEL = 8
#: a party looks at the easier places (:data:`STEPS`) from this level of theirs on
STEPS_FROM = 20
#: spots this near to each other have one answer
CELL = 200
#: how far apart a way is looked at
WAY_STEP = 800.0
#: so many answers are kept
KEPT = 5000


def _by(table, value: float):
    """The row of ``table`` (the first number falls) for ``value``."""
    return next(row for least, row in table if value >= least)


def most_fierce(members: int, level: int = 0) -> int:
    """How many aggressive monsters around a spot ``members`` characters (of ``level``) can take."""
    return _by(HIGH_MOST if level >= HIGH else MOST, max(members, 1)) + EACH_MORE * max(members - MOST[0][0], 0)


def most_tough(members: int) -> float:
    """How many times the usual HP the monsters around a spot may have for ``members`` characters."""
    return _by(TOUGH, max(members, 1))


def stands(place: dict, members: int, level: int = 0) -> int:
    """How many aggressive monsters ``members`` characters of ``level`` can take at ``place`` (of the hunting places)."""
    return most_fierce(members, level) + (LONERS_MORE if members >= 3 and place.get("pack") == 1 else 0)


def fits(place: dict, members: int, level: int = 0) -> bool:
    """Whether ``place`` is one for so many: no crowd, no pack, no more aggressive monsters and no tougher ones than they stand."""
    return place.get("crowd", 0) <= CROWD_BASE + CROWD_EACH * members and place.get("pack", 0) <= PACK \
        and place.get("fierce", 0) <= stands(place, members, level) and place.get("tough", 0) <= most_tough(members)


def entries_of(known, level: int) -> list[dict]:
    """
    The places for a party of ``level``, ``known(level)`` being the hunting places of the knowledge: each may be there several
    times, the strongest monsters first, the ``edge`` of a place after its middle. ``under``: so many levels easier.
    """
    out = []
    for step in STEPS if level - STEPS[-1] >= STEPS_FROM else STEPS[:1]:
        for place in known(level - step):
            place = {**place, "level": level - step, "under": step}
            edge = place.pop("edge", None)
            out.append(place)
            if edge is not None:
                out.append({**place, **edge, "others": []})
    return out


def place_for(entries: list[dict], members: int, level: int = 0) -> dict:
    """
    Of the ``entries`` of one place, the strongest monsters first, the one for so many: the first that :func:`fits`, else the
    easiest. Every member finds the same one by itself.
    """
    return next((p for p in entries if fits(p, members, level)), entries[-1])


def spots_for(place: dict, members: int, level: int, who: str) -> list[dict]:
    """
    ``place`` at each of its spots for so many, in the order the party led by ``who`` likes them: the ones with more monsters
    more often first, but not the same one for every party. Its members find the same order by themselves.
    """
    found = [place, *(at for spot in place.get("spots") or () if fits(at := {**place, **spot, "others": []}, members, level))]
    rng = random.Random(f"{who.lower()} {place['place']}")
    liked = {id(p): rng.random() ** (1.0 / (1.0 + min(p.get("crowd", 0), CROWD_BASE))) for p in found}
    return sorted(found, key=lambda p: -liked[id(p)])


def of_the_level(places: list[dict], level: int, taken: set[str] = frozenset()) -> list[dict]:
    """
    ``places`` without the needlessly easy ones for a party of ``level``: those are for want of
    others (:data:`ENOUGH`), without the ones ``taken`` by other parties.
    """
    for under in (step for step in STEPS if step >= _by(EASIER_FROM, level)):
        found = [p for p in places if p.get("under", 0) <= under]
        if sum(p["place"] not in taken for p in found) >= ENOUGH:
            return found
    return places


def worth(members: int, level: int, fierce: int = 0, tough: float = 1.0, under: float = 0.0) -> float:
    """
    What a spot is worth to one of ``members`` characters of ``level``, 0-1: the share of the experience its monsters give,
    so many levels ``under`` it, less the more often it is likely to die there and the more a death costs.
    """
    deaths = _by(DEATHS_AN_HOUR, max(members, 1)) * (HIGH_TIMES if level >= HIGH else 1.0) \
        * FIERCE_TIMES ** max(fierce - 1, 0) * (TOUGH_TIMES if tough > most_tough(1) else 1.0)
    return LESS_EXP ** max(under - FULL_EXP, 0.0) * math.exp(-deaths * _by(DEATH_HOURS, level) / 2.0) / max(tough, 1.0)


def past_too_many(density: Density, start: tuple[float, float, float], end, most: int) -> bool:
    """Whether the straight way from ``start`` to ``end``, along the ground, leads past more than ``most`` aggressive monsters at a time, or a pack."""
    (x0, y0, z), x1, y1 = start, end.x, end.y
    n, ground, points = max(math.ceil(math.dist((x0, y0), (x1, y1)) / WAY_STEP), 1), getattr(density.session, "ground", None), []
    for i in range(1, n + 1):
        x, y = x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n
        z = z if ground is None or (height := ground(x, y, z)) is None else height
        points.append((x, y, z))
    return any(fierce > most or pack > PACK for fierce, pack in zip(density.fierce(points), density.packs(points)))


class Density:
    """The aggressive monsters around the spots one character thinks of."""

    def __init__(self, session):
        self.session = session
        self._known: dict[str, dict[tuple[int, int, int, int], int]] = {"fierce_at": {}, "packs_at": {}, "tough_at": {}}

    @property
    def members(self) -> int:
        party = getattr(self.session, "party", None)
        return 1 + (len(party.members) if party is not None else 0)

    @property
    def most(self) -> int:
        """How many aggressive monsters around a spot the character with its party can take."""
        level, members = self.session.char.level, self.members
        return 0 if members == 1 and ALONE_NONE_FROM <= level < HIGH else most_fierce(members, level)

    def fierce(self, points: list[tuple[float, float, float]]) -> list[int]:
        """How many aggressive monsters live around each of ``points``; 0 while the knowledge service is away."""
        return self._ask("fierce_at", points)

    @property
    def deep(self) -> bool:
        """Whether the character is alone at a level where monsters far under its own are still too many (:data:`DEEPER`)."""
        return self.members == 1 and HIGH <= self.session.char.level < TOP

    def swarmed(self, points: list[tuple[float, float, float]]) -> list[bool]:
        """Whether each of ``points`` is too much for one alone by the monsters far under its level as well."""
        if not self.deep:
            return [False] * len(points)
        found = (self._ask(q, points, DEEPER) for q in ("fierce_at", "packs_at", "tough_at"))
        return [n > DEEP_MOST or pack > PACK or hp > most_tough(1) for n, pack, hp in zip(*found)]

    def packs(self, points: list[tuple[float, float, float]]) -> list[int]:
        """How many come at once for one that is hit around each of ``points``; 0 as with :meth:`fierce`."""
        return self._ask("packs_at", points)

    def tough(self, points: list[tuple[float, float, float]]) -> list[float]:
        """How many times the usual HP the monsters around each of ``points`` have; 0 as with :meth:`fierce`."""
        return self._ask("tough_at", points)

    def worth(self, points: list[tuple[float, float, float]], levels: list[int]) -> list[float]:
        """:func:`worth` of each of ``points`` with monsters of ``levels`` to the character with its party."""
        level = self.session.char.level
        return [worth(self.members, level, fierce, tough, level - lv)
                for lv, fierce, tough in zip(levels, self._ask("fierce_at", points, DEEPER if self.deep else 0),
                                             self.tough(points))]

    def _ask(self, question: str, points: list[tuple[float, float, float]], deeper: int = 0) -> list[int]:
        level = self.session.char.level
        if level < FROM_LEVEL:
            return [0] * len(points)
        level -= deeper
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

    def too_much(self, points: list[tuple[float, float, float]], fewer: int = 0, passing: bool = False,
                 home: tuple[float, float, float] | None = None) -> list[bool]:
        """
        Whether each of ``points`` has more of them than the character with its party can take (or ``fewer`` than that), or
        tougher ones. ``passing``: to go there and talk, not to hunt.
        ``home``: where it hunts all the same with so many around (a class quest), as many will do elsewhere too, only not more.
        """
        most = most_fierce(self.members, self.session.char.level) if passing else self.most
        most, tough = max(most - fewer, 0), most_tough(self.members)
        if home is not None:
            most, tough = max(most, self.fierce([home])[0]), max(tough, self.tough([home])[0])
            if self.swarmed([home])[0]:
                return [n > most or hp > tough for n, hp in zip(self.fierce(points), self.tough(points))]
        return [n > most or hp > tough or swarm
                for n, hp, swarm in zip(self.fierce(points), self.tough(points), self.swarmed(points))]

    def quiet(self, points: list[tuple[float, float, float]]) -> list[bool]:
        """Whether each of ``points`` is a place for the weakest: hardly an aggressive monster, none helps another or is tough."""
        return [n < most_fierce(1) and pack <= 1 and hp <= most_tough(1) and not swarm
                for n, pack, hp, swarm in zip(self.fierce(points), self.packs(points), self.tough(points), self.swarmed(points))]

    def closed_to_one(self, spot: tuple[float, float, float]) -> bool:
        """Whether one alone has too many aggressive monsters or too big packs around ``spot``."""
        return self.fierce([spot])[0] > most_fierce(1, self.session.char.level) or self.packs([spot])[0] > PACK \
            or self.tough([spot])[0] > most_tough(1) or self.swarmed([spot])[0]
