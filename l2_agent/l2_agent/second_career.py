"""
The second class change: three quests for the class's three marks (:mod:`.second_quests`), then the class master at
level 40. What the character needs for one quest is tried again and again; a quest that does not get on is asked about
(:mod:`.quest_advisor`) and at last set aside for the next one.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, replace

from l2_client import packets

from .craft.recipes import RecipeBook
from .craft.workshop import CRYSTALS, Workshop
from .dialog import html_text
from .geomap import FAR_NODE_BITS, NODE_BITS
from .hunting import Hunter
from .journal import recorded
from .knowledge import Point
from .mind.servitor import ServitorKeeper
from .navigation import WARY
from .profession import Career, Hunt, Talk
from .quest_advisor import QuestAdvisor
from .quests import QuestRunner
from .roles import mp_cost
from .second_quests import MARK_QUESTS, Ambush, Craft, Duel, LastBlow, MarkQuest, Meet, Step, Tour
from .servitors import BEAST_SHOTS, CRYSTAL_D
from .session import Session
from .tactics.view import roots
from .travel import IN_TOWN, LONG_FIGHT_S, SCROLL_OF_ESCAPE, Traveller
from .trial_report import TrialReport

log = logging.getLogger(__name__)

GRADES = {crystal: grade for grade, (_, crystal) in CRYSTALS.items()}
QUEST_LEVEL, CHANGE_LEVEL = 39, 40
#: the quests' monsters are up to this many levels above a character of 39
MONSTER_LEVELS = 6
#: a hunt before the character looks at what else there is to do; the fight with monsters that came for a talk
HUNT_S, AMBUSH_S = 1200.0, 180.0
#: Scrolls of Escape: bought in a town when fewer than the first, so many, with at least so much adena
SCROLLS_MIN, SCROLLS_BUY, SCROLLS_ADENA = 4, 10, 20000
#: steps without any progress before the model is asked, and before the quest is set aside for a while; deaths without
#: progress and time without it that end the patience as well
ASK_AFTER, GIVE_UP_AFTER, DEATHS, PATIENCE_S, ASIDE_S = 2, 7, 8, 5400.0, 3600.0
#: the quest's weapon is taken in hand when the marked monster is down to this share of its HP
LAST_BLOWS = 0.5  # a bow of grade C took 500 of 1593 at one shot
#: a monster a kill has raised is fought so many times in one hunt; then the character minds it no more
RAISED_TRIES = 4
#: the server tells the quest of a death 2.5 s after it (Attackable.onKillDelay): the weapon stays in hand so long
KILL_SEEN_S = 5.0
#: on the ways of the quests the character keeps away from monsters down to so many levels below it: one ant of level
#: 30 is nothing at 40, the passage full of them killed fifteen characters in an hour
NEST_WARY = 15
#: a duel of the servitors: this long at most, the servitor this healthy before, the order to attack again so often
DUEL_S, FRESH, REST_S, ORDER_S = 240.0, 0.97, 120.0, 4.0
#: ... it gets so long for that, and fights with this much after it; the summoner's skill that heals it
MEND_S, FIT, SERVITOR_HEAL = 300.0, 0.8, 1127
SERVITOR_ATTACK = 22
#: the other servitor of a duel is one for everybody and comes back 180 s after it lost
RIVAL_BACK_S = 190.0
#: the cast of a root takes this long at most
ROOT_CAST_S = 4.0
#: what a quest wants beside its own items: materials, arrows for its bow, and its weapons, which can be sold
SUPPLIES = {212: {3027}, 216: {1458}, 218: {3026}, 221: {1458, 1867}, 224: {3028, 17}, 229: {3029}, 230: {CRYSTAL_D, *BEAST_SHOTS}, 232: {1341}}


@dataclass(frozen=True)
class SecondProfession:
    """A second class: the first one it follows, its three quests and who changes the class."""

    class_id: int
    name: str
    base: int
    quest_ids: tuple[int, int, int]
    script: str
    masters: tuple[int, ...]

    @property
    def quests(self) -> tuple[MarkQuest, ...]:
        return tuple(MARK_QUESTS[q] for q in self.quest_ids)


_FIGHTER = ("ElfHumanFighterChange2", (30109, 30187, 30689, 30849, 30900, 31276, 31321, 31965))
_WIZARD = ("ElfHumanWizardChange2", (30115, 30174, 30176, 30694, 30854, 31331, 31755, 31996))
_CLERIC = ("ElfHumanClericChange2", (30120, 30191, 30857, 30905, 31279, 31328, 31968))
_DARK = ("DarkElfChange2", (30195, 30699, 30474, 31324, 30862, 30910, 31285, 31334, 31974, 32096))
_ORC = ("OrcChange2", (30513, 30681, 30704, 30865, 30913, 31288, 31326, 31336, 31977))
_WAREHOUSE = ("DwarfWarehouseChange2", (30511, 30676, 30685, 30845, 30894, 31269, 31314, 31958))
_SMITH = ("DwarfBlacksmithChange2", (30512, 30677, 30687, 30847, 30897, 31272, 31317, 31961))

SECOND_PROFESSIONS = {p.class_id: p for p in (
    SecondProfession(2, "Gladiator", 1, (211, 217, 222), *_FIGHTER),
    SecondProfession(3, "Warlord", 1, (211, 217, 223), *_FIGHTER),
    SecondProfession(5, "Paladin", 4, (212, 217, 226), *_FIGHTER),
    SecondProfession(6, "Dark Avenger", 4, (212, 217, 229), *_FIGHTER),
    SecondProfession(8, "Treasure Hunter", 7, (213, 217, 225), *_FIGHTER),
    SecondProfession(9, "Hawkeye", 7, (213, 217, 224), *_FIGHTER),
    SecondProfession(12, "Sorcerer", 11, (214, 217, 228), *_WIZARD),
    SecondProfession(13, "Necromancer", 11, (214, 217, 229), *_WIZARD),
    SecondProfession(14, "Warlock", 11, (214, 217, 230), *_WIZARD),
    SecondProfession(16, "Bishop", 15, (215, 217, 226), *_CLERIC),
    SecondProfession(17, "Prophet", 15, (215, 217, 227), *_CLERIC),
    SecondProfession(20, "Temple Knight", 19, (212, 218, 226), *_FIGHTER),
    SecondProfession(21, "Sword Singer", 19, (211, 218, 222), *_FIGHTER),
    SecondProfession(23, "Plainswalker", 22, (213, 218, 225), *_FIGHTER),
    SecondProfession(24, "Silver Ranger", 22, (213, 218, 224), *_FIGHTER),
    SecondProfession(27, "Spellsinger", 26, (214, 218, 228), *_WIZARD),
    SecondProfession(28, "Elemental Summoner", 26, (214, 218, 230), *_WIZARD),
    SecondProfession(30, "Elder", 29, (215, 218, 226), *_CLERIC),
    SecondProfession(33, "Shillien Knight", 32, (212, 219, 229), *_DARK),
    SecondProfession(34, "Bladedancer", 32, (211, 219, 222), *_DARK),
    SecondProfession(36, "Abyss Walker", 35, (213, 219, 225), *_DARK),
    SecondProfession(37, "Phantom Ranger", 35, (213, 219, 224), *_DARK),
    SecondProfession(40, "Spellhowler", 39, (214, 219, 228), *_DARK),
    SecondProfession(41, "Phantom Summoner", 39, (214, 219, 230), *_DARK),
    SecondProfession(43, "Shillien Elder", 42, (215, 219, 227), *_DARK),
    SecondProfession(46, "Destroyer", 45, (211, 220, 223), *_ORC),
    SecondProfession(48, "Tyrant", 47, (211, 220, 222), *_ORC),
    SecondProfession(51, "Overlord", 50, (215, 220, 232), *_ORC),
    SecondProfession(52, "Warcryer", 50, (215, 220, 233), *_ORC),
    SecondProfession(55, "Bounty Hunter", 54, (216, 221, 225), *_WAREHOUSE),
    SecondProfession(57, "Warsmith", 56, (216, 221, 231), *_SMITH),
)}


#: second class -> the kind of weapon it fights with whatever else it carries
FAVOURITES = {3: "POLE", 9: "BOW", 24: "BOW", 37: "BOW"}


def second_choices(class_id: int) -> list[SecondProfession]:
    """The second classes a first class may take."""
    return [p for p in SECOND_PROFESSIONS.values() if p.base == class_id]


class SecondCareer(Career):
    """Takes the character through its three quests and the second class change."""

    profession: SecondProfession

    def __init__(self, session: Session, profession: SecondProfession, quests: QuestRunner, hunter: Hunter,
                 traveller: Traveller, talker, equipment, report: TrialReport, advisor: QuestAdvisor | None = None):
        super().__init__(session, profession, quests, hunter, traveller, talker)
        self.equipment = equipment
        self.report = report
        self.advisor = advisor
        self.book = RecipeBook(session.knowledge, session)
        self.workshop = Workshop(self.book, session)
        #: quest -> until when it is set aside
        self._aside: dict[int, float] = {}
        #: the quest among them that only waits for a servitor
        self._lacks_servitor = 0
        #: the quest under way: steps and deaths without progress, since when there is none, what was tried
        self._stuck, self._died, self._since, self._tried = 0, 0, 0.0, []
        self._in_vain, self._got_there = 0, True
        self._under_way = 0
        #: what the last NPC said
        self._said = ""
        equipment.gear.favourite = self.favourite()
        equipment.wanted = set().union(*(SUPPLIES.get(q, set()) for q in profession.quest_ids))

    # -- where it stands --------------------------------------------------------------------------------------------

    def _missing(self) -> list[MarkQuest]:
        return [q for q in self.profession.quests if not self.session.item_count(q.mark)]

    def has_proof(self) -> bool:
        return not self._missing()

    @property
    def quest(self) -> MarkQuest | None:
        """The quest to go on with; ``None``: all are done or set aside."""
        now = time.time()
        if self._lacks_servitor and not ServitorKeeper.of(self.session).ready_in(now):
            self._aside.pop(self._lacks_servitor, None)  # it can be called sooner than the skill's delay said
            self._lacks_servitor = 0
        open_ = [q for q in self._missing() if self._aside.get(q.quest_id, 0.0) <= now]
        return next((q for q in open_ if q.quest_id in self.session.quests), open_[0] if open_ else None)

    def due(self) -> bool:
        s = self.session
        if s.char.class_id != self.profession.base:
            return False
        if self.has_proof():
            return s.char.level >= CHANGE_LEVEL
        quest = self.quest
        return quest is not None and (s.char.level >= QUEST_LEVEL or quest.quest_id in s.quests)

    def _step_of(self, quest: MarkQuest) -> Step:
        cond = self.session.quests.get(quest.quest_id)
        return Talk(quest.start_npc) if cond is None else quest.plan(cond, self.session.item_count)

    def next_step(self) -> Step | None:
        quest = self.quest
        return None if quest is None or quest.quest_id not in self.session.quests else self._step_of(quest)

    def favourite(self) -> str:
        return FAVOURITES.get(self.profession.class_id, "")

    def weapon(self) -> int:
        return 0  # a quest's weapon is no good for the fight: it is taken in hand for the last blows only

    def fare(self) -> int | None:
        s, quest = self.session, self.quest
        step = self._step_of(quest) if quest is not None else None
        npc = step.npc_ids[0] if isinstance(step, Tour) else getattr(step, "npc_id", 0)
        spawn = s.knowledge.nearest_spawn(npc, *s.position[:2]) if npc else None
        return 0 if spawn is None else self.traveller.fare(spawn)

    # -- going on ---------------------------------------------------------------------------------------------------

    @recorded("class_quest", lambda self: {"quest": self.quest.quest_id if self.quest else 0,
                                           "step": repr(self.next_step()),
                                           "cond": self.session.quests.get(self.quest.quest_id) if self.quest else None})
    def advance(self) -> bool:
        """Do the next step of the quest under way; whether it moved on (the cond, the quest items or the mark)."""
        s, runner = self.session, self.quests
        runner.refresh()
        quest = self.quest
        if quest is None:
            return False
        quest_id = quest.quest_id
        if quest_id != self._under_way:
            self._under_way = quest_id
            self._reset()
        facts = runner.book.facts(quest_id)
        step, cond, before = self._step_of(quest), s.quests.get(quest_id), self._mark(facts)
        log.info("[%s] cond %s: %s", facts.name, cond, step)
        self.report.stage(quest_id, facts.name, cond, self._words(step))
        self._buy_scrolls()
        deaths = self.hunter.fighter.deaths
        advice = self._advice(facts, cond)
        self._got_there = True
        nav = self.traveller.nav
        geomap, nav.wary = nav.geomap, NEST_WARY
        self.hunter.must = True
        if geomap is not None:  # the quests lead deep into mines and lairs, an ordinary hunt does not
            geomap.node_bits = FAR_NODE_BITS
        try:
            self._do(advice.step if advice else step, facts, quest)
        finally:
            self.hunter.must, nav.wary = False, WARY
            if geomap is not None:
                geomap.node_bits = NODE_BITS
        runner.refresh()
        moved = self._mark(facts) != before
        if advice:
            self.report.advised(quest_id, cond, self._words(advice.step), advice.why, moved)
        died = self.hunter.fighter.deaths - deaths
        if died:
            self.report.died(quest_id, died)
        if s.item_count(quest.mark):
            log.info("[%s] done", facts.name)
            self.report.done(quest_id)
            self._reset()
        elif moved:
            self._reset()
        elif self._aside.get(quest_id, 0.0) > time.time():
            self._under_way = 0  # it waits for something: no failure, and its time does not count
        else:
            self._no_progress(facts, cond, advice.step if advice else step, died)
        return moved

    def _buy_scrolls(self) -> None:
        """Scrolls of Escape while in a town: the quests lead far from every gatekeeper."""
        s = self.session
        if s.item_count(SCROLL_OF_ESCAPE) >= SCROLLS_MIN or s.adena < SCROLLS_ADENA:
            return
        merchant = self.traveller.merchant(SCROLL_OF_ESCAPE)
        spawn = s.knowledge.nearest_spawn(merchant, *s.position[:2]) if merchant is not None else None
        if spawn is not None and s.distance(spawn.x, spawn.y) < IN_TOWN:
            self.equipment.trader.buy(merchant, {SCROLL_OF_ESCAPE: SCROLLS_BUY})

    def _reset(self) -> None:
        self._stuck, self._died, self._since, self._tried = 0, 0, time.time(), []
        #: ... and the tries among them that were made: one that never got to its place says nothing about the step
        self._in_vain, self._got_there = 0, True

    def _no_progress(self, facts, cond: int | None, step: Step, died: int) -> None:
        self._died += died
        self._in_vain += not died and self._got_there
        self._stuck += not died  # a death says that the fight was hard, not that the step is wrong
        self._tried = [*dict.fromkeys([*self._tried, self._words(step)])]
        for over, why in ((self._stuck >= GIVE_UP_AFTER, f"{self._stuck} tries without progress"),
                          (self._died >= DEATHS, f"{self._died} deaths without progress"),
                          (time.time() - self._since > PATIENCE_S, "too long without progress")):
            if over:
                reason = f"cond {cond}, {self._words(step)}: {why}"
                log.warning("[%s] set aside: %s", facts.name, reason)
                self.report.stopped(facts.id, reason)
                self._aside[facts.id] = time.time() + ASIDE_S
                self._under_way = 0
                return

    def _advice(self, facts, cond: int | None):
        """The model's word every second time the plan's own step brought nothing."""
        if self.advisor is None or cond is None or not self._got_there \
                or self._in_vain < ASK_AFTER or (self._in_vain - ASK_AFTER) % 2:
            return None
        advice = self.advisor.ask(facts, cond, self._said, self._tried)
        if advice is not None:
            log.info("[%s] advice: %s (%s)", facts.name, self._words(advice.step), advice.why)
        return advice

    def _mark(self, facts) -> tuple:
        s = self.session
        marks = tuple(s.item_count(q.mark) for q in self.profession.quests)
        return s.quests.get(facts.id), marks, tuple(s.item_count(i) for i in facts.quest_items)

    def _words(self, step: Step) -> str:
        """The step for the log, the report and the model."""
        k = self.session.knowledge
        names = lambda ids: ", ".join(dict.fromkeys(k.npc_name(i) for i in ids))  # noqa: E731
        match step:
            case Hunt():
                return f"hunt {names(step.monsters)}" + (f" for {k.item_name(step.item)}" if step.item else "")
            case Meet():
                return f"find {names([step.npc_id])}"
            case Ambush():
                return f"talk to {names([step.npc_id])} and fight {names(step.monsters)}"
            case Craft():
                return f"make {step.count} {k.item_name(step.product)}"
            case Tour():
                return f"talk to {names(step.npc_ids)}"
            case Duel():
                return f"duel of the servitor with {names([step.monster])}"
        return f"talk to {names([step.npc_id])}"

    # -- the steps --------------------------------------------------------------------------------------------------

    def _do(self, step: Step, facts, quest: MarkQuest) -> None:
        over = lambda: self._step_of(quest) != step  # noqa: E731
        match step:
            case Hunt():
                self._hunt(step, facts, over)
            case Meet():
                if self.session.find_npc(step.npc_id) is None:
                    if isinstance(step.by, Hunt):
                        self._hunt(step.by, facts, lambda: self.session.find_npc(step.npc_id) is not None)
                    else:
                        self._talk(step.by, facts)
                        self.session.wait_until(lambda: self.session.find_npc(step.npc_id) is not None, 3.0)
                if self.session.find_npc(step.npc_id) is not None:
                    self._talk(Talk(step.npc_id, step.prefer), facts)
            case Ambush():
                self._ambush(step, facts, over)
            case Craft():
                self._craft(step, quest)
            case Tour():
                for npc_id in step.npc_ids:
                    if not over():
                        self._talk(Talk(npc_id), facts)
            case Duel():
                self._duel(step, facts, over)
            case _:
                self._talk(step, facts)

    def _talk(self, step: Talk, facts) -> bool:
        # one that stands there for a few minutes has no known place: it is in sight or nowhere
        if self.session.find_npc(step.npc_id) is None and not self._go_to(step.npc_id):
            self._got_there = False
            return False
        self.quests.area = None
        dialog = self.quests.advance(step.npc_id, facts, prefer=step.prefer)
        if dialog is not None:
            self._said = html_text(dialog.html)
        self.session.idle(0.5)
        return dialog is not None

    def _hunt(self, step: Hunt, facts, over=lambda: False) -> None:
        s, hunter = self.session, self.hunter
        if not self.equipment.out_of_arrows():  # when they run out on the hunt, the shop comes first
            done = over
            over = lambda: done() or self.equipment.out_of_arrows()  # noqa: E731
        # monsters without a place of their own: one comes for a kill and stays a few minutes
        raised = {m for m in step.monsters if not s.knowledge.spawn_points(m)}
        here = lambda: next((npc for m in raised if (npc := s.find_npc(m)) is not None), None)  # noqa: E731
        if isinstance(step, LastBlow):
            hunter.fighter.each_round = self._armed(step, lambda: False)
        try:
            for left in reversed(range(RAISED_TRIES)):
                if (mob := here()) is not None:
                    hunter.fighter.engage(mob.object_id)
                    hunter.hunt(Point(*s.position), until=lambda: over() or here() is None, timeout=AMBUSH_S, monsters=raised)
                    if over() or s.world.dead:
                        return
                # whatever the character does then, it breaks off when one comes
                self._hunt_on(step, facts, (lambda: over() or here() is not None) if left else over)
                if over() or s.world.dead or here() is None:
                    return
        finally:
            if isinstance(step, LastBlow):
                hunter.fighter.each_round = None
                self.equipment.hold(0)

    def _hunt_on(self, step: Hunt, facts, until) -> None:
        """To where the monsters live, and from one of their places to the next."""
        area = self.hunter.go_to_monsters(step.monsters, until)
        if area is None:
            self._got_there = self._got_there and until()
            return
        self.traveller.scope, self.quests.area = None, area
        levels, self.quests.levels = self.quests.levels, MONSTER_LEVELS
        try:
            result = self.quests.hunt_spread(replace(facts, kill_npcs=list(step.monsters)), until=until,
                                             timeout=HUNT_S, spoil=step.spoil, max_deaths=3)
        finally:
            self.quests.levels = levels
        log.info("[%s] %s: %s", facts.name, self._words(step), result)

    def _armed(self, step: LastBlow | Ambush, over):
        """``over``, asked all through the fight, with the quest's weapon in hand for the end of the marked monster."""
        world, held, tried, over_at = self.session.world, [False], [0], [0.0]
        marked = step.marked if isinstance(step, LastBlow) else step.monsters

        def check() -> bool:
            target = world.char.radar.entries.get(world.target_id) if world.target_alive() else None
            is_it = target is not None and target.get("npc_id") in marked
            near_end = is_it and target.get("max_hp") and target.get("cur_hp", 0) <= LAST_BLOWS * target["max_hp"]
            if near_end and tried[0] != world.target_id:
                tried[0] = world.target_id
                held[0] = self.equipment.hold(step.weapon)
            elif held[0] and is_it:
                over_at[0] = 0.0
            elif held[0] and not over_at[0]:
                over_at[0] = time.time()  # the server looks at the weapon only a while after the death
            elif held[0] and time.time() - over_at[0] > KILL_SEEN_S:
                held[0], tried[0], over_at[0] = False, 0, 0.0
                self.equipment.hold(0)
            return over()

        return check

    def _ambush(self, step: Ambush, facts, over) -> None:
        s = self.session
        if not self._talk(Talk(step.npc_id, step.prefer), facts) or over():
            return
        home = Point(*(step.spot or s.position))
        if s.distance(home.x, home.y) > 600 and not self.traveller.reach(home, arrive=300, interrupt=over):
            return
        self.traveller.scope = None
        seen = lambda: next((npc for m in step.monsters if (npc := s.find_npc(m)) is not None), None)  # noqa: E731
        s.wait_until(lambda: seen() is not None, 2.0)
        if (mob := seen()) is not None:  # at once: some run away from the first moment
            if step.flees:
                self._root(mob.object_id)
            self.hunter.fighter.engage(mob.object_id)
        try:
            result = self.hunter.hunt(home, until=self._armed(step, over) if step.weapon else over, timeout=AMBUSH_S,
                                      monsters=set(step.monsters))
        finally:
            if step.weapon:
                self.equipment.hold(0)
        log.info("[%s] %s: %s", facts.name, self._words(step), result)

    def _root(self, mob: int) -> None:
        """Hold a monster that runs as fast as the character, with a root when it has one."""
        s, now = self.session, time.time()
        skill = next((k for sk in s.char.skills if (k := int(sk.get("id", sk.get("skill_id")))) and roots(k)
                      and s.encoder._cooldown_until.get(k, 0.0) <= now), 0)
        if not skill:
            return
        s.send(packets.build_action(mob, *map(int, s.position)))
        s.world.target_id = mob
        s.send(packets.build_use_skill(skill))
        s.encoder.note_skill_used(skill, now)
        log.info("Roots %s", mob)
        s.wait_until(lambda: s.world.cast_until > now, 1.0)
        s.wait_until(lambda: s.world.cast_until <= time.time(), ROOT_CAST_S)

    def _craft(self, step: Craft, quest: MarkQuest) -> None:
        """In town, beside who gave the quest: nobody disturbs the work there."""
        s = self.session
        recipe = self.book.by_item(step.scroll)
        if recipe is None or not self._go_to(quest.start_npc) or not self.book.learn(recipe):
            self._got_there = False
            log.warning("Cannot make %s", s.knowledge.item_name(step.product))
            return
        runs = step.count - s.item_count(step.product)
        for item_id, count in recipe.ingredients:
            if item_id in GRADES and s.item_count(item_id) < count * runs:
                self._crystals(item_id, count * runs)
        self.workshop.craft(recipe, runs)
        self._got_there = s.item_count(step.product) >= step.count  # materials are nothing to ask the model about

    def _crystals(self, crystal: int, count: int) -> None:
        """At least ``count`` crystals in the bag: out of spare gear of the grade, else of the cheapest a merchant has."""
        s, k = self.session, self.session.knowledge

        def inside(item_id: int) -> int:
            row = k.item(item_id)
            return int(row.get("crystal_count") or 0) if row is not None and row["type"] in ("Weapon", "Armor") \
                and row["crystal_type"] == GRADES[crystal] else 0

        def break_up() -> None:
            keep = self.equipment.wanted | self.equipment.not_for_sale()
            for item in sorted(s.char.items, key=lambda i: inside(i["item_id"])):
                if s.item_count(crystal) >= count:
                    return
                if inside(item["item_id"]) and item["item_id"] not in keep and not item.get("equipped") \
                        and not item.get("enchant"):
                    self.workshop.crystallize(item)

        break_up()
        lacks = count - s.item_count(crystal)
        if lacks <= 0:
            return
        merchants = [int(n["npc_id"]) for n in k.npcs_in(self.traveller.town, ("Merchant",))]
        offers = {int(r["item_id"]): int(r["price"] if r["price"] == r["price"] and r["price"] else k.item_price(r["item_id"]))
                  for r in k.buylist_rows(npc_ids=merchants)}
        costs = {i: math.ceil(lacks / n) * price for i, price in offers.items() if (n := inside(i))}
        if not costs or min(costs.values()) > s.adena // 2:
            log.warning("No %s to be had here", k.item_name(crystal))
            return
        piece = min(costs, key=costs.get)
        self.equipment.stock({piece: math.ceil(lacks / inside(piece))})
        break_up()

    def _duel(self, step: Duel, facts, over) -> None:
        keeper = ServitorKeeper.of(self.session)
        keeper.duty = True  # a wizard hunts without: his servitor stays 20 minutes and comes once in six hours
        try:
            self._fight_duel(step, facts, over, keeper)
        finally:
            keeper.duty = False

    def _heal_servitor(self) -> None:
        """Mend the servitor with the skill for it, when the character has it and the MP."""
        s, now = self.session, time.time()
        level = next((int(sk.get("level", 1)) for sk in s.char.skills if sk.get("id", sk.get("skill_id")) == SERVITOR_HEAL), 0)
        if level and now >= s.world.cast_until and s.encoder._cooldown_until.get(SERVITOR_HEAL, 0.0) <= now \
                and s.char.cur_mp >= mp_cost(SERVITOR_HEAL, level):
            s.send(packets.build_use_skill(SERVITOR_HEAL))
            s.encoder.note_skill_used(SERVITOR_HEAL, now)

    def _without_servitor(self, facts, keeper: ServitorKeeper) -> bool:
        """The servitor fell and cannot be called for long: the quest is set aside until it can."""
        now = time.time()
        wait = keeper.ready_in(now)
        if wait <= REST_S:
            return False
        log.info("[%s] set aside: no servitor for %.0f min", facts.name, wait / 60.0)
        self._aside[facts.id], self._lacks_servitor = now + wait, facts.id
        self._got_there = False
        return True

    def _fight_duel(self, step: Duel, facts, over, keeper: ServitorKeeper) -> None:
        s = self.session
        if self._without_servitor(facts, keeper):
            return
        if step.under_way:  # lost, or broken off: the summoner allows another one when it was lost
            self._talk(Talk(step.npc_id, step.prefer), facts)
            if over():
                return
        if self.hunter.go_to_monsters((step.monster,)) is None or self._without_servitor(facts, keeper):
            return

        def ready(share: float = FIT) -> bool:
            pet = keeper.pet()
            return pet is not None and (not pet.get("max_hp") or pet.get("cur_hp", 0) >= share * pet["max_hp"])

        # 2026-12-27: begun with 80 % the duel with Silhouette Tilfo was lost, and with it a card
        until = time.time() + MEND_S
        while not ready(FRESH) and time.time() < until and not s.world.dead:
            if self.hunter.fighter.attackers():
                self.hunter.fighter.defend(LONG_FIGHT_S)
            if not keeper.tick(time.time(), calm=True) and keeper.pet() is not None:
                self._heal_servitor()
            s.pump(0.05)
        if s.find_npc(step.monster) is None and ready():  # another summoner has just won here
            log.info("[%s] waits for %s", facts.name, s.knowledge.npc_name(step.monster))
            s.wait_until(lambda: s.find_npc(step.monster) is not None or s.world.dead or keeper.pet() is None,
                         RIVAL_BACK_S)
        monster = s.find_npc(step.monster)
        if monster is None or not ready():
            log.info("[%s] no duel: %s", facts.name, "no servitor" if monster else "the other one is not here")
            return
        self.traveller.walk(Point(monster.x, monster.y, monster.z), arrive=300, timeout=60)
        if s.world.target_id != monster.object_id:  # a second click would be the character's own blow: a foul
            s.send(packets.build_action(monster.object_id, *map(int, s.position)))
            s.world.target_id = monster.object_id
            s.idle(0.5)
        until, ordered = time.time() + DUEL_S, 0.0
        while time.time() < until and not s.item_count(step.won) and keeper.pet() is not None and not s.world.dead:
            if time.time() - ordered > ORDER_S:
                s.send(packets.build_request_action_use(SERVITOR_ATTACK))
                ordered = time.time()
            keeper.tick(time.time(), calm=False)  # its shots
            s.pump(0.05)
        s.wait_until(lambda: s.item_count(step.won) > 0, 2.0)
        log.info("[%s] duel with %s: %s", facts.name, s.knowledge.npc_name(step.monster),
                 "won" if s.item_count(step.won) else "not won")

    # -- the change -------------------------------------------------------------------------------------------------

    @recorded("class_change", lambda self: {"to": self.profession.name, "level": self.session.char.level})
    def change(self) -> bool:
        """Take the three marks to the nearest master and change the class."""
        s, p = self.session, self.profession
        master = self.traveller.nearest_anywhere(p.masters)
        if master is None or not self._go_to(master):
            return False
        dialog = self.traveller.visit(master)
        for pattern in (rf"Script {p.script}$", rf"^{p.name}\.?$", r"^Change occupations? to"):
            link = self.talker.choose(dialog, pattern)
            if link is None:
                log.warning("%s has no link %s: %s", s.knowledge.npc_name(master), pattern,
                            [(lk.text, lk.command) for lk in (dialog.links if dialog else [])])
                return False
            dialog = self.talker.follow(link)
        changed = s.wait_until(lambda: s.char.class_id == p.class_id, 5.0)
        if changed:
            log.info("Class changed to %s at level %d", p.name, s.char.level)
            s.encoder.bind_character(s.char)
            self.report.changed()
        return changed
