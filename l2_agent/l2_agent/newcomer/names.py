"""The name of a new character, and what a player tries when it is taken."""

from __future__ import annotations

import random

from ..nicks import nick

NAME_MOST = 16
#: so often a player changes the name it wanted; then it thinks of another
VARIANTS = 3


class NameMaker:
    """The names one player tries, one after another, none twice."""

    def __init__(self, seed: str, rng: random.Random):
        self.seed = seed
        self.rng = rng
        self.tried: list[str] = []
        self._wish, self._wishes, self._variants = "", 0, 0

    def first(self) -> str:
        return self._another()

    def after_taken(self) -> str:
        """Somebody has it already: the same with a number or a letter more, later another."""
        while self._variants < VARIANTS:
            self._variants += 1
            name = self._variant(self._wish)
            if name not in self.tried:
                return self._try(name)
        return self._another()

    def after_refused(self) -> str:
        """The server does not allow it: something else."""
        return self._another()

    def _another(self) -> str:
        while True:
            self._wish = nick(self.seed if not self._wishes else f"{self.seed}/{self._wishes}")
            self._wishes += 1
            self._variants = 0
            if self._wish not in self.tried:
                return self._try(self._wish)

    def _try(self, name: str) -> str:
        self.tried.append(name)
        return name

    def _variant(self, name: str) -> str:
        rng = self.rng
        ways = [f"x{name}x", f"{name}{name[-1]}", f"i{name}"] if name[-1].isalpha() else []
        ways += [f"{name.rstrip('0123456789')}{rng.choice((rng.randint(1, 99), rng.randint(1980, 2010)))}"] * 3
        fit = [w for w in ways if len(w) <= NAME_MOST]
        return rng.choice(fit) if fit else name[:NAME_MOST - 2] + str(rng.randint(10, 99))
