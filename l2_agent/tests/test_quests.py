"""
A quest from the quest table alone (:func:`l2_agent.quests.run_generic`) and what breaks it off.

Run from ``l2_agent/``: ``python -m unittest tests.test_quests``.
"""

import time
import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.hunting import HuntResult
from l2_agent.knowledge import Point
from l2_agent.questneeds import FRUITLESS, Harvest, LoneDeaths, asked_for, outside_items
from l2_agent.quests import QuestFacts, QuestRunner, run_generic

QUEST, MARIA, ALEX = 660, 30608, 30291


class Runner:
    """A quest taken, two NPCs to talk to and monsters to hunt; ``left`` calls of :meth:`stop` say no."""

    def __init__(self, left):
        self.left, self.visited, self.hunts, self.area = left, [], 0, None
        self.session = SimpleNamespace(quests={QUEST: 1}, position=(0, 0, 0), item_count=lambda i: 0, knowledge=SimpleNamespace(
            quest=lambda q: {"constants": [], "source": ""}, npc_name=str, item_name=str),
            journal=SimpleNamespace(write=lambda line: None))
        facts = QuestFacts(QUEST, "Aiding the Floran Village", "", [MARIA], [MARIA, ALEX], [1], [], 1, False, [])
        self.book = SimpleNamespace(facts=lambda q: facts)
        self.lacks = {}

    def harvest(self, facts):
        return SimpleNamespace(bag=dict, barren=0, look=lambda: None, reset=lambda: None, wanted=lambda targets: {1},
                               slow=lambda targets: False)

    def stop(self):
        self.left -= 1
        return self.left < 0

    def refresh(self):
        return self.session.quests

    def advance(self, npc_id, facts):
        self.visited.append(npc_id)

    def _spawns(self, facts):
        return [1]

    def hunt_spread(self, facts, until, timeout, max_deaths, wanted=None):
        self.hunts += 1
        return HuntResult(reason="done" if until() else "timeout")


class StopTest(unittest.TestCase):
    def test_a_party_waits(self):
        """2026-12-25: agents taken into a party went on with their quest for 10 minutes and more."""
        r = Runner(1)
        self.assertEqual(run_generic(r, QUEST, stop=r.stop), "paused")
        self.assertEqual((r.visited, r.hunts), ([ALEX], 0))

    def test_in_the_hunt(self):
        r = Runner(2)
        self.assertEqual(run_generic(r, QUEST, stop=r.stop), "paused")
        self.assertEqual((r.visited, r.hunts), ([ALEX, MARIA], 1))

    def test_nobody_calls(self):
        r = Runner(0)
        self.assertEqual(run_generic(r, QUEST, max_rounds=2), "stuck")
        self.assertEqual(r.hunts, 2)


HAMMER, FRAGMENT, GEMSTONE, TICKET, LUNDY, MAILLE, SCOUT = 168, 7552, 7553, 7585, 30827, 20919, 20920
CONSTANTS = {"HAMMER": HAMMER, "FRAGMENT": FRAGMENT, "GEMSTONE": GEMSTONE, "TICKET": TICKET}
SON = """if (hasQuestItems(player, HAMMER)) { st.setCond(2, true); takeItems(player, HAMMER, 1); }
takeItems(player, FRAGMENT, 30); giveItems(player, GEMSTONE, 1); takeItems(player, GEMSTONE, 1);
giveItems(player, TICKET, 1); if (getQuestItemsCount(player, FRAGMENT) == 30) {}"""


class World:
    """A session with a bag, a target and a count of kills."""

    def __init__(self, **bag):
        self.bag, self.events = {}, SimpleNamespace(kills=0)
        self.lines = []
        self.world = SimpleNamespace(events=self.events, target_id=0, dead=False,
                                     char=SimpleNamespace(radar=SimpleNamespace(entries={})))
        self.quests, self.position, self.adena = {44: 1}, (0, 0, 0), 0
        self.journal = SimpleNamespace(write=self.lines.append)
        self.knowledge = SimpleNamespace(
            quest=lambda q: {"constants": [{"name": n, "value": v} for n, v in CONSTANTS.items()], "source": SON},
            npc_name=str, item_name=lambda i: {HAMMER: "Work Hammer"}.get(i, str(i)))

    def item_count(self, item_id):
        return self.bag.get(item_id, 0)

    def players_near(self, *a):
        return 0

    def distance(self, x, y):
        return 0.0

    def fight(self, harvest, npc_id, item=0, now=0.0):
        self.world.target_id, self.world.char.radar.entries = 1, {1: {"npc_id": npc_id}}
        harvest.look(now)
        self.events.kills, self.world.target_id = self.events.kills + 1, 0
        harvest.look(now)
        if item:
            self.bag[item] = self.bag.get(item, 0) + 1
            harvest.look(now + 1.0)


class Son(QuestRunner):
    """"Help the Son!" with an NPC that wants a hammer and monsters that drop only after it."""

    def __init__(self, session, words="Please bring me a work hammer. I really need one."):
        super().__init__(session, None, None, None)
        facts = QuestFacts(44, "Help the Son!", "", [LUNDY], [LUNDY], [MAILLE], [FRAGMENT, GEMSTONE], 24, False, [])
        self.book, self.words, self.hunts, self.talks = SimpleNamespace(facts=lambda q: facts), words, 0, 0

    def refresh(self, timeout=3.0):
        return self.session.quests

    def advance(self, npc_id, facts, max_links=6, prefer=()):
        self.talks += 1
        if self.session.bag.pop(HAMMER, 0):
            self.session.quests[44] = 2
        if self.session.item_count(FRAGMENT) >= 30:
            self.session.bag.clear()
            self.session.quests.clear()
        return SimpleNamespace(html=self.words if self.session.quests.get(44) == 1 else "Kill them.", links=[])

    def _spawns(self, facts, camps=False):
        return [(Point(0, 0, 0), 1)] if facts.kill_npcs else []

    def hunt_spread(self, facts, until, timeout, max_deaths=5, spot_s=0.0, spoil=(), wanted=None):
        self.hunts += 1
        for n in range(40):
            if until():
                return HuntResult(reason="done")
            self.session.fight(self.harvest(facts), MAILLE, FRAGMENT if self.session.quests[44] == 2 else 0)
        return HuntResult(kills=40, reason="timeout")


class NeedsTest(unittest.TestCase):
    def test_what_the_script_wants_from_outside(self):
        self.assertEqual(outside_items([FRAGMENT, GEMSTONE], SON, CONSTANTS), {HAMMER: 1})
        self.assertEqual(outside_items([], "getQuestItemsCount(player, HAMMER) >= 2; takeItems(player, HAMMER, 2);",
                                       CONSTANTS), {HAMMER: 2})
        self.assertEqual(outside_items([], "takeItems(player, HAMMER, 1); giveItemRandomly(player, npc, HAMMER, 1);",
                                       {"HAMMER": HAMMER}), {})

    def test_named_by_the_npc(self):
        name = {HAMMER: "Work Hammer", 291: "Trident"}.get
        self.assertEqual(asked_for("Please bring me a work hammer.", {HAMMER: 1, 291: 1}, name), {HAMMER: 1})

    def test_no_hunt_before_the_npc_has_its_hammer(self):
        """2026-12-26: 153 agents hunted 55 hours for a quest whose monsters drop nothing without the hammer."""
        s = World()
        r = Son(s)
        self.assertEqual(run_generic(r, 44), "lacks")
        self.assertEqual((r.lacks, r.hunts), ({44: {HAMMER: 1}}, 0))
        s.bag[HAMMER] = 1
        self.assertEqual(run_generic(r, 44), "done")
        self.assertEqual((r.lacks, r.hunts), ({}, 1))
        self.assertEqual([(line["by"], line["got"], line["handed"]) for line in s.lines],
                         [("hunt", {FRAGMENT: 30}, {}), ("talk", {}, {FRAGMENT: 30})])

    def test_monsters_that_give_nothing(self):
        r = Son(World(), words="Hm?")
        self.assertEqual(run_generic(r, 44), "fruitless")
        self.assertEqual(r.fruitless, {"44": FRUITLESS})


class HarvestTest(unittest.TestCase):
    def setUp(self):
        self.s = World()
        self.h = Harvest(self.s, 379, [1, 2], [MAILLE, SCOUT], {})

    def test_the_monster_whose_item_is_complete_is_left(self):
        """"Fantasy Wine" wants exactly 80 leaves; the agents went on killing for both."""
        self.assertEqual(self.h.wanted({1: 2, 2: 2}), {MAILLE, SCOUT})
        self.s.fight(self.h, MAILLE, 1)
        self.s.fight(self.h, SCOUT, 2)
        self.assertEqual(self.h.wanted({1: 2, 2: 2}), {MAILLE, SCOUT})
        self.s.fight(self.h, MAILLE, 1)
        self.assertEqual(self.h.wanted({1: 2, 2: 2}), {SCOUT})
        self.assertEqual(self.h.wanted({2: 2}), {MAILLE, SCOUT})  # nobody counts the first item: more of it is good

    def test_kills_without_an_item(self):
        for _ in range(3):
            self.s.fight(self.h, MAILLE)
        self.s.fight(self.h, 5)  # not the quest's
        self.assertEqual(self.h.barren, 3)
        self.s.fight(self.h, MAILLE, 1)
        self.assertEqual(self.h.barren, 0)

    def hunts(self, minutes, item_every_s, start=1000.0):
        """A hunt looked at every second that gives an item now and then."""
        for i in range(int(minutes * 60)):
            if item_every_s and i % item_every_s == item_every_s - 1:
                self.s.bag[1] = self.s.bag.get(1, 0) + 1
            self.h.look(start + i)
        return start + minutes * 60

    def test_a_pace_too_slow_for_a_hundred(self):
        """2026-12-27: an archer of level 40 at "O'Fulle's Special Bait"."""
        self.hunts(10, 120)
        self.assertFalse(self.h.slow({1: 100}), "too early to tell")
        self.hunts(6, 120, 2000.0)
        self.assertTrue(self.h.slow({1: 100}), "eight in a quarter of an hour: three hours more")
        self.assertFalse(self.h.slow({1: 30}))
        self.assertFalse(self.h.slow({}), "nobody counts them")

    def test_a_good_pace(self):
        self.hunts(20, 30)
        self.assertFalse(self.h.slow({1: 100}))

    def test_only_the_hunt_counts(self):
        now = self.hunts(5, 120)
        self.hunts(5, 120, now + 3600.0)  # the way there, a shop
        self.assertLess(self.h.pace["379"][0], 601.0)

    def test_the_pace_is_kept_with_the_state(self):
        kept = {}
        Harvest(self.s, 379, [1], [MAILLE], {}, kept).look(1.0)
        self.assertEqual(list(kept), ["379"])

    def test_left_for_some_levels(self):
        r = Son(World())
        r.session.bag[HAMMER] = 1
        r.pace["44"] = [3600.0, 5.0]
        self.assertEqual(run_generic(r, 44), "slow")

    def test_the_ground_changes_with_the_monsters(self):
        s, homes = self.s, []
        hunter = SimpleNamespace(avoids=lambda x, y: False)
        traveller = SimpleNamespace(reach=lambda home, **k: True, interrupted=False)
        runner = QuestRunner(s, traveller, None, hunter)
        facts = QuestFacts(379, "Fantasy Wine", "", [], [], [MAILLE, SCOUT], [1, 2], 20, True, [])
        runner._spawns = lambda f, camps=False: [(Point(m, 0, 0), 1) for m in f.kill_npcs]
        full = set()

        def hunt(home, until, monsters, **k):
            homes.append((home.x, monsters))
            full.add(MAILLE if len(homes) == 1 else SCOUT)
            return HuntResult(kills=1, reason="done" if until() else "timeout")
        hunter.hunt = hunt
        r = runner.hunt_spread(facts, until=lambda: len(full) == 2, timeout=600,
                               wanted=lambda: {MAILLE, SCOUT} - full)
        self.assertEqual(r.reason, "done")
        self.assertEqual([m for _, m in homes], [{MAILLE, SCOUT}, {SCOUT}])
        self.assertEqual(homes[1][0], SCOUT)

    def test_a_slow_fight_is_not_left_for_another_ground(self):
        s, homes, alive = self.s, [], [True]
        s.world = SimpleNamespace(target_alive=lambda: alive[0], dead=False)
        traveller = SimpleNamespace(reach=lambda home, **k: True, interrupted=False)
        kills = iter([0, 1, 0, 0, 0])  # killed in the second turn; then a target it never gets at; then an empty place

        def hunt(home, until, monsters, **k):
            homes.append(home.x)
            alive[0] = len(homes) < 5
            return HuntResult(kills=next(kills), reason="timeout")
        runner = QuestRunner(s, traveller, None, SimpleNamespace(avoids=lambda x, y: False, hunt=hunt))
        runner._spawns = lambda f, camps=False: [(Point(0, 0, 0), 1), (Point(9000, 0, 0), 1), (Point(18000, 0, 0), 1)]
        runner._draw_spot = lambda spots: spots[0][0]
        facts = QuestFacts(379, "Fantasy Wine", "", [], [], [MAILLE], [1, 2], 20, True, [])
        runner.hunt_spread(facts, until=lambda: len(homes) == 5 and not alive[0], timeout=600, spot_s=75.0)
        self.assertEqual(homes, [0, 0, 0, 0, 9000])

    def test_with_company_to_the_fullest_place(self):
        """2026-12-28: eight of a clan walked between places of one and two wyrms, and one of four lay beside."""
        runner = QuestRunner(self.s, None, None, None)
        self.s.position = (0, 0, 0)
        self.s.players_near = lambda *a: 8 if a[0] == 9000 else 0  # its own people
        spots = [(Point(100, 0, 0), 2), (Point(9000, 0, 0), 4), (Point(30000, 0, 0), 4)]
        runner.fullest = True
        self.assertEqual({runner._draw_spot(spots).x for _ in range(20)}, {9000})


class BringTest(unittest.TestCase):
    """What the character does about an item its quest waits for."""

    def agent(self, adena, sold=True):
        s = World()
        s.adena = adena
        s.knowledge.item_price = lambda i: 1000
        a = Character.__new__(Character)
        a.session, a.quests, a.mind, a.failures = s, Son(s), None, {}
        a.state = SimpleNamespace(quest_lacks={}, failed={}, done_quests=[], quest_deaths={})
        a.fighter, a.hunter = SimpleNamespace(deaths=0), SimpleNamespace(alone=True)
        a.traveller = SimpleNamespace(merchant=lambda i: 5 if sold else None)
        a.equipment = SimpleNamespace(stock=lambda wanted: s.bag.update(wanted))
        a._hard_way = lambda quest_id: False
        a.shops, a.heavy, a.cfg = 0, False, SimpleNamespace(second_class=0)
        a.trainer = SimpleNamespace(called=lambda: lambda: False)
        a._must_shop = lambda: a.heavy
        s.char = SimpleNamespace(level=25)

        def shop(level):
            a.shops += 1
        a._do_shop = shop
        return a

    def test_cheap_enough_is_bought(self):
        a = self.agent(100_000)
        self.assertTrue(a._do_quest(44))
        self.assertEqual((a.state.done_quests, a.state.quest_lacks), ([44], {}))

    def test_too_dear_waits(self):
        for a in (self.agent(10_000), self.agent(100_000, sold=False)):
            self.assertFalse(a._do_quest(44))
            self.assertEqual(a.quests.hunts, 0)
            self.assertTrue(a._quest_waits(44))
            a.session.bag[HAMMER] = 1  # found, or bought of a player
            self.assertFalse(a._quest_waits(44))
            self.assertTrue(a._do_quest(44))

    def test_a_shop_that_does_not_help_breaks_no_hunt(self):
        """2026-12-26: a bag too heavy ended the hunt at once, 339 times."""
        a = self.agent(100_000)
        a.heavy = True
        self.assertTrue(a._do_quest(44))
        self.assertGreaterEqual(a.shops, 1)
        self.assertEqual(a.state.done_quests, [44])


    def test_two_deaths_alone_put_it_off(self):
        """2026-12-28: a bishop went on with its quest after each of four deaths, in one go at it."""
        def dies(alone, times):
            a, talks = self.agent(100_000), []
            a.hunter.alone = alone
            advance = a.quests.advance

            def deadly_way(*args, **kw):
                talks.append(1)
                a.fighter.deaths += len(talks) <= times
                return advance(*args, **kw)
            a.quests.advance = deadly_way
            a._do_quest(44)
            return a

        a = dies(True, 2)
        self.assertEqual((a.state.done_quests, len(a.state.quest_deaths["44"])), ([], 2))
        deaths, now = LoneDeaths(a.state.quest_deaths), time.time()
        self.assertEqual([deaths.put_off(44, now + t) for t in (0, 7100, 7300)], [True, True, False])
        self.assertFalse(deaths.put_off(45, now))
        deaths.note(44, 1, now + 7300)  # the first death anew
        self.assertFalse(deaths.put_off(44, now + 7300))
        self.assertEqual(dies(True, 1).state.done_quests, [44])
        self.assertEqual(dies(False, 2).state.quest_deaths, {}, "with a party it is no matter of the quest")


if __name__ == "__main__":
    unittest.main()
