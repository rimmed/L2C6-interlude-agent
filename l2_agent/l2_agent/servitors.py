"""
The servitors: which skill brings one, what it costs to call and to keep, whether it needs a corpse
(``tests/test_servitors.py`` checks the table against the datapack), and whose servitor a creature in sight is.
"""

from __future__ import annotations

from dataclasses import dataclass

CRYSTAL_D, CRYSTAL_C, CRYSTAL_A = 1458, 1459, 1461
BEAST_SOULSHOT, BEAST_SPIRITSHOT, BLESSED_BEAST_SPIRITSHOT = 6645, 6646, 6647
BEAST_SHOTS = (BEAST_SOULSHOT, BEAST_SPIRITSHOT, BLESSED_BEAST_SPIRITSHOT)
#: the classes that fight with a servitor at their side: Necromancer, Warlock, Elemental and Phantom Summoner and what
#: becomes of them. A wizard's lasts 20 minutes and can be called once in six hours, a Dark Avenger's takes the
#: tank a cast of 15 s: they are left without.
CLASSES = frozenset({13, 14, 28, 41, 95, 96, 104, 111})
#: a servitor eats a piece (``upkeep``) this often; at the end of its life it is gone
EATS_EVERY_S, LIFE_S = 240.0, 3600.0


@dataclass(frozen=True)
class Servitor:
    """``counts`` / ``upkeep``: pieces of ``item`` per skill level, to call it and each :data:`EATS_EVERY_S`."""

    skill: int
    item: int
    counts: tuple[int, ...]
    upkeep: tuple[int, ...] = ()
    corpse: bool = False
    #: the part of the owner's experience that is left to it
    exp: float = 1.0

    @staticmethod
    def _at(values: tuple[int, ...], level: int) -> int:
        return values[min(max(level, 1), len(values)) - 1] if values else 0

    def count(self, level: int) -> int:
        return self._at(self.counts, level)

    def hourly(self, level: int) -> int:
        """The pieces for one from its call to the end of its life."""
        return self.count(level) + self._at(self.upkeep, level) * int(LIFE_S // EATS_EVERY_S)


_KAT = (3, 4, 1, 3, 5, 3, 4, 4, 5, 6, 6, 7, 5, 6, 7, 9, 7, 8), (0, 0, 1, 1, 1, 2, 2, 3, 3, 3, 4, 4, 5, 5, 5, 5, 6, 6)
_KAI = (1, 1, 1, 2, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4), (1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3)
_QUEEN = (1, 1, 2, 2, 3, 2, 3, 4, 3, 4), (1, 1, 1, 1, 1, 2, 2, 2, 3, 3)
#: the one to call first: those of the third class, then by the experience they leave to the owner
OWN = {v.skill: v for v in (
    Servitor(1406, CRYSTAL_A, (2,), (1,)),  # Feline King
    Servitor(1407, CRYSTAL_A, (2,), (1,)),  # Magnus the Unicorn
    Servitor(1408, CRYSTAL_A, (2,), (1,)),  # Spectral Lord
    Servitor(1331, CRYSTAL_C, *_QUEEN, exp=0.95),  # Feline Queen
    Servitor(1332, CRYSTAL_C, *_QUEEN, exp=0.95),  # Unicorn Seraphim
    Servitor(1333, CRYSTAL_C, *_QUEEN, exp=0.95),  # Nightshade
    Servitor(1276, CRYSTAL_C, *_KAI, exp=0.9),  # Kai the Cat
    Servitor(1277, CRYSTAL_C, *_KAI, exp=0.9),  # Merrow the Unicorn
    Servitor(1278, CRYSTAL_C, *_KAI, exp=0.9),  # Soulless
    Servitor(1334, CRYSTAL_C, (1, 2, 2, 3, 3, 3, 3), (2, 2, 3, 3, 3, 4, 4), corpse=True, exp=0.85),  # Cursed Man
    Servitor(1129, CRYSTAL_C, (2, 3, 3, 2, 4, 2, 4), (1, 1, 2, 3, 3, 4, 4), corpse=True, exp=0.85),  # Reanimated Man
    Servitor(1111, CRYSTAL_D, *_KAT, exp=0.7),  # Kat the Cat
    Servitor(1226, CRYSTAL_D, *_KAT, exp=0.7),  # Boxer the Unicorn
    Servitor(1128, CRYSTAL_D, *_KAT, exp=0.7),  # Shadow
    Servitor(1225, CRYSTAL_D, (1,), exp=0.1),  # Mew the Cat
    Servitor(1227, CRYSTAL_D, (1,), exp=0.1),  # Mirage the Unicorn
    Servitor(1228, CRYSTAL_D, (1,), exp=0.1),  # Silhouette
    Servitor(1154, CRYSTAL_D, (3,), corpse=True, exp=0.1),  # Corrupted Man
)}
#: what a character of :data:`CLASSES` never sells
SUPPLIES = frozenset({v.item for v in OWN.values()}) | frozenset(BEAST_SHOTS)


def crystals(session, hours: float) -> dict[int, int]:
    """What keeps the best servitor of the character out for ``hours`` (item id -> count), ``{}``: it calls none."""
    if getattr(session.char, "class_id", None) not in CLASSES:
        return {}
    levels = {sk.get("id", sk.get("skill_id")): int(sk.get("level", 1)) for sk in getattr(session.char, "skills", ())}
    best = next((v for v in OWN.values() if v.skill in levels), None)
    return {best.item: round(best.hourly(levels[best.skill]) * hours)} if best is not None else {}


def owners(session) -> dict[int, int]:
    """The servitors and pets of us in sight -> whose they are: the character's own and those of its party."""
    out = {}
    char = session.char
    pet = getattr(char, "pet", None)
    if pet:
        out[pet["object_id"]] = char.object_id
    seen = getattr(session, "servitors", None)
    party = getattr(session, "party", None)
    if seen and party is not None:
        names = {str(m.get("name") or "").lower(): oid for oid, m in party.members.items()}
        out |= {oid: names[owner] for oid, name in seen.items() if (owner := name.lower()) in names}
    return out
