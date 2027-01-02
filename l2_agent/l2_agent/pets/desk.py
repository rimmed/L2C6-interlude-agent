"""
Getting a pet as one character does it: the steps it offers to the character's choice, like the desks of the Seven Signs and of
the clan, each ``("pet", what)`` with a score 0-1.

* ``quest``: the next step of the quest for the pet it wants.

    PetDesk -> PetWish   -> PetTaste    does it want one, by its character
            -> PetChoice -> PetBook     which, and by which egg
            -> PetQuests -> QuestRunner the way to it
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable

from ..profession import Hunt
from .choice import PetChoice
from .goods import PetGoods
from .quests import BIG_ADVENTURE, GET_A_PET, LITTLE_WING, Bring, PetQuests, Trees
from .wish import PetWish

log = logging.getLogger(__name__)

#: the trees are of level 55 and their guards of 50, three at each: nothing for one much younger
TREES_FROM = 52


class PetDesk:
    """
    ``keeps``: whether it has a place at its side for a pet at all; ``bold``: levels it trusts itself beyond the usual; ``calm``:
    whether a quest was not put off for deaths; ``got``: told of each new pet.
    """

    def __init__(self, wish: PetWish, quests: PetQuests, goods: PetGoods, merchant: Callable[[int], bool],
                 keeps: Callable[[], bool] = lambda: True, bold: int = 0, calm: Callable[[int], bool] = lambda quest: True,
                 got: Callable[[], None] = lambda: None):
        self.session = quests.session
        self.wish = wish
        self.choice: PetChoice = wish.choice
        self.quests = quests
        self.goods = goods
        self.merchant = merchant
        self.keeps = keeps
        self.bold = bold
        self.calm = calm
        self.got = got

    def open(self) -> bool:
        """Whether it could wish for a pet at all."""
        return self.keeps() and self.choice.best() is not None

    def quest(self) -> int | None:
        """The one it is at or wants to begin."""
        if not self.keeps():
            return None
        begun, (wolf, dragon) = self.quests.under_way(), self.choice.owns()
        if begun is not None and not (begun == GET_A_PET and wolf or begun == LITTLE_WING and dragon):
            return begun  # else it has bought one meanwhile
        pick = self.wish.wants()
        return pick.quest if pick is not None and self.wish.grown(pick) and self.choice.feeds(pick) else None

    def after_hatchling(self) -> bool:
        """It wants a hatchling and may have it, so what the quest asks for is worth keeping."""
        return self.quest() == LITTLE_WING

    def possible(self, quest: int) -> bool:
        """Whether the next step can be done now: the goods, the adena for the way, its dangers."""
        runner, step = self.quests.runner, self.quests.step(quest)
        if isinstance(step, Bring):
            return all(self.merchant(item) for item, _ in step.goods)
        if isinstance(step, Hunt):
            return True  # the hunter looks for a place it can take
        if isinstance(step, Trees):
            return self.session.char.level + self.bold >= TREES_FROM and self.quests.trees.next(time.time()) is not None
        s = self.session
        spawn = s.knowledge.nearest_spawn(step.npc_id, *s.position[:2])
        return spawn is not None and runner.traveller.fare(spawn) is not None and not runner.hard_npc(step.npc_id, self.bold)

    def options(self) -> list[tuple[tuple, float]]:
        self.wish.tick()
        quest = self.quest()
        if quest is None or not self.calm(quest) or not self.possible(quest):
            return []
        begun = quest in self.session.quests
        pick = self.wish.wants() or self.choice.best()
        score = self.wish.score(pick, begun) if pick is not None else 0.5
        return [(("pet", "quest"), score)]

    def run(self, what: str, stop: Callable[[], bool] = lambda: False) -> bool:
        quest = self.quest() if what == "quest" else None
        if quest is None:
            return False
        before = self._pets()
        moved = self.quests.advance(quest, stop)
        if self._pets() - before:
            log.info("It has a pet now: %s", {GET_A_PET: "a wolf", BIG_ADVENTURE: "a strider"}.get(quest, "a hatchling"))
            self.got()
        return moved

    def _pets(self) -> Counter:
        return Counter(i["item_id"] for i in self.session.char.items if self.choice.book.called_by(i["item_id"]) is not None)


__all__ = ["PetDesk"]
