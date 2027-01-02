"""
The quests that give a pet: "Get a Pet" (419) the collar of a wolf, "Little Wing" (420) the flute of a hatchling, "Little Wing's Big
Adventure" (421) the bugle of a strider for the flute of a grown hatchling. Each is a plan, as the quests of the class changes are
(:mod:`..profession`): what to do next from the stage of the quest and the bag.

What the scripts do that their pages do not tell:

* 419 stays at stage 1 to its end. The three friends of Martin are remembered by the server alone, so the agent remembers whom it
  asked; one wrong answer of ten in the test, and all three are to be asked again.
* 420: the egg sets the odds of the hatchling (:data:`EGGS`). The better Fairy Stone costs four times as much, breaks when one kills
  certain monsters of the Enchanted Valley and moves the odds by a tenth at the most: the agent makes the plain one.
* 421: Mimyu wants to see the hatchling twice, before the trees and after them, and the third time it is to be back in its flute. The
  stage says the same after the trees all along, so the agent remembers whether she has seen it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..journal import recorded
from ..profession import Has, Hunt, Talk
from ..quests import QuestRunner
from .memory import PetMemory
from .taste import HATCHLINGS, STAR, TWILIGHT, WIND
from .trees import FairyTrees

log = logging.getLogger(__name__)

GET_A_PET, LITTLE_WING, BIG_ADVENTURE = 419, 420, 421
#: they are for who wants a pet, not among the other quests a player may do
PET_QUESTS = frozenset((GET_A_PET, LITTLE_WING, BIG_ADVENTURE))
WOLF_COLLAR = 2375
FLUTES = {3500: WIND, 3501: STAR, 3502: TWILIGHT}
#: each flute becomes the bugle of its strider
BUGLES = {flute: flute + 922 for flute in FLUTES}

MARTIN, FRIENDS = 30731, (30256, 30072, 30091)
LOVERS_LIST, PROOFS = 3417, 50
#: the list Martin gives a player of each race -> (the proof it asks for, the monsters that have it)
SLAYERS_LISTS = {3418: (3423, (20103, 20106, 20108)), 3419: (3424, (20460, 20308, 20466)), 3420: (3425, (20025, 20105, 20034)),
                 3421: (3426, (20474, 20476, 20478)), 3422: (3427, (20403, 20508))}
#: the test has ten questions; a player thinks a few seconds over each
QUESTIONS, THINKS_S = 10, 4.0

COOPER, CRONOS, MARIA, BYRON, MIMYU = 30829, 30610, 30608, 30711, 30747
FAIRY_STONE, STONE_LIST, JUICE = 3816, 3818, 3821
TOAD_LORD, TOAD_SKIN, SKINS = 20231, 3820, 10
#: what the stone is made of beside the skins: coal, charcoal, a gemstone D, silver nuggets
STONE_GOODS = {1870: 10, 1871: 10, 2130: 1, 1873: 3}
EGGS_WANTED = 20
#: how long one hunt for a quest lasts before the player thinks of something else, and the deaths that end it
HUNT_S, DEATHS = 1200.0, 3


@dataclass(frozen=True)
class Egg:
    """One of the five mothers: whom to ask, what she gives, who has her eggs, the chance of each kind in percent."""

    name: str
    mother: int
    scale: int
    egg: int
    monster: int
    #: in the order of :data:`.taste.HATCHLINGS`
    odds: tuple[int, int, int]

    def chance(self, sort: str) -> float:
        return self.odds[HATCHLINGS.index(sort)] / 100.0


EGGS = (Egg("Exarion", 30748, 3822, 3823, 20580, (50, 35, 15)), Egg("Zwov", 30749, 3824, 3825, 20233, (100, 0, 0)),
        Egg("Kalibran", 30750, 3826, 3827, 20551, (70, 30, 0)), Egg("Suzet", 30751, 3828, 3829, 20270, (65, 30, 5)),
        Egg("Shamhai", 30752, 3830, 3831, 20202, (85, 15, 0)))


@dataclass(frozen=True)
class Exam(Talk):
    """Martin's test."""


@dataclass(frozen=True)
class Show(Talk):
    """A talk with the hatchling at its side, or back in its flute (``out``)."""

    out: bool = True


@dataclass(frozen=True)
class Trees:
    """The hatchling at the Fairy Trees (:mod:`.trees`)."""


@dataclass(frozen=True)
class Bring:
    """Things from outside the quest are missing: item id -> how many more."""

    goods: tuple[tuple[int, int], ...]


Step = Talk | Hunt | Exam | Bring | Show | Trees


def wolf(_cond: int, has: Has, asked: frozenset[int] | set[int]) -> Step:
    """``asked``: the friends of Martin it talked with since it got the list for them."""
    for paper, (proof, monsters) in SLAYERS_LISTS.items():
        if has(paper):
            return Hunt(monsters, proof, PROOFS) if has(proof) < PROOFS else Talk(MARTIN)
    return next((Talk(f) for f in FRIENDS if f not in asked), Exam(MARTIN))


def hatchling(cond: int, has: Has, egg: Egg | None) -> Step:
    """``egg``: the one it would choose; once it has asked a mother it stays with her."""
    if cond == 1:
        return Talk(CRONOS, ("30610-05.htm",))
    if cond == 2 and not has(FAIRY_STONE):
        if has(TOAD_SKIN) < SKINS:
            return Hunt((TOAD_LORD,), TOAD_SKIN, SKINS)
        if lacks := tuple((i, n - has(i)) for i, n in STONE_GOODS.items() if has(i) < n):
            return Bring(lacks)
        return Talk(MARIA)
    if cond in (2, 3):
        return Talk(CRONOS if cond == 2 else BYRON)
    if cond in (4, 7):
        return Talk(MIMYU)
    chosen = next((e for e in EGGS if has(e.scale)), None)
    if chosen is None:
        return Talk((egg or EGGS[0]).mother)
    return Hunt((chosen.monster,), chosen.egg, EGGS_WANTED) if has(chosen.egg) < EGGS_WANTED else Talk(chosen.mother)


def strider(cond: int, seen: bool) -> Step:
    """``seen``: Mimyu has looked at the hatchling after the trees."""
    return Trees() if cond == 2 else Show(MIMYU, out=cond == 1 or not seen)


class PetQuests:
    """
    Takes one character through them, a step at a time. ``egg``: which one it would choose now. ``bring``: gets the missing goods
    from merchants near by, as far as they have them. ``trees``: the hatchling's fight for 421, which is not done without.
    """

    def __init__(self, runner: QuestRunner, egg: Callable[[], Egg | None], bring: Callable[[dict[int, int]], object],
                 trees: FairyTrees | None = None, memory: PetMemory | None = None):
        self.runner = runner
        self.session = runner.session
        self.egg = egg
        self.bring = bring
        self.trees = trees
        self.memory = memory or PetMemory()

    def under_way(self) -> int | None:
        """The quest it has taken."""
        return next((q for q in (BIG_ADVENTURE, LITTLE_WING, GET_A_PET) if q in self.session.quests), None)

    def step(self, quest: int) -> Step:
        """What comes next in ``quest``, taken or not."""
        cond, has = self.session.quests.get(quest), self.session.item_count
        if cond is None:
            return Talk({LITTLE_WING: COOPER, BIG_ADVENTURE: CRONOS}.get(quest, MARTIN))
        if quest == BIG_ADVENTURE:
            return strider(cond, self.memory.seen)
        return hatchling(cond, has, self.egg() if cond == 5 else None) if quest == LITTLE_WING else wolf(cond, has, self.memory.asked)

    def needs_goods(self) -> bool:
        """The Fairy Stone is still to be made."""
        return self.session.quests.get(LITTLE_WING, 0) <= 2 and not self.session.item_count(FAIRY_STONE)

    def lacks(self) -> dict[int, int]:
        """The goods for the Fairy Stone that are not in the bag yet."""
        s = self.session
        return {i: n - s.item_count(i) for i, n in STONE_GOODS.items() if s.item_count(i) < n} if self.needs_goods() else {}

    @recorded("pet_quest", lambda self, quest, stop=None: {"quest": quest, "step": repr(self.step(quest)),
                                                           "cond": self.session.quests.get(quest)})
    def advance(self, quest: int, stop: Callable[[], bool] = lambda: False) -> bool:
        """Do the next step; whether it brought the quest on (its stage, its items, a friend asked, the pet)."""
        s, runner = self.session, self.runner
        facts = runner.book.facts(quest)
        runner.refresh()
        if quest == GET_A_PET and quest not in s.quests:
            self.memory.ask_again()
        step, before = self.step(quest), self._mark(facts)
        log.info("[%s] stage %s: %s", facts.name, s.quests.get(quest), step)
        if isinstance(step, Bring):
            self.bring(dict(step.goods))
        elif isinstance(step, Hunt):
            self._hunt(step, facts, stop)
        elif isinstance(step, Trees):
            self.memory.seen = False
            self.trees.visit(stop)
        else:
            runner.area = None
            if not runner.traveller.go_to_npc(step.npc_id):
                return False
            if isinstance(step, Show) and not self._side(step.out):
                return False
            if isinstance(step, Exam):
                self._exam(facts)
            elif isinstance(step, Show):
                stage = s.quests.get(quest)
                self.memory.seen = runner.advance(step.npc_id, facts) is not None and step.out and stage == 3
            elif runner.advance(step.npc_id, facts, prefer=step.prefer) is not None and step.npc_id in FRIENDS:
                self.memory.ask(step.npc_id)
            s.idle(0.5)
        runner.refresh()
        return self._mark(facts) != before

    def _mark(self, facts) -> tuple:
        s = self.session
        return (s.quests.get(facts.id), len(self.memory.asked), self.memory.seen, self.trees.visits if self.trees is not None else 0,
                tuple(map(s.item_count, (WOLF_COLLAR, *FLUTES, *BUGLES.values(), *STONE_GOODS))),
                tuple(map(s.item_count, facts.quest_items)))

    def _side(self, out: bool) -> bool:
        """The hatchling at its side, or in its flute."""
        control = self.trees.control
        here = control.pet is not None and control.kind is not None and control.kind.item in FLUTES
        if here == out:
            return not out or control.obeys
        if control.pet is not None and not control.send_back():
            return False
        flute = next((i for i in self.session.char.items if i["item_id"] in FLUTES), None)
        return not out or flute is not None and control.call(flute["object_id"])

    def _hunt(self, step: Hunt, facts, stop: Callable[[], bool]) -> None:
        s, runner = self.session, self.runner
        area = runner.hunter.go_to_monsters(step.monsters, interrupt=stop)
        if area is None:
            return
        runner.traveller.scope, runner.area = None, area
        result = runner.hunt_spread(replace(facts, kill_npcs=list(step.monsters)), timeout=HUNT_S, max_deaths=DEATHS,
                                    until=lambda: s.item_count(step.item) >= step.count or stop())
        log.info("[%s] %d of %d %s: %s", facts.name, s.item_count(step.item), step.count, s.knowledge.item_name(step.item), result)

    def _exam(self, facts) -> None:
        """Every player has the answers from a friend or a guide."""
        s, runner = self.session, self.runner
        page = runner.open(MARTIN, facts)
        for _ in range(QUESTIONS + 1):  # the start of the test, then the questions
            link = next((lk for lk in page.links if lk.command.endswith((" right", " test"))), None) if page is not None else None
            if link is None:
                break
            s.idle(THINKS_S)
            page = runner.talker.follow(link)
        self.memory.ask_again()  # passed, or to be done all over


__all__ = ["BIG_ADVENTURE", "BUGLES", "EGGS", "FLUTES", "GET_A_PET", "LITTLE_WING", "PET_QUESTS", "WOLF_COLLAR", "Bring", "Egg", "PetQuests"]
