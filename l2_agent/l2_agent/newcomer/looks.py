"""How the character looks: the sex, the hair and the face, within what the creation screen offers."""

from __future__ import annotations

import random
from dataclasses import dataclass

#: styles of hair for men and for women, colours of hair, faces (the server's ``CharacterCreate`` refuses others)
HAIR_STYLES, HAIR_COLORS, FACES = {False: 5, True: 7}, 4, 3
#: the share of female characters by race (human, elf, dark elf, orc, dwarf): an estimate
FEMALE = {0: 0.35, 1: 0.5, 2: 0.5, 3: 0.25, 4: 0.45}


@dataclass(frozen=True)
class Looks:
    """What the character looks like."""

    female: bool
    hair_style: int
    hair_color: int
    face: int

    @classmethod
    def choose(cls, race: int, openness: float, rng: random.Random) -> "Looks":
        """A curious player tries what there is, the others often leave what the screen shows first."""
        female = rng.random() < FEMALE.get(race, 0.4)

        def one_of(count: int) -> int:
            return 0 if rng.random() < 0.5 * (1.0 - openness) else rng.randrange(count)

        return cls(female, one_of(HAIR_STYLES[female]), one_of(HAIR_COLORS), one_of(FACES))
