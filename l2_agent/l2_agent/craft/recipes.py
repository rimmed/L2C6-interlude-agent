"""The recipes of the game and those a character has learned."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from l2_client import packets

from ..journal import REFUSED, recorded

log = logging.getLogger(__name__)

#: the skills recipes need: Create Item of the dwarves, Common Craft of everybody
CREATE_ITEM, COMMON_CRAFT = 172, 1320
#: how long the server may take to show the book, or a recipe learned
ANSWER_S = 5.0


@dataclass(frozen=True)
class Recipe:
    """One recipe of the game."""

    #: the number in the packets, and the recipe as an item in the bag
    id: int
    item_id: int
    name: str
    #: the level of the craft skill it needs
    level: int
    dwarven: bool
    success_rate: int
    product_id: int
    product_count: int
    mp: int
    hp: int
    #: (item id, count) of one run
    ingredients: tuple[tuple[int, int], ...]

    @classmethod
    def of(cls, row: dict) -> "Recipe":
        made_of = tuple((int(i["item_id"]), int(i["count"])) for i in row["ingredients"])
        return cls(**{**row, "ingredients": made_of})


class RecipeBook:
    """
    The recipe books of one character. What the character knows is only what the server's own list said: asking to
    make something that is not in the book counts as cheating there.
    """

    def __init__(self, knowledge, session):
        self.knowledge = knowledge
        self.session = session
        self._known: tuple[frozenset[int], list[Recipe]] = (frozenset(), [])

    # -- the game's recipes --------------------------------------------------------------------------------------------

    def making(self, product_id: int) -> list[Recipe]:
        """The recipes that make ``product_id``."""
        return [Recipe.of(r) for r in self.knowledge.recipes(products=[product_id])]

    def by_item(self, item_id: int) -> Recipe | None:
        """The recipe a recipe item teaches."""
        return next((Recipe.of(r) for r in self.knowledge.recipes(item_ids=[item_id])), None)

    # -- the character's -----------------------------------------------------------------------------------------------

    def skill(self, dwarven: bool = True) -> int:
        """The level of the character's craft skill, 0 without it."""
        wanted = CREATE_ITEM if dwarven else COMMON_CRAFT
        return next((int(s["level"]) for s in self.session.char.skills if s["id"] == wanted), 0)

    def open(self, dwarven: bool = True) -> bool:
        """Open the book, so that :meth:`knows` is up to date; ``False`` when the server does not show it."""
        s = self.session
        s.recipe_books.pop(dwarven, None)
        s.send(packets.build_recipe_book_open(dwarven))
        return s.wait_until(lambda: dwarven in s.recipe_books, ANSWER_S)

    def knows(self, recipe: Recipe) -> bool:
        return recipe.id in self.session.recipe_books.get(recipe.dwarven, ())

    def known(self) -> list[Recipe]:
        """The recipes of the books the server has shown."""
        ids = frozenset().union(*self.session.recipe_books.values()) if self.session.recipe_books else frozenset()
        if ids != self._known[0]:
            rows = self.knowledge.recipes(ids=sorted(ids)) if ids else []
            if ids and not rows:
                return []  # the reference is unavailable: asked again next time
            self._known = (ids, [Recipe.of(r) for r in rows])
        return self._known[1]

    def refusal(self, recipe: Recipe) -> str:
        """Why the character can not learn or use ``recipe``; empty when it can."""
        have = self.skill(recipe.dwarven)
        return f"craft level {have}, needs {recipe.level}" if have < recipe.level else ""

    def full(self, dwarven: bool = True) -> bool:
        """Whether the server takes no more recipes into the book."""
        most = getattr(self.session, "storage", {}).get("dwarf_recipes" if dwarven else "recipes", 0)
        return bool(most) and len(self.session.recipe_books.get(dwarven, ())) >= most

    @recorded("recipe_forget", lambda self, recipe: {"recipe": recipe.id, "item": recipe.item_id})
    def forget(self, recipe: Recipe) -> bool:
        """Strike ``recipe`` out of the book, for good."""
        s = self.session
        if not self.open(recipe.dwarven):
            return False
        if self.knows(recipe):
            s.recipe_books.pop(recipe.dwarven, None)
            s.send(packets.build_recipe_book_destroy(recipe.id))
            if not s.wait_until(lambda: recipe.dwarven in s.recipe_books, ANSWER_S):
                self.open(recipe.dwarven)
        gone = recipe.dwarven in s.recipe_books and not self.knows(recipe)
        if gone:
            log.info("Forgot recipe %s (%d)", recipe.name, recipe.id)
        return gone

    @recorded("recipe", lambda self, recipe: {"recipe": recipe.id, "item": recipe.item_id})
    def learn(self, recipe: Recipe) -> bool:
        """Learn ``recipe`` from its item in the bag; ``True`` as well when it is known already."""
        s = self.session
        if recipe.dwarven not in s.recipe_books and not self.open(recipe.dwarven):
            return False
        if self.knows(recipe):
            return True
        why, scroll = self.refusal(recipe), next(iter(s.items_of(recipe.item_id)), None)
        if why or scroll is None:
            s.journal.hint(REFUSED, why or "no recipe in the bag")
            return False
        if self.full(recipe.dwarven):
            s.journal.hint(REFUSED, "the recipe book is full")
            return False
        before = s.item_count(recipe.item_id)
        s.send(packets.build_use_item(scroll["object_id"]))
        s.wait_until(lambda: s.item_count(recipe.item_id) < before, ANSWER_S)
        learned = self.open(recipe.dwarven) and self.knows(recipe)
        if learned:
            log.info("Learned recipe %s (%d)", recipe.name, recipe.id)
        return learned
