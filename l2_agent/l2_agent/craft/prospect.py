"""The craft a dwarf has not learned yet but soon will: which recipes are worth keeping for it."""

from __future__ import annotations

from collections.abc import Callable

from .recipes import CREATE_ITEM, Recipe


class Prospect:
    """
    The skills of one character a few levels on, by the skill trees of its class and of the class it goes for. 2026-12-29
    a dwarf of level 19 on its way to the Artisan sold the recipe of the D-grade soulshots, which it could have used from
    level 20 on.
    """

    def __init__(self, session, goal: Callable[[], int] = lambda: 0):
        self.session = session
        #: the class it goes for, 0: none
        self.goal = goal
        #: class -> its rows of the skill trees
        self._trees: dict[int, list[dict]] = {}

    def level(self, skill_id: int, ahead: int = 0) -> int:
        """The level of ``skill_id`` it has, or can learn within ``ahead`` levels."""
        char = self.session.char
        have = next((int(s["level"]) for s in char.skills if s["id"] == skill_id), 0)
        if ahead <= 0:
            return have
        return max([have, *(int(row["skill_level"]) for class_id in {char.class_id, self.goal()} - {0}
                            for row in self._tree(class_id)
                            if row["skill_id"] == skill_id and row["get_level"] <= char.level + ahead)])

    def grows(self, ahead: int) -> bool:
        """It will make things within ``ahead`` levels that it can not make now."""
        return self.level(CREATE_ITEM, ahead) > self.level(CREATE_ITEM)

    def makes(self, recipe: Recipe, ahead: int) -> bool:
        """It can learn ``recipe`` within ``ahead`` levels, for all its craft skill says."""
        return recipe.dwarven and self.level(CREATE_ITEM, ahead) >= recipe.level

    def _tree(self, class_id: int) -> list[dict]:
        if not self._trees.get(class_id):  # none: the reference may be unavailable, asked again next time
            self._trees[class_id] = self.session.knowledge.skill_tree(class_id)
        return self._trees[class_id]
