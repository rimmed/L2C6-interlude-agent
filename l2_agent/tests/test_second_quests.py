"""
The plans of the second class change played through the server's own scripts (:mod:`tests.java_quest`): every second
class does its three quests and changes the class. What a fight or a walk is worth is not tested here: a hunted monster
falls, an NPC is reached.

Run from ``l2_agent/``: ``python -m unittest tests.test_second_quests``.
"""

import math
import random
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from l2_agent import second_career
from l2_agent.hunting import HuntResult
from l2_agent.knowledge import Point
from l2_agent.profession import Talk
from l2_agent.quest_advisor import Advice, QuestAdvisor
from l2_agent.quests import QuestRunner
from l2_agent.second_career import SECOND_PROFESSIONS, SecondCareer
from l2_agent.session import Dialog, parse_links
from l2_agent.trial_report import TrialReport
from tests.java_quest import GAME, SCRIPTS, Body, Player, QuestWorld, World, npc_places

ADENA, D_CRYSTAL, ANIMAL_SKIN, BONE_ARROW, WOODEN_ARROW = 57, 1458, 1867, 1341, 17
#: what the characters get for the test beside their gear
STOCK = {ADENA: 2_000_000, D_CRYSTAL: 100, ANIMAL_SKIN: 100, BONE_ARROW: 1200, WOODEN_ARROW: 200}
#: how long a talk with its way and a kill take
TALK_S, KILL_S = 30.0, 12.0
PLACES = npc_places()
PLACES[30556] = (0, 0, 0)  # Toma walks from town to town, put there by a script of his own


class Game:
    """The fake session, with the scripts of the quests behind it."""

    adena = 0

    def __init__(self, profession, seed: int, level: int = 40, bag: dict | None = None):
        self.player = Player(profession.base, level, STOCK if bag is None else bag)
        self.world_ = World(self.player, random.Random(seed))
        self.scripts = {q: QuestWorld(next(SCRIPTS.glob(f"quests/Q00{q}_*/*.java")), self.world_)
                        for q in getattr(profession, "quest_ids", None) or (profession.quest_id,)}
        self.masters = QuestWorld(SCRIPTS / f"village_master/{profession.script}/{profession.script}.java", self.world_)
        self.npc: Body | None = None
        self.dialog = None
        #: quests that stand still whatever is done, for the tests of the patience
        self.frozen: set[int] = set()
        self.target = {"npc_id": 0, "cur_hp": 1000, "max_hp": 1000}
        self.world = SimpleNamespace(dead=False, target_id=1, target_alive=lambda: True, char=SimpleNamespace(
            radar=SimpleNamespace(entries={1: self.target})))
        # an action under way already: nothing to record
        self.journal = SimpleNamespace(_stack=[SimpleNamespace(kind=k) for k in ("class_quest", "class_change")])
        self.encoder = SimpleNamespace(bind_character=lambda char: None)
        self.players_near = lambda *a: 0
        self.knowledge = SimpleNamespace(
            npc_name=str, item_name=str, quest=lambda q: self.scripts[q].row(), nearest_spawn=lambda *a: None,
            spawn_points=lambda m, area=None: [] if m in self.brought else [Point(0, 0, 0)])

    @property
    def brought(self) -> set[int]:
        return set().union(*(s.brought for s in self.scripts.values()))

    @property
    def char(self):
        return SimpleNamespace(class_id=self.player.player_class.class_id, level=self.player.level, skills=[])

    @property
    def position(self):
        return self.player.place

    @property
    def quests(self) -> dict[int, int]:
        return {q: s.state.getCond() for q, s in self.scripts.items() if s.state is not None and s.state.isStarted()}

    def item_count(self, item: int) -> int:
        return self.player.bag.get(item, 0)

    def find_npc(self, npc_id: int):
        return self.world_.find(npc_id)

    def distance(self, x, y) -> float:
        return math.hypot(x - self.position[0], y - self.position[1])

    def wait_until(self, predicate, timeout, step=0.1) -> bool:
        return predicate()

    def idle(self, seconds) -> None:
        pass

    # -- talking ----------------------------------------------------------------------------------------------------

    def visit(self, npc_id: int):
        """Walk to the NPC and open its first window."""
        self.world_.pass_time(TALK_S)
        self.npc = self.world_.find(npc_id)
        if self.npc is None:
            if npc_id in self.brought:
                return None
            self.npc = Body(npc_id, PLACES[npc_id])
            self.player.place = self.npc.place
        master = f'<a action="bypass -h Script {self.masters.name_}">Class</a>' if npc_id in self.masters.talk_npcs else ""
        return self._window(f'<html>Hello.<a action="bypass -h npc_1_Quest">Quest</a>{master}</html>')

    def follow(self, link):
        npc = self.npc
        if link.command == "npc_1_Quest":
            return self._window("".join(f'<a action="bypass -h npc_1_Quest {s.name_}">{s.title}</a>'
                                        for s in self.scripts.values() if npc.npc_id in s.talk_npcs + s.start_npcs))
        name, _, event = re.sub(r"^(Script|npc_1_Quest) ", "", link.command).partition(" ")
        script = next(s for s in (*self.scripts.values(), self.masters) if s.name_ == name)
        if script.id in self.frozen:
            return self._window("<html>Not now.</html>")
        return self._window(script.event(event, npc) if event else script.talk(npc))

    def _window(self, html):
        self.dialog = Dialog(1, html, 0.0, parse_links(html)) if html else None
        return self.dialog

    @staticmethod
    def choose(dialog, *patterns):
        links = dialog.links if dialog else []
        return next((lk for p in patterns for lk in links if re.search(p, lk.text) or re.search(p, lk.command)), None)

    # -- fighting ---------------------------------------------------------------------------------------------------

    def fight(self, monster: Body, until) -> None:
        """The monster falls; ``until`` is asked at its full HP and near its end, as a fight does all the time."""
        asked = until

        def until() -> bool:
            if self.fighter.each_round is not None:
                self.fighter.each_round()
            return asked()

        self.world_.pass_time(KILL_S)
        self.target.update(npc_id=monster.npc_id, cur_hp=1000)
        until()
        for script in self.scripts.values():
            script.attacked(monster)
        self.target["cur_hp"] = 200
        until()
        for script in self.scripts.values():
            if monster.alive:
                script.attacked(monster)
        if monster.alive:
            for script in self.scripts.values():
                if script.id not in self.frozen:
                    script.killed(monster)
        self.target["npc_id"] = 0
        until()

    def hunt(self, home, until, timeout, monsters, max_deaths=3, spoil=()) -> HuntResult:
        """What stands within sight only."""
        x, y, _ = self.position
        assert abs(home.x - x) + abs(home.y - y) < 1500, "hunts where it is not"
        while not until() and (near := next((b for m in monsters if (b := self.world_.find(m))), None)):
            self.fight(near, until)
        return HuntResult(reason="done" if until() else "timeout")

    def hunt_spread(self, facts, until, timeout, max_deaths=5, spot_s=0.0, spoil=()) -> HuntResult:
        end = self.world_.now + timeout
        kinds = [m for m in facts.kill_npcs if m not in self.brought]
        while not until() and self.world_.now < end:
            came = next((b for m in facts.kill_npcs if (b := self.world_.find(m))), None)
            self.fight(came or Body(self.world_.rng.choice(kinds), self.position), until)
        return HuntResult(reason="done" if until() else "timeout")


class Hands:
    """The weapon in hand."""

    def __init__(self, game: Game):
        self.game, self.gear = game, SimpleNamespace(favourite="")

    def hold(self, item_id: int) -> bool:
        self.game.player.weapon = item_id
        return True

    @staticmethod
    def out_of_arrows() -> bool:
        """Never: the simulation counts no arrows."""
        return False


class Bench:
    """Recipes learned and used, with the ingredients the server's table asks for."""

    TABLE = (GAME / "data/Recipes.xml").read_text(encoding="utf-8")

    def __init__(self, game: Game):
        self.game, self.known = game, set()

    def by_item(self, scroll: int):
        body = re.search(rf'recipeId="{scroll}".*?</item>', self.TABLE, re.S).group()
        needs = re.findall(r'<ingredient id="(\d+)" count="(\d+)"', body)
        return SimpleNamespace(scroll=scroll, body=body, ingredients=tuple((int(i), int(n)) for i, n in needs))

    def learn(self, recipe) -> bool:
        scroll = recipe.scroll
        if scroll not in self.known and self.game.player.bag.pop(scroll, 0):
            self.known.add(scroll)
        return scroll in self.known

    def craft(self, recipe, runs: int) -> None:
        body, needs = recipe.body, recipe.ingredients
        product, count = re.search(r'<production id="(\d+)" count="(\d+)"', body).groups()
        bag = self.game.player.bag
        for _ in range(runs):
            if any(bag.get(i, 0) < n for i, n in needs):
                return
            for i, n in needs:
                bag[i] -= n
            bag[int(product)] = bag.get(int(product), 0) + int(count)


class Player_(SecondCareer):
    """The career with the duel of the servitors decided by a coin: only its orders depend on the live game."""

    def _duel(self, step, facts, over) -> None:
        if step.under_way:
            self._talk(Talk(step.npc_id, step.prefer), facts)
            if over():
                return
        game = self.session
        script = game.scripts[facts.id]
        monster, game.player.summon = Body(step.monster, game.position), Body(1, game.position)
        script.attacked(monster, by_servitor=True)
        if game.world_.rng.random() < 0.6:
            script.killed(monster, by_servitor=True)
        else:
            script.script.call("onDeath", monster, game.player.summon, script.state)


def career(game: Game, profession, folder: str, advisor=None) -> SecondCareer:
    traveller = SimpleNamespace(nav=SimpleNamespace(geomap=None), visit=game.visit, scope=None, interrupted=False, fare=lambda spawn: 0,
                                nearest_anywhere=lambda npcs: npcs[0], merchant=lambda item: None)

    def reach(point, arrive=0, interrupt=None) -> bool:
        game.player.place = (point.x, point.y, point.z)
        return True

    traveller.reach = reach
    fighter = game.fighter = SimpleNamespace(deaths=0, engage=lambda mob: None, each_round=None)
    hunter = SimpleNamespace(fighter=fighter, hunt=game.hunt, go_to_monsters=lambda monsters, interrupt=None: object())
    talker = SimpleNamespace(follow=game.follow, choose=game.choose)
    quests = QuestRunner(game, traveller, talker, hunter)
    quests.refresh = lambda timeout=0.0: game.quests
    quests.hunt_spread = game.hunt_spread
    it = Player_(game, profession, quests, hunter, traveller, talker, Hands(game),
                 TrialReport(Path(folder) / "report.json"), advisor)
    it._go_to = lambda npc_id: npc_id not in game.brought and npc_id in PLACES
    it.book = it.workshop = Bench(game)
    return it


class PlansThroughTheScripts(unittest.TestCase):
    """From the first quest to the new class, for every second class."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def play(self, class_id: int, seed: int) -> tuple[Game, SecondCareer]:
        profession = SECOND_PROFESSIONS[class_id]
        game = Game(profession, seed)
        it = career(game, profession, f"{self.folder}/{class_id}-{seed}")
        for _ in range(600):
            if it.has_proof() or not it.due():
                break
            it.advance()
        return game, it

    def test_every_class_gets_its_marks_and_changes(self):
        for class_id, profession in SECOND_PROFESSIONS.items():
            for seed in range(3):
                with self.subTest(profession.name, seed=seed):
                    game, it = self.play(class_id, seed)
                    self.assertTrue(it.has_proof(), {q: (d["stopped"], d["stages"][-1]) for q, d in
                                                     it.report.data["quests"].items() if not d["done"]})
                    self.assertTrue(it.change())
                    self.assertEqual(game.char.class_id, class_id)


class Patience(unittest.TestCase):
    """What the career does when a quest does not get on."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def start(self, advisor=None) -> tuple[Game, SecondCareer]:
        profession = SECOND_PROFESSIONS[2]
        game = Game(profession, 1)
        return game, career(game, profession, self.folder, advisor)

    def test_a_quest_that_stands_still_is_set_aside_for_the_next(self):
        game, it = self.start()
        game.frozen.add(211)
        for _ in range(second_career.GIVE_UP_AFTER):
            self.assertEqual(it.quest.quest_id, 211)
            it.advance()
        self.assertEqual(it.quest.quest_id, 217)
        self.assertIn("tries without progress", it.report.data["quests"]["211"]["stopped"])
        it.advance()
        self.assertIn(217, game.quests)

    def test_all_set_aside_is_not_due(self):
        game, it = self.start()
        game.frozen |= {211, 217, 222}
        for _ in range(3 * second_career.GIVE_UP_AFTER):
            it.advance()
        self.assertIsNone(it.quest)
        self.assertFalse(it.due())
        self.assertFalse(it.advance())

    def test_deaths_end_the_patience_later_than_fruitless_tries(self):
        _, it = self.start()

        def fall(step, facts, quest):
            it.hunter.fighter.deaths += 1

        it._do = fall
        for _ in range(second_career.DEATHS):
            self.assertEqual(it.quest.quest_id, 211)
            it.advance()
        self.assertEqual(it.quest.quest_id, 217)
        quest = it.report.data["quests"]["211"]
        self.assertEqual(quest["deaths"], second_career.DEATHS)
        self.assertIn("deaths without progress", quest["stopped"])

    def test_the_model_is_asked_only_when_stuck_and_its_word_is_tried(self):
        asked = []

        def ask(facts, cond, said, tried):
            asked.append((facts.id, cond, tried))
            return Advice(Talk(30644), "ask Kash again")

        game, it = self.start(SimpleNamespace(ask=ask))
        it.advance()
        self.assertEqual(game.quests, {211: 1})
        game.frozen.add(211)
        for _ in range(second_career.ASK_AFTER):
            it._no_progress(it.quests.book.facts(211), 1, it.next_step(), 0)
        self.assertFalse(asked)
        it.advance()
        self.assertEqual([(q, c) for q, c, _ in asked], [(211, 1)])
        self.assertEqual(it.report.data["quests"]["211"]["advice"][0]["advice"], "talk to 30644")

    def test_the_model_is_not_asked_about_a_place_the_character_never_got_to(self):
        asked = []
        game, it = self.start(SimpleNamespace(ask=lambda *a: asked.append(a)))
        it.advance()
        game.frozen.add(211)
        it._talk = lambda *a: setattr(it, "_got_there", False)
        it._hunt = lambda *a: setattr(it, "_got_there", False)
        for _ in range(second_career.ASK_AFTER + 2):
            it.advance()
        self.assertFalse(asked)

    def test_crystals_out_of_spare_gear_then_out_of_the_cheapest_of_the_shop(self):
        _, it = self.start()
        bag = [{"item_id": 1, "object_id": 1}, {"item_id": 1, "object_id": 2, "equipped": True}, {"item_id": 9, "object_id": 3}]
        have = {1458: 7}
        gear = {1: 20, 2: 30, 3: 40}  # crystals inside
        k = SimpleNamespace(
            item=lambda i: {"type": "Armor", "crystal_type": "D", "crystal_count": gear[i]} if i in gear else None,
            npcs_in=lambda *a: [{"npc_id": 5}], buylist_rows=lambda npc_ids: [{"item_id": 2, "price": 100},
                                                                             {"item_id": 3, "price": 150}])
        it.session = SimpleNamespace(knowledge=k, adena=10000, char=SimpleNamespace(items=bag),
                                     item_count=lambda i: have.get(i, 0))
        it.traveller = SimpleNamespace(town=None)

        def crystallize(item) -> None:
            bag.remove(item)
            have[1458] += gear[item["item_id"]]

        def stock(order) -> None:
            bought.append(order)
            bag.extend({"item_id": i, "object_id": 100 + n} for i, count in order.items() for n in range(count))

        bought = []
        it.workshop = SimpleNamespace(crystallize=crystallize)
        it.equipment = SimpleNamespace(wanted={9}, stock=stock, not_for_sale=set)
        it._crystals(1458, 70)
        self.assertEqual(bought, [{2: 2}])  # 43 are missing
        self.assertGreaterEqual(have[1458], 70)

    def test_the_weapon_stays_in_hand_until_the_server_has_told_the_quest_of_the_death(self):
        _, it = self.start()
        monster = {"npc_id": 5, "hp": 1, "max_hp": 100, "cur_hp": 10}
        world = SimpleNamespace(target_id=1, target_alive=lambda: alive[0],
                                char=SimpleNamespace(radar=SimpleNamespace(entries={1: monster})))
        alive, held = [True], []
        it.session = SimpleNamespace(world=world)
        it.equipment = SimpleNamespace(hold=lambda item: held.append(item) or True)
        check = it._armed(second_career.LastBlow((5,), 0, 0, weapon=77, marked=(5,)), lambda: False)
        with patch.object(second_career.time, "time", side_effect=lambda: now[0]):
            now = [100.0]
            check()
            alive[0] = False
            for now[0] in (101.0, 104.0):
                check()
            self.assertEqual(held, [77])
            now[0] = 107.0
            check()
        self.assertEqual(held, [77, 0])

    def test_a_raised_monster_breaks_off_the_way(self):
        """2026-12-27: Kadesh came during a fight on the way, fell to the wrong bow, and the next one was left behind."""
        _, it = self.start()
        there, did, done, held = [], [], [], []
        it.session = SimpleNamespace(
            position=(0, 0, 0), world=SimpleNamespace(dead=False), knowledge=SimpleNamespace(
                spawn_points=lambda m: [] if m == 9 else [1], npc_name=str, item_name=str),
            find_npc=lambda m: SimpleNamespace(object_id=m) if m in there else None)

        def way(monsters, interrupt):
            self.assertIsNotNone(it.hunter.fighter.each_round)  # the fights on the way know of the weapon
            self.assertFalse(interrupt())
            there.append(9)
            self.assertTrue(interrupt())

        def fight(home, until, timeout, monsters):
            did.append(monsters)
            self.assertFalse(until())
            there.clear()
            done.append(1)

        fighter = SimpleNamespace(each_round=None, engage=did.append)
        it.hunter = SimpleNamespace(fighter=fighter, go_to_monsters=way, hunt=fight)
        it.equipment = SimpleNamespace(hold=held.append, out_of_arrows=lambda: False)
        it._hunt(second_career.LastBlow((5, 9), 0, 0, weapon=77, marked=(9,)), SimpleNamespace(name="Q"), lambda: bool(done))
        self.assertEqual(did, [9, {9}])
        self.assertTrue(it._got_there)
        self.assertIsNone(fighter.each_round)
        self.assertEqual(held, [0])

    def test_no_change_below_level_40(self):
        profession = SECOND_PROFESSIONS[2]
        marks = {2627: 1, 2734: 1, 2762: 1}
        self.assertFalse(career(Game(profession, 1, 39, marks), profession, self.folder).due())
        self.assertTrue(career(Game(profession, 1, 40, marks), profession, self.folder).due())
        self.assertFalse(career(Game(profession, 1, 38, {}), profession, self.folder).due())

    def test_the_report_goes_on_after_a_restart(self):
        _, it = self.start()
        it.advance()
        again = TrialReport(it.report.path)
        self.assertEqual(again.data, it.report.data)


class Advisor(unittest.TestCase):
    """The model's answer."""

    FACTS = SimpleNamespace(name="Trial", start_npcs=[1], talk_npcs=[1, 2], kill_npcs=[9], quest_items=[5])

    def ask(self, text: str, ok: bool = True):
        self.requests = []

        def chat(model, messages, **options):
            self.requests.append((messages, options))
            return SimpleNamespace(ok=ok, text=text, error="" if ok else "down")

        def wait_until(predicate, timeout):
            end = time.time() + 2.0
            while not predicate() and time.time() < end:
                time.sleep(0.001)
            return predicate()

        session = SimpleNamespace(knowledge=SimpleNamespace(npc_name=lambda i: f"npc {i}", item_name=str),
                                  item_count=lambda i: 3, char=SimpleNamespace(level=40), wait_until=wait_until)
        config = SimpleNamespace(model="m", think=False, keep_alive=-1, num_ctx=8192)
        return QuestAdvisor(session, config, SimpleNamespace(chat=chat)).ask(self.FACTS, 4, "Go to npc 2", ["talk to npc 1"])

    def test_picks_an_option_of_the_quest(self):
        self.assertEqual(self.ask('{"option": 2, "why": "named"}'), Advice(Talk(2), "named"))
        self.assertEqual(self.ask('{"option": 3, "why": "x"}').step.monsters, (9,))
        prompt = self.requests[0][0][1]["content"]
        for part in ("stage 4", "5 x3", "Go to npc 2", "talk to npc 1", "3. hunt npc 9"):
            self.assertIn(part, prompt)

    def test_nothing_usable_is_no_advice(self):
        with self.assertLogs("l2_agent.quest_advisor", "WARNING"):
            for text, ok in (("", False), ("no json", True), ('{"option": 0, "why": ""}', True), ('{"option": 9}', True)):
                self.assertIsNone(self.ask(text, ok))


if __name__ == "__main__":
    unittest.main()
