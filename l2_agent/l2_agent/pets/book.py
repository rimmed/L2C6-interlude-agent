"""
The pets as the datapack has them: what calls one, what it eats, which share of its owner's experience it takes, what it can do
and how it grows. A mount is a pet as the others are, only that it can be ridden. The knowledge service holds them
(:class:`..kbservice.bestiary.Bestiary`), an agent keeps the kinds and the levels of the one it has.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..knowledge import Knowledge

#: a living pet eats once in so many seconds
MEAL_S = 10.0


@dataclass(frozen=True)
class PetSkill:
    """A skill its owner orders by an action of the panel (RequestActionUse)."""

    skill_id: int
    action: int
    #: no blow at the target: a shield or a heal
    helps: bool
    #: it can be used again after so many seconds
    reuse_s: int


@dataclass(frozen=True)
class PetGear:
    """A piece one kind can wear."""

    item: int
    weapon: bool
    #: its P. Atk. or P. Def.
    strength: int


@dataclass(frozen=True)
class PetLevel:
    """One level of a kind, without gear."""

    exp: int
    #: percent of the experience that stays with its owner
    owner_keeps: int
    #: food: how much it holds, what a meal takes at rest and in a fight
    holds: int
    eats: int
    eats_fighting: int
    hp: int
    p_atk: int
    p_def: int
    m_atk: int
    m_def: int
    #: how fast its rider is, 0: nobody rides it
    ride: int


@dataclass(frozen=True)
class PetKind:
    """One sort of pet."""

    npc_id: int
    name: str
    #: the collar, flute or bugle that calls it
    item: int
    first_level: int
    #: what it eats, item ids
    foods: tuple[int, ...]
    #: under so many percent of its food it is hungry: it eats by itself, out of its own bag, and lets nobody on or off
    hungry: int
    #: the weight its bag holds, before the bonus of its CON (PetInfo tells the whole)
    carries: int
    skills: tuple[PetSkill, ...]
    gear: tuple[PetGear, ...]
    #: it heals its owner by itself
    mends_owner: bool
    rides: bool


@dataclass(frozen=True)
class _Pets:
    kinds: tuple[PetKind, ...]
    #: food -> how much one piece fills
    foods: dict[int, int]


def _pets(raw: dict) -> _Pets:
    kinds = tuple(PetKind(**{**k, "foods": tuple(k["foods"]), "skills": tuple(PetSkill(*s) for s in k["skills"]),
                              "gear": tuple(PetGear(i, bool(w), p) for i, w, p in k["gear"])}) for k in raw["kinds"])
    return _Pets(kinds, {int(item): fills for item, fills in raw["foods"]})


def _levels(rows: list) -> tuple[PetLevel, ...]:
    return tuple(PetLevel(*row) for row in rows)


class PetBook:
    """Answers about the pets; empty ones while the knowledge service is down."""

    def __init__(self, knowledge: Knowledge | None = None):
        self._knowledge = knowledge

    @property
    def knowledge(self) -> Knowledge:
        return self._knowledge or Knowledge.shared()

    @property
    def _all(self) -> _Pets | None:
        return self.knowledge.pets(_pets)

    @property
    def kinds(self) -> tuple[PetKind, ...]:
        return self._all.kinds if self._all else ()

    def kind(self, npc_id: int | None) -> PetKind | None:
        return next((k for k in self.kinds if k.npc_id == npc_id), None)

    def called_by(self, item_id: int) -> PetKind | None:
        """The pet of a collar, a flute or a bugle; ``None``: the item calls none."""
        return next((k for k in self.kinds if k.item == item_id), None)

    def fills(self, item_id: int) -> int:
        """How much one piece of a food fills, 0: it is no pet's food."""
        return self._all.foods.get(item_id, 0) if self._all else 0

    def level(self, kind: PetKind, level: int) -> PetLevel | None:
        rows = self.knowledge.pet_levels(kind.npc_id, _levels) or ()
        return rows[min(max(level, 1), len(rows)) - 1] if rows else None

    def food_an_hour(self, kind: PetKind, level: int, fighting: float) -> float:
        """How much food it takes in an hour with this share of it (0-1) in a fight; divided by :meth:`fills` the pieces."""
        at = self.level(kind, level)
        return (at.eats_fighting * fighting + at.eats * (1.0 - fighting)) * 3600.0 / MEAL_S if at else 0.0
