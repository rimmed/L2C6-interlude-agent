"""Work with the hands: breaking gear into crystals and making things by a recipe, resting when the MP runs out."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Callable

from l2_client import packets

from ..journal import FAILED, INTERRUPTED, OK, REFUSED, recorded
from .bill import Step
from .recipes import ANSWER_S, Recipe, RecipeBook

log = logging.getLogger(__name__)

CRYSTALLIZE = 248
#: grade -> (the level of Crystallize it takes, the crystal)
CRYSTALS = {"D": (1, 1458), "C": (2, 1459), "B": (3, 1460), "A": (4, 1461), "S": (5, 1462)}
#: the server makes one thing in 0.3 s at most (FloodProtectorManufactureInterval); nobody clicks that fast
CLICK_S = 0.7
#: how long after the materials are gone the product may take to show up in the bag (none: the attempt failed)
PRODUCT_S = 1.5
#: a rest for this part of the bar or more is worth a store: it takes minutes
STALL_MP = 0.3
#: MP to rest up to, of the full bar, and how long it may stand still before the rest is given up
RESTED, STUCK_S = 0.95, 60.0
#: "While you are engaged in combat, you cannot operate a private store or private workshop": crafting is refused too
IN_COMBAT_MESSAGE, IN_COMBAT = 1135, "in combat"
#: the server makes nothing while somebody asks for a trade or a party; the question is over in 15 seconds: it is tried so often
#: again, after so many seconds. 2026-12-31 40 batches with 1607 runs were given up for one such refusal
TRIES, TRY_AGAIN_S = 5, 4.0
#: a trade window somebody opened has so long to come to an end before it is cancelled: nothing is made beside it
WINDOW_S = 20.0
#: a monster farther off than this attacks no more
ATTACK_REACH = 2500.0


@dataclass
class Made:
    """What came of an order: runs asked for, runs done, pieces made, and why it stopped early."""

    asked: int
    runs: int = 0
    pieces: int = 0
    stopped: str = ""


def judge_made(_workshop, made: Made, details: dict) -> tuple[str, str]:
    details.update(runs=made.runs, pieces=made.pieces)
    if made.runs >= made.asked:
        return OK, ""
    status = {"interrupted": INTERRUPTED, IN_COMBAT: INTERRUPTED, "no answer": FAILED}.get(made.stopped, REFUSED)
    return status, f"{made.stopped} after {made.runs} of {made.asked}"


class Workshop:
    """
    The hands of one character. A player crafts where it stands or sits, but not in combat, and a monster comes to
    one that rests in the field: the work stops then, and whoever ordered it decides what to do about the monster.
    """

    def __init__(self, book: RecipeBook, session):
        self.book = book
        self.session = session
        #: seconds spent resting for MP so far
        self.waited = 0.0
        #: told of the MP the work under way still takes, 0: it is over (a healer in another window: :mod:`.mana`)
        self.tell_mana: Callable[[float], None] = lambda _mp: None
        #: the own store while it rests: opens it (``True``; whether it sits in one then), closes it (``False``). The MP comes back in a
        #: store as well, and nine tenths of the time at the bench are rest: 2027-01-01 the ads of crafters without a store sent 53 of
        #: 59 buyers on a vain way in three hours
        self.stall: Callable[[bool], bool] = lambda _open: False
        #: whether that store has to close: something of it is promised since
        self.stall_over: Callable[[], bool] = lambda: False
        #: the MP of the steps after the one it is at
        self._later = 0.0

    # -- crystals ------------------------------------------------------------------------------------------------------

    def crystal_of(self, item: dict) -> int | None:
        """The crystal the character can get out of ``item`` of its bag; ``None``: none, or it is worn."""
        s = self.session
        row = s.knowledge.item(item["item_id"])
        if row is None or row["type"] not in ("Weapon", "Armor") or item.get("equipped"):
            return None
        need, crystal = CRYSTALS.get(row["crystal_type"], (99, None))
        have = next((int(k["level"]) for k in s.char.skills if k["id"] == CRYSTALLIZE), 0)
        return crystal if have >= need else None

    @recorded("crystallize", lambda self, item: {"item": item["item_id"]})
    def crystallize(self, item: dict) -> int:
        """Break ``item`` of the bag into crystals; how many came out."""
        s, crystal = self.session, self.crystal_of(item)
        if crystal is None:
            s.journal.hint(REFUSED, "worn, no grade, or the skill is too low")
            return 0
        before = s.item_count(crystal)
        s.transact(packets.build_crystallize_item(item["object_id"], 1))
        s.wait_until(lambda: s.item_count(crystal) > before, ANSWER_S)
        return s.item_count(crystal) - before

    # -- things --------------------------------------------------------------------------------------------------------

    def possible(self, recipe: Recipe) -> int:
        """How many runs the materials in the bag are enough for."""
        return min((self.session.item_count(i) // n for i, n in recipe.ingredients), default=0)

    @recorded("craft", lambda self, recipe, runs=1, *_, **__: {
        "recipe": recipe.id, "product": recipe.product_id, "asked": runs}, judge_made)
    def craft(self, recipe: Recipe, runs: int = 1, interrupted: Callable[[], bool] = lambda: False) -> Made:
        """
        Make ``recipe`` ``runs`` times, sitting down for MP in between. ``interrupted``: something else comes first
        (a monster); it is asked before each run and during the rest.
        """
        s, made = self.session, Made(runs)
        made.stopped = self._refusal(recipe)
        try:
            self._craft(recipe, made, interrupted)
        finally:
            self.tell_mana(0.0)
        self._stand()
        log.info("Crafted %s: %d pieces in %d of %d runs %s", recipe.name, made.pieces, made.runs, runs, made.stopped)
        return made

    def _craft(self, recipe: Recipe, made: Made, interrupted: Callable[[], bool]) -> None:
        s, runs, refused = self.session, made.asked, 0
        while not made.stopped and made.runs < runs:
            self.tell_mana(recipe.mp * (runs - made.runs) + self._later)
            if interrupted() or s.world.dead:
                made.stopped = "interrupted"
            elif self._attacked():
                made.stopped = IN_COMBAT
            elif not self.possible(recipe):
                made.stopped = "no materials"
            elif s.char.cur_mp < recipe.mp:
                since = time.time()
                made.stopped = self._rest(recipe.mp, recipe.mp * (runs - made.runs), interrupted)
                self.waited += time.time() - since
            else:
                asked = time.time()
                pieces = self._once(recipe)
                if pieces is None:
                    refused += 1
                    if self._refused_since(asked):
                        made.stopped = IN_COMBAT
                    elif refused >= TRIES:
                        made.stopped = "no answer"
                    elif getattr(s, "trade", None) is not None:
                        if not s.wait_until(lambda: s.trade is None or interrupted(), WINDOW_S):
                            s.transact(packets.build_trade_done(False))
                            s.wait_until(lambda: s.trade is None, TRY_AGAIN_S)
                    else:
                        s.idle(TRY_AGAIN_S)
                else:
                    refused = 0
                    made.runs += 1
                    made.pieces += pieces

    def work(self, steps: list[Step], interrupted: Callable[[], bool] = lambda: False) -> Made:
        """
        The parts one after the other, then the thing itself; what came of the thing. A part that was not finished
        stops the work: what is made stays in the bag, and the next order goes on from there.
        """
        *parts, last = steps
        self._later = float(sum(step.recipe.mp * step.runs for step in steps))
        try:
            for step in parts:
                self._later -= step.recipe.mp * step.runs
                made = self.craft(step.recipe, step.runs, interrupted)
                if made.runs < step.runs:
                    return Made(last.runs, stopped=made.stopped)
            self._later = 0.0
            return self.craft(last.recipe, last.runs, interrupted)
        finally:
            self._later = 0.0

    def _attacked(self) -> bool:
        now, s = time.time(), self.session
        # 2026-12-28 two came back to life in the town and could not work: what had killed them was still on the radar
        return any(m.get("attacking_me_until", 0.0) > now and ("x" not in m or s.distance(m["x"], m["y"]) < ATTACK_REACH)
                   for m in s.world.char.radar.entries.values())

    def _refused_since(self, asked: float) -> bool:
        return any(at >= asked and m == IN_COMBAT_MESSAGE for at, m in self.session.system_messages)

    def _refusal(self, recipe: Recipe) -> str:
        s = self.session
        if recipe.dwarven not in s.recipe_books:
            self.book.open(recipe.dwarven)
        if not self.book.knows(recipe):
            return "recipe not known"
        if s.char.max_mp and recipe.mp > s.char.max_mp:
            return f"needs {recipe.mp} MP, has {s.char.max_mp} at most"
        return self.book.refusal(recipe)

    def _once(self, recipe: Recipe) -> int | None:
        """One run: the pieces made (0: the attempt failed), ``None`` when the server did nothing."""
        s = self.session
        first = recipe.ingredients[0][0]
        materials, product = s.item_count(first), s.item_count(recipe.product_id)
        asked = time.time()
        s.send(packets.build_recipe_make_self(recipe.id))
        # the server's "success" comes before the work as well: only the bag tells what happened
        s.wait_until(lambda: s.item_count(first) < materials or self._refused_since(asked), ANSWER_S)
        if s.item_count(first) >= materials:
            return None
        s.wait_until(lambda: s.item_count(recipe.product_id) > product, PRODUCT_S)
        s.idle(CLICK_S)
        return max(s.item_count(recipe.product_id) - product, 0)

    def _rest(self, least: float, wanted: float, interrupted: Callable[[], bool]) -> str:
        """
        Sit until there is MP for ``wanted`` or the bar is nearly full, but for ``least`` in any case; why it was
        broken off, empty when not.
        """
        s, char = self.session, self.session.char
        goal = max(least, min(wanted, char.max_mp * RESTED))
        sells = False
        if goal - char.cur_mp >= char.max_mp * STALL_MP:
            self._stand()
            sells = self.stall(True)
        try:
            return self._sit_until(goal, sells, interrupted)
        finally:
            if sells:
                self.stall(False)

    def _sit_until(self, goal: float, sells: bool, interrupted: Callable[[], bool]) -> str:
        s, char = self.session, self.session.char
        best, since = char.cur_mp, time.time()
        while char.cur_mp < goal:
            if sells and self.stall_over():
                self.stall(False)
                sells = self.stall(True)  # with what is left
            # the server closes a store that is sold out
            if not s.world.sitting and not (sells and getattr(char, "private_store_type", 0)):
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: s.world.sitting, 3.0)
            if interrupted() or s.world.dead:
                return "interrupted"
            if self._attacked():
                return IN_COMBAT
            if char.cur_mp > best:
                best, since = char.cur_mp, time.time()
            elif time.time() - since > STUCK_S:
                return "no MP"
            s.idle(1.0)
        return ""

    def _stand(self) -> None:
        s = self.session
        if s.world.sitting and not s.world.dead:
            s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: not s.world.sitting, 3.0)
