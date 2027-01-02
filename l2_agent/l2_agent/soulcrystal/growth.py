"""
Growing a crystal: the quest that gives one (350), which colour and to which stage, and how much dearer the monsters are to a
hunter that raise it. It goes on beside the hunt, any character of 40 can do it, for itself or to sell.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable

from ..dialog import html_text
from .bag import CrystalBag
from .choice import SaChoice
from .price import CrystalPrice
from .rules import COLOR_PAGE, LEVEL, MASTERS, QUEST, SoulRules

log = logging.getLogger(__name__)

#: monsters so many levels over its own are still hunted
OVER = 1
#: a crystal under this stage nobody puts into a weapon: not for sale before, if it can be grown on
SELLS_FROM = 5
#: a crystal for its own weapon is begun so many stages before its monsters raise it all the way
SOON = 3
#: so long after a way to the quest's NPC in vain it is not tried again
VAIN_S = 3600.0
#: pages of the quest from the first to the crystal
PAGES = 12
SCRIPT = "Q00350_EnhanceYourWeapon"


class CrystalGrowth:
    """What one character does to grow a crystal, for its own weapon or for sale."""

    def __init__(self, session, rules: Callable[[], SoulRules | None], bag: CrystalBag, choice: SaChoice, price: CrystalPrice,
                 persona, traveller=None, talker=None, clock: Callable[[], float] = time.time):
        self.session = session
        self.rules = rules
        self.bag = bag
        self.choice = choice
        self.price = price
        self.persona = persona
        self.traveller, self.talker = traveller, talker
        #: crystal -> when it was asked for (in the chat, by a buy store)
        self._asked: dict[int, list[float]] = {}
        self.clock = clock

    def asked_for(self, item_id: int) -> None:
        """Somebody would buy it."""
        self._asked[item_id] = [*self._asked.get(item_id, [])[-9:], self.clock()]

    def demand(self, item_id: int) -> float:
        """How much a crystal is asked for, by who grows one to sell it: a wish counts half after an hour."""
        now = self.clock()
        return sum(0.5 ** ((now - at) / 3600.0) for at in self._asked.get(item_id, ()))

    # -- how far ---------------------------------------------------------------------------------------------------------

    def reachable(self) -> int:
        """The highest stage the monsters it hunts raise a crystal to."""
        rules, level = self.rules(), int(self.session.char.level) + OVER
        return sum(level >= least for least in rules.from_level) if rules is not None else 0

    def goal(self, item_id: int) -> int:
        """To which stage it grows this one: as far as its own weapon needs it, else as far as it can, to sell it."""
        rules, plan = self.rules(), self.choice.plan()
        if plan is not None:
            own = rules.crystals[plan.ability.crystal]
            if own.color == rules.crystals[item_id].color and own.stage >= rules.crystals[item_id].stage:
                return min(own.stage, self.reachable())
        return self.reachable()

    def growing(self) -> int | None:
        """The crystal of the bag that can grow on, ``None``: none, or it is as far as it goes."""
        one, rules = self.bag.one, self.rules()
        return one if one is not None and rules.crystals[one].stage < self.goal(one) else None

    def best_of(self, item_ids) -> int | None:
        """Which of several it goes on with: the one for its weapon, else the one with the most left to win."""
        rules, plan = self.rules(), self.choice.plan()
        color = rules.crystals[plan.ability.crystal].color if plan is not None else ""
        able = [i for i in item_ids if rules.crystals[i].stage < self.goal(i)]
        return max(able, key=lambda i: (rules.crystals[i].color == color, rules.crystals[i].stage), default=None)

    def for_sale(self, item_id: int) -> bool:
        """Whether it is done with a crystal that is not for its own weapon."""
        plan = self.choice.plan()
        if plan is not None and plan.ability.crystal == item_id:
            return False
        rules = self.rules()
        stage = rules.crystals[item_id].stage
        return stage >= SELLS_FROM and (stage >= self.goal(item_id) or self.demand(item_id) > 0.5)

    # -- on the hunt -----------------------------------------------------------------------------------------------------

    def brings(self, npc_id: int) -> float:
        """What a kill of the monster is worth for the crystal it grows, in adena."""
        rules = self.rules()
        one = self.growing() if rules is not None and int(npc_id) in rules.monsters else None
        if one is None:
            return 0.0
        chance, after = rules.raises(npc_id, one), rules.next(one)
        return chance * (self.price.worth(after) - self.price.worth(one)) * (0.6 + 0.8 * self.keen())

    def keen(self) -> float:
        """How much the player cares for crystals: for its own weapon, or for what they bring."""
        p = self.persona
        return max(p.economy, max(p.progress, p.pvp) if self.choice.plan() is not None else 0.0)

    # -- a new one -------------------------------------------------------------------------------------------------------

    def color(self) -> str:
        """The colour it takes: the one for its weapon, else what is asked for most and what most weapons take."""
        rules, plan = self.rules(), self.choice.plan()
        if plan is not None and rules.crystals[plan.ability.crystal].stage <= self.reachable() + SOON:
            return rules.crystals[plan.ability.crystal].color
        stage = max(self.reachable(), SELLS_FROM)
        return max(COLOR_PAGE, key=lambda c: (self.demand(rules.id_of(c, stage)) + 1.0) * rules.takers.get(rules.id_of(c, stage), 0)
                   * (0.8 + 0.4 * self._whim(c)))

    def _whim(self, color: str) -> float:
        """A part of 0-1 of the player's own: not everybody reckons alike."""
        p = self.persona
        return (sum(ord(c) for c in color) * (1.0 + p.openness) + 7.0 * p.economy + 5.0 * p.risk) % 1.0

    def due(self) -> float:
        """How much it wants to go to the quest's NPC: for a new crystal, or only for the quest, without which none grows; 0: not now."""
        rules = self.rules()
        if rules is None or self.session.char.level < LEVEL or self.clock() - float(self.bag.kept.get("asked") or 0.0) < VAIN_S:
            return 0.0
        plan, growing = self.choice.plan(), self.growing()
        if growing is not None:
            return 0.0 if QUEST in self.session.quests else 0.4 + 0.4 * self.keen()
        if self.bag.carried() and not self._spare():
            return 0.0
        if plan is not None and plan.ability.crystal in {**self.bag.carried(), **self.bag.stored()}:
            plan = None  # the one for its weapon is there
        # one for sale is worth it once the stage somebody puts into a weapon is in reach, or nearly
        if plan is None and self.reachable() < SELLS_FROM - 1:
            return 0.0
        return 0.3 + 0.4 * self.keen() + (0.1 if plan is not None else 0.0)

    def _spare(self) -> bool:
        """All crystals of the bag are done: they make room in the warehouse for a new one."""
        return all(self.for_sale(i) or i == self._own() for i in self.bag.carried())

    def _own(self) -> int:
        plan = self.choice.plan()
        return plan.ability.crystal if plan is not None else 0

    def master(self) -> int | None:
        """The nearest NPC of the quest."""
        return self.traveller.nearest_anywhere(MASTERS) if self.traveller is not None else None

    def take(self) -> bool:
        """To the quest's NPC: the quest, when it has not got it, and a crystal of the colour it wants, when it has none."""
        rules, s = self.rules(), self.session
        if (carried := self.bag.carried()) and self.growing() is None and not self.bag.stow(set(carried)):
            return self._vain("no room for a new crystal")
        npc, had = self.master(), self.bag.carried()
        if npc is None:
            return self._vain("no way to the quest's NPC")
        color = self.color()
        dialog, taken = self.traveller.visit(npc), set()
        for _ in range(PAGES):
            link = self._link(dialog, npc, color, taken, not had)
            if link is None:
                break
            taken.add(link.command)
            said = self.talker.follow(link)
            s.wait_until(lambda: self.bag.carried() != had, 0.5)
            if said is None or not had and self.bag.carried():
                break
            dialog = said
        asked = time.time()
        from l2_client import packets  # noqa: PLC0415 (the simulations need no client)

        s.send(packets.build_request_quest_list())
        s.wait_until(lambda: s.quests_at >= asked and QUEST in s.quests, 3.0)
        got = QUEST in s.quests and bool(self.bag.carried())
        if not got:
            return self._vain("no crystal: " + (html_text(dialog.html)[:80] if dialog is not None else "no answer"))
        log.info("A soul crystal: %s", ", ".join(s.knowledge.item_name(i) for i in self.bag.carried()))
        return True

    def _link(self, dialog, npc: int, color: str, taken: set[str], new: bool):
        """The way on through the quest's pages: the crystal's colour first (``new``: it wants one), never the way out of the quest."""
        if dialog is None:
            return None
        links = [lk for lk in dialog.links if lk.command not in taken and "exit.htm" not in lk.command]
        pages = (rf"{SCRIPT} {npc}{re.escape(COLOR_PAGE[color])}$", rf"{SCRIPT} {npc}-0[2-8]\.htm$") if new else (rf"{SCRIPT} {npc}-0[24]\.htm$",)
        for pattern in (*pages, rf"{SCRIPT}$", r"_Quest$|^Quest$|^Script$"):
            if (found := next((lk for lk in links if re.search(pattern, lk.command)), None)) is not None:
                return found
        return None

    def _vain(self, why: str) -> bool:
        self.bag.kept["asked"] = self.clock()
        log.info("No soul crystal for now: %s", why)
        return False


__all__ = ["CrystalGrowth"]
