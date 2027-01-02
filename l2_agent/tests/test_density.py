"""
Where too many aggressive monsters stand close: a lone hunter, a quest and a small party keep out, the leader does not
pull its party into a camp.

Run from ``l2_agent/``: ``python -m unittest tests.test_density``.
"""

import math
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd

from l2_agent.combat import HuntResult
from l2_agent.density import DEEPER, FROM_LEVEL, Density, entries_of, most_fierce, of_the_level, past_too_many, place_for, worth
from l2_agent.hunting import LAST_BELOW, Hunter
from l2_agent.kbservice import mob_clans
from l2_agent.kbservice.client import KbError
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import Knowledge, Point
from l2_agent.mind.servitor import ServitorKeeper
from l2_agent.quests import QuestRunner
from l2_agent.society.party_finder import GATHERING, PLAYING
from l2_agent.society.party_life import PARTY_DEATHS
from tests.test_deadly import finder
from tests.test_kb import world
from tests.test_party_play import make

CAMP, LOOSE = 0, 50000


def density(level=30, members=1, fierce=lambda x: 6 if x < 5000 else 1, packs=lambda x: 1, tough=lambda x: 1.0):
    """``fierce``: how many live around x; ``packs``: how many come at once there."""
    asked = []

    def fierce_at(points, _level):
        asked.append(points)
        return [fierce(p.x) for p in points]

    party = SimpleNamespace(members=dict.fromkeys(range(members - 1))) if members > 1 else None
    out = Density(SimpleNamespace(char=SimpleNamespace(level=level), party=party, knowledge=SimpleNamespace(
        fierce_at=fierce_at, packs_at=lambda points, _level: [packs(p.x) for p in points],
        tough_at=lambda points, _level: [tough(p.x) for p in points])))
    out.asked = asked
    return out


class DensityTest(unittest.TestCase):
    """How many are too many."""

    def test_the_bigger_the_party_the_more(self):
        most = [most_fierce(n) for n in range(1, 10)]
        self.assertEqual((most[0], sorted(most)), (2, most))
        self.assertEqual([density(members=n).too_much([(0, 0, 0)]) for n in (1, 4, 5)], [[True], [True], [False]])

    def test_a_spot_is_asked_for_once_and_beginners_are_let_alone(self):
        d = density()
        for _ in range(3):
            self.assertEqual(d.fierce([(0, 0, 0), (50, 0, 0), (50000, 0, 0)]), [6, 6, 1])
        self.assertEqual([len(points) for points in d.asked], [2])
        self.assertEqual(density(level=FROM_LEVEL - 1).too_much([(0, 0, 0)]), [False])

    def test_without_an_answer_there_is_no_rule_and_it_asks_again(self):
        d = density()
        answer, d.session.knowledge.fierce_at = d.session.knowledge.fierce_at, lambda *a: None
        self.assertEqual(d.too_much([(0, 0, 0)]), [False])
        d.session.knowledge.fierce_at = answer
        self.assertEqual(d.too_much([(0, 0, 0)]), [True])

    def test_a_spot_closed_to_one(self):
        self.assertTrue(density(members=5).closed_to_one((0, 0, 0)), "whoever else is in the party")
        self.assertFalse(density().closed_to_one((50000, 0, 0)))
        self.assertTrue(density(packs=lambda x: 3).closed_to_one((50000, 0, 0)))

    def test_alone_from_40_to_60_not_a_single_one(self):
        """2027-01-02: 158 of 398 deaths of lone hunters in the 15 % of their time with one or two of them around."""
        def much(level, members=1, n=1):
            return density(level=level, members=members, fierce=lambda x: n).too_much([(0, 0, 0)])[0]

        self.assertEqual([much(lv) for lv in (39, 40, 60, 61)], [False, True, True, False])
        self.assertFalse(much(45, n=0))
        self.assertFalse(much(45, members=2, n=2), "two stand as many as before")
        self.assertEqual(density(level=45, fierce=lambda x: 1).quiet([(0, 0, 0)]), [True])
        self.assertFalse(density(level=45, fierce=lambda x: 2).closed_to_one((0, 0, 0)), "it may stand there, not hunt")
        self.assertEqual(density(level=45, fierce=lambda x: 2).too_much([(0, 0, 0)], passing=True), [False], "and talk to somebody")

    def test_alone_from_61_on_the_much_weaker_ones_count_too(self):
        """2026-12-28: eight Lost Yetis and golems of level 57-60 killed a 67 where the count of its own level was 0."""
        def alone(level, members=1, weak=4):
            d = density(level=level, members=members)
            d.session.knowledge.fierce_at = lambda points, lv: [weak if lv <= level - DEEPER else 0 for _ in points]
            return d

        spot = [(0, 0, 0)]
        self.assertEqual([alone(lv).too_much(spot) for lv in (60, 61, 69, 70)], [[False], [True], [True], [False]])
        self.assertEqual(alone(65, weak=3).too_much(spot), [False])
        self.assertEqual(alone(65, members=3).too_much(spot), [False], "a party stands them")
        self.assertTrue(alone(65).closed_to_one(spot[0]))
        self.assertGreater(alone(65, weak=1).worth(spot, [60]), alone(65, weak=3).worth(spot, [60]))

    def test_the_tables_count_the_aggressive_ones_on_the_floor(self):
        with tempfile.TemporaryDirectory() as folder:
            world(Path(folder))
            t = KbTables(folder, prefix="t_")
            spots = [(1000, 1000, -3000), (1000, 1000, -2000), (50000, 50000, -3000)]
            self.assertEqual(t.fierce_at(spots, 30), [3, 0, 0], "not on another floor, not the peaceful ones")
            self.assertEqual(t.fierce_at(spots, 35), [0, 0, 0], "those far under the level do not count")
            self.assertEqual(t.fierce_along((-9000, 1000, -2500), (9000, 1000, -2500), 30), 3, "on the way, a hill between")
            self.assertEqual(t.fierce_along((-9000, 9000, -2500), (9000, 9000, -2500), 30), 0)

    def test_the_monsters_of_a_valley_do_not_all_live_in_its_middle(self):
        """2026-12-28, Tanor Canyon: sixteen on ground 6000 wide, all counted at its centre."""
        square = [[(x, y) for x, y in ((-3000, -3000), (3000, -3000), (3000, 3000), (-3000, 3000))]]
        valley = [{"nodes": n, "min_z": -3700, "max_z": -2300} for n in square]
        with tempfile.TemporaryDirectory() as folder:
            world(Path(folder))
            t = KbTables(folder, prefix="t_")
            t.__dict__["_aggressive"] = pd.DataFrame({
                "cx": [0.0, 20000.0], "cy": [0.0, 0.0], "cz": [-3000.0, -3000.0], "level": [47, 47], "count": [16, 3],
                "territories": [valley, None], "x": [math.nan, 20000.0]})
            middle, corner, outside, fixed = t.fierce_at([(0, 0, -3000), (2900, 2900, -3000), (4600, 0, -3000), (20000, 0, -3000)], 49)
            self.assertIn(middle, (2, 3, 4), "a circle of 1500 is a fifth of the ground")
            self.assertTrue(0 < corner < middle)
            self.assertEqual((outside, fixed), (0, 3))
            self.assertEqual(t.fierce_along((-9000, 0, -3000), (9000, 0, -3000), 49), middle)

    def test_a_way_is_harsh_by_who_stands_near_it(self):
        """2026-12-31: a jump was dear for a monster 4000 away and two levels higher, whatever the height."""
        square = [[(x, y) for x, y in ((-3000, -3000), (3000, -3000), (3000, 3000), (-3000, 3000))]]
        with tempfile.TemporaryDirectory() as folder:
            world(Path(folder))
            t = KbTables(folder, prefix="t_")
            t.__dict__["_aggressive"] = pd.DataFrame({
                "cx": [0.0, 20000.0], "cy": [0.0, 0.0], "cz": [-3000.0, -3000.0], "level": [40, 12], "count": [16, 1],
                "territories": [[{"nodes": n, "min_z": -3700, "max_z": -2300} for n in square], None], "x": [math.nan, 20000.0]})

            def harsh(a, b, level):
                return t.harsh_ways([(a, b)], level)[0]

            corner, off = (3000, 3000, -3000), (7000, 0, -3000)
            self.assertTrue(harsh(corner, corner, 34), "they live all over their ground, not at its middle only")
            self.assertFalse(harsh(off, off, 34), "nobody near: 4000 to the ground")
            self.assertTrue(harsh(off, (-7000, 0, -3000), 34), "on the way on from it")
            self.assertFalse(harsh(off, (-7000, 0, -3000), 36), "four levels more are no more than the place itself has")
            self.assertFalse(harsh((3000, 3000, 0), (3000, 3000, 0), 34), "in the caves below")
            self.assertTrue(harsh((20000, 500, -3000), (24000, 500, -3000), 10), "the werewolves of level 12 that killed level 10")
            self.assertFalse(harsh((20000, 500, -3000), (24000, 500, -3000), 11))
            self.assertEqual(t.harsh_ways([], 34), [])

    def test_the_tables_count_who_comes_when_one_is_hit(self):
        clans = {2: (300, frozenset({"GOBLIN"})), 1: (300, frozenset({"GOBLIN"})), 3: (300, frozenset({"ORC"}))}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(mob_clans, "load", lambda: clans):
            world(Path(folder))
            t = KbTables(folder, prefix="t_")
            here, orcs = (1200, 900, -3000), (52000, 50000, -3000)
            self.assertEqual(t.packs_at([here, orcs, (90000, 0, 0)], 30), [3, 4, 0], "the goblins of level 5 do not count")
            self.assertEqual(t.packs_at([here], 5), [7], "the peaceful ones call their lord")
            self.assertEqual(t.pack_along((-9000, 900, -2500), (9000, 900, -2500), 30), 3)

    def test_the_datapack_says_who_helps_whom(self):
        clans = mob_clans.load()
        talakin, archer, wind = (clans[i][1] for i in (20755, 20756, 21026))
        self.assertTrue(mob_clans.helps(talakin, archer))
        self.assertFalse(mob_clans.helps(talakin, wind))
        self.assertTrue(mob_clans.helps(talakin, frozenset({"ALL"})))
        self.assertFalse(mob_clans.helps(frozenset(), frozenset({"ALL"})))

    def test_an_old_service_does_not_stop_the_hunt(self):
        asked = []

        def call(method, **_):
            asked.append(method)
            raise KbError("unknown method 'fierce_at'")

        k = Knowledge.__new__(Knowledge)
        k.kb, k._unknown = SimpleNamespace(call=call), set()
        with self.assertLogs("l2_agent.knowledge", "WARNING"):
            self.assertIsNone(k.fierce_at([Point(0, 0, 0)], 30))
        self.assertIsNone(k.fierce_at([Point(0, 0, 0)], 30))
        self.assertEqual(len(asked), 1)


class WayTest(unittest.TestCase):
    """The way of one alone is looked at from end to end, along the ground."""

    def test_past_a_camp(self):
        d = density(level=40, fierce=lambda x: 3 if 19000 < x < 21000 else 1)
        past = lambda a, b, most=1: past_too_many(d, (a, 0, 0), Point(b, 0, 0), most)  # noqa: E731
        self.assertTrue(past(0, 40000) and past(40000, 0))
        self.assertFalse(past(0, 15000) or past(0, 40000, 3) or past(5000, 5000))
        self.assertTrue(past(0, 5000, 0))
        self.assertTrue(past_too_many(density(level=40, fierce=lambda x: 1, packs=lambda x: 3), (0, 0, 0), Point(5000, 0, 0), 1), "a pack")

    def test_the_heights_are_those_of_the_ground(self):
        d = density(level=40)
        d.session.ground = lambda x, y, z: None if x < 2000 else round(x / 10)
        d.fierce = d.packs = lambda points: self.seen.extend(points) or [0] * len(points)
        self.seen = []
        self.assertFalse(past_too_many(d, (0, 0, 50), Point(4000, 0, 9000), 1))
        self.assertEqual([z for _, _, z in self.seen[:5]], [50, 50, 240, 320, 400])


class AloneTest(unittest.TestCase):
    """A character on its own."""

    def hunter(self, members=1, loose=True):
        xs = (CAMP, LOOSE) if loose else (CAMP,)
        grounds = [{"name": str(x), "level": 30, "count": 50 if x == CAMP else 2, "cx": x, "cy": 0, "cz": 0} for x in xs]
        d = density(members=members)
        s = d.session
        s.char.class_id, s.position, s.adena = 1, (0, 0, 0), 0
        s.distance = lambda x, y: Point(0, 0, 0).distance(x, y)
        k = s.knowledge
        k.hunting_grounds, k.spawn_points = lambda *a, **kw: grounds, lambda m: [Point(x, 0, 0) for x in xs]
        k.dangerous_at, k.npc = lambda points, level: [False] * len(points), lambda m: {"level": 30}
        k.spawns_of = lambda ids: [{"cx": x, "cy": 0, "cz": 0, "count": 3} for x in xs]
        traveller = SimpleNamespace(here=SimpleNamespace(contains=lambda x, y: True), plan=lambda *a, **kw: [], plan_from_town=lambda *a, **kw: [])
        return Hunter(s, traveller, SimpleNamespace(density=d), None)

    def quests(self, hunter):
        q = QuestRunner.__new__(QuestRunner)
        q.session, q.hunter, q.area, q._unreachable = hunter.session, hunter, None, set()
        q.book = SimpleNamespace(facts=lambda _id: SimpleNamespace(name="Q", kill_npcs=[1]))
        return q

    def test_under_twenty_the_least_crowded_rather_than_none(self):
        """2026-12-29: 40 deaths at the golems of quest 152, among up to 16 aggressive monsters, for the rule began at 20."""
        for level, loose, found in ((12, True, str(LOOSE)), (12, False, "Rim"), (30, False, None)):
            hunter = self.hunter(loose=loose)
            hunter.session.char.level, hunter._elsewhere = level, lambda: []
            grounds = [{**g, "level": level} for g in hunter.session.knowledge.hunting_grounds()]
            if not loose:
                grounds.append({**grounds[0], "name": "Rim", "cx": 4000})
                hunter.session.knowledge.fierce_at = lambda points, _level: [3 if p.x == 4000 else 16 for p in points]
            hunter.session.knowledge.hunting_grounds = lambda area, lv, below, above, passive_only: grounds if above > 0 else []
            ground = hunter._choose_ground(level - 1.0, False)
            self.assertEqual(ground and ground["name"], found)

    def test_a_small_purse_takes_the_cheapest_ground(self):
        """2027-01-02: 39 000 of 50 000 adena went for a ground beyond Schuttgart, and it stood in Rune with 19 for the day."""
        hunter = self.hunter()
        k, t, s = hunter.session.knowledge, hunter.traveller, hunter.session
        s.char.level, s.adena, k.fierce_at = 41, 50000, lambda points, _level: [0] * len(points)
        rows = [{"name": n, "level": 38, "count": 5, "cx": x, "cy": 0, "cz": 0} for n, x in (("near", LOOSE), ("far", 90000))]
        k.hunting_grounds = lambda *a, **kw: rows
        hunter._elsewhere, hunter._has_way = lambda: [], lambda g: True
        t.plan, t.fare = lambda *a, **kw: None, lambda goal: 39000 if goal.x > LOOSE else 18000
        self.assertEqual({hunter._choose_ground(40.0, False)["name"] for _ in range(20)}, {"near"})
        self.assertEqual(hunter._unreachable, type(hunter._unreachable)(), "dear is not out of reach")

    def test_the_rim_of_an_ant_hill(self):
        hunter = self.hunter()
        points = [Point(x, 0, 0) for x in range(6)]
        around = [19, 15, 30, 12, 5, 40]
        hunter.session.knowledge.threats = lambda a, b, *_, company: [(a.x, 0, 0, 600)] * around[a.x]
        self.assertEqual([p.x for p in hunter.least_packed(points)], [3, 4])
        self.assertEqual({p.x for p in hunter.least_packed([*points, *[points[5]] * 40, *[points[2]] * 30])}, {3, 4})
        around[:] = [6, 1, 5, 12, 0, 40]
        self.assertEqual([p.x for p in hunter.least_packed(points)], [0, 1, 2, 4], "few enough")

    def test_away_from_a_raid_boss(self):
        hunter = self.hunter()  # Nameless Revenant around Evil Spirit Tempest, and those on the slope above
        here, far = Point(53112, 143483, -3907), Point(57732, 142739, -2391)
        self.assertEqual(hunter.clear_of_raids([here, far]), [far])
        self.assertEqual(hunter.clear_of_raids([here]), [here])

    def test_hunts_out_of_the_camp(self):
        hunter = self.hunter()
        self.assertEqual({hunter._choose_ground(30.0, False)["name"] for _ in range(20)}, {str(LOOSE)})
        self.assertEqual({hunter._monster_spot([1]).x for _ in range(20)}, {LOOSE})
        self.assertIsNone(self.hunter(loose=False)._choose_ground(30.0, False))

    def test_alone_from_level_40_on_it_takes_weaker_ones(self):
        for level, asks in ((39, (4, 2)), (40, (7, -2)), (60, (7, -2)), (61, (7, -2)), (69, (7, -2)), (70, (8, -3))):
            hunter = self.hunter()
            hunter.session.char.level = level
            asked = []
            hunter.session.knowledge.hunting_grounds = lambda area, lv, below, above, passive_only: asked.append((below, above)) or []
            hunter._choose_ground(level - 1.0, False)
            self.assertEqual(set(asked[:-1]), {asks})
            self.assertEqual(asked[-1], (LAST_BELOW, -asks[0] - 1), "for want of any way to those")
        hunter = self.hunter(members=3)
        hunter.session.char.level = 45
        hunter.session.knowledge.hunting_grounds = lambda area, lv, below, above, passive_only: asked.append((below, above)) or []
        asked.clear()
        hunter._choose_ground(44.0, False)
        self.assertEqual(asked[0], (4, 2), "in company as before")

    def test_the_place_for_so_many(self):
        middle, edge = ({"place": "Springs", "crowd": c, "fierce": f, "pack": 1, "tough": t} for c, f, t in ((9, 5, 1.0), (4, 1, 1.0)))
        self.assertIs(place_for([middle, edge], 5, 70), middle)
        self.assertIs(place_for([middle, edge], 2, 70), edge)
        self.assertIs(place_for([middle, {**edge, "tough": 3.0}, edge], 2, 70), edge)
        known = entries_of(lambda level: [{"place": "Springs", "x": level, "edge": {"x": -level}}], 70)
        self.assertEqual([(p["x"], p["under"]) for p in known], [(70, 0), (-70, 0), (66, 4), (-66, 4), (63, 7), (-63, 7)])
        self.assertGreater(worth(3, 70, 1, 1.0, 4), worth(1, 70, 1, 1.0, 4))
        self.assertGreater(worth(1, 40, 1, 1.0, 4), worth(1, 70, 1, 1.0, 4), "a death costs more there")

    def test_easier_places_are_for_want_of_others(self):
        """2026-12-28: parties of level 59 went to the Outlaw Forest with its many monsters of level 52."""
        places = [{"place": str(i), "under": under} for i, under in enumerate((0, 0, 4, 7))]

        def under(level, found=places, taken=frozenset()):
            return [p["under"] for p in of_the_level(found, level, taken)]

        self.assertEqual(under(59), [0, 0])
        self.assertEqual(under(59, places[1:]), [0, 4], "one alone is no choice")
        self.assertEqual(under(59, taken={"0"}), [0, 0, 4], "others are there")
        self.assertEqual(under(59, places[2:]), [4, 7])
        self.assertEqual(under(65), [0, 0, 4])
        self.assertEqual(under(76), [0, 0, 4, 7])
        self.assertEqual(under(59, []), [])

    def test_a_support_alone_hunts_weak_monsters_that_leave_it_alone(self):
        hunter = self.hunter()
        asked, answers = [], {True: [], False: [{"name": "Weak", "level": 26, "count": 3, "cx": LOOSE, "cy": 0, "cz": 0}]}

        def grounds(area, level, below, above, passive_only):
            asked.append((below, above, passive_only))
            return answers[passive_only]

        hunter.session.knowledge.hunting_grounds, hunter.session.char.class_id = grounds, 50
        self.assertEqual(hunter._choose_ground(29.0, True)["name"], "Weak", "aggressive ones only when there are no others")
        self.assertEqual(set(asked[:4]), {(5, -3, True)}, "first in every area")
        asked.clear()
        self.assertEqual(hunter._choose_ground(29.0, True)["name"], "Weak")
        self.assertEqual(asked, [], "it keeps to it")
        hunter.ground["level"] = 30
        hunter._choose_ground(29.0, True)
        self.assertTrue(asked, "not to one of its own level")
        hunter.session.party = SimpleNamespace(members={1: {}, 2: {}, 3: {}, 4: {}})
        asked.clear()
        hunter._choose_ground(29.0, False)
        self.assertEqual(asked[0], (4, 2, False), "with a party as everybody")

    def test_a_big_party_hunts_in_it(self):
        hunter = self.hunter(members=5)
        self.assertIn(str(CAMP), {hunter._choose_ground(30.0, False)["name"] for _ in range(40)})

    def test_a_quest_with_its_monsters_in_a_camp_is_for_later(self):
        q = self.quests(self.hunter())
        facts = q.book.facts(1)
        self.assertEqual([p.x for p, _ in q._spawns(facts)], [LOOSE])
        q = self.quests(self.hunter(loose=False))
        self.assertTrue(q.too_hard(1))
        self.assertEqual([p.x for p, _ in q._spawns(facts, camps=True)], [CAMP], "one taken already goes there all the same")
        self.assertFalse(self.quests(self.hunter(members=5, loose=False)).too_hard(1))

    def test_alone_it_does_not_follow_the_monsters_into_the_camp(self):
        """2027-01-02: aden006 died at a quest 4 km from the spot it was sent to, 91 of 158 such deaths were in a camp."""
        hunter, home = self.hunter(), Point(LOOSE, 0, 0)
        seen = [{"object_id": 1, "x": 100, "y": 0, "z": 0}, {"object_id": 2, "x": LOOSE + 900, "y": 0, "z": 0}]
        self.assertEqual([e["object_id"] for e in hunter._in_camps(home, seen)], [1])
        asked = len(hunter.fighter.density.asked)
        seen[1]["x"] = 300
        self.assertEqual([e["object_id"] for e in hunter._in_camps(home, seen)], [1], "one that is hunted may run where it likes")
        self.assertEqual(len(hunter.fighter.density.asked), asked, "each is asked for once")
        self.assertEqual(hunter._in_camps(Point(CAMP, 0, 0), [{"object_id": 3, "x": 200, "y": 0, "z": 0}]), [],
                         "sent into a camp (a class quest) it fights there")
        hunter.session.party = SimpleNamespace(members={1: {}})
        self.assertEqual(hunter._in_camps(home, [{"object_id": 4, "x": 100, "y": 0, "z": 0}]), [], "a party has its own rule")

    def test_the_rule_holds_for_the_hunt_only(self):
        hunter = self.hunter()
        hunter.fighter.rooms, held = SimpleNamespace(own_rest=lambda on: None), []
        hunter._hunt = lambda *a: held.append(hunter.fighter.off_limits)
        Hunter.hunt.__wrapped__(hunter, Point(LOOSE, 0, 0), lambda: False)
        self.assertEqual((callable(held[0]), hunter.fighter.off_limits), (True, None))

    def test_how_long_it_stands_about(self):
        """A target behind a wall, a treasure chest beside the camp: neither is a fight."""
        hunter, now = self.hunter(), 1000.0
        world = hunter.session.world = SimpleNamespace(dead=False, sitting=False, last_hit_at=0.0)
        hunter.fighter.attackers = lambda _now: []
        hunter._fought_at, hunter._camps = now, {1: False}
        self.assertEqual([hunter._no_fight(now + s) for s in (100.0, 170.0, 190.0)], [False, False, True])
        hunter._camps[2] = True
        self.assertEqual([hunter._no_fight(now + s) for s in (80.0, 100.0)], [False, True])
        world.last_hit_at = now + 60.0
        self.assertFalse(hunter._no_fight(now + 100.0))
        world.sitting = True
        self.assertFalse(hunter._no_fight(now + 500.0))
        world.sitting = False
        self.assertFalse(hunter._no_fight(now + 580.0), "the rest does not count")

    def test_a_ground_with_only_such_monsters_is_left(self):
        hunter = self.hunter()
        hunter.session.players_near = lambda *a: 0
        hunter.cfg = SimpleNamespace(crowd_radius=1.0, crowd_share=1.0)
        hunter.traveller.reach = lambda *a, **kw: True
        hunter.fighter.deaths = 0
        hunter.hunt = lambda *a, **kw: HuntResult(reason="no fight")
        with mock.patch.object(ServitorKeeper, "of", lambda _s: SimpleNamespace(bring=lambda *a: None, pet=lambda: None)):
            hunter.hunt_ground(30.0, False, lambda: False, 600.0)
        self.assertIsNone(hunter.ground)
        self.assertTrue(hunter._shut({"cx": LOOSE, "cy": 0}), "for a while")
        self.assertEqual(hunter._eased, 0, "they are not too strong")

    def test_a_quest_waits_when_its_monsters_stand_among_too_many(self):
        q = self.quests(self.hunter())
        q.levels, q.fullest, visited = 2, False, []
        q.traveller = SimpleNamespace(reach=lambda *a, **kw: True, interrupted=False)
        q.session.players_near, q.session.world = lambda *a: 0, SimpleNamespace(dead=False, target_alive=lambda: False)
        q._spawns = lambda facts, **kw: [(Point(LOOSE, 0, 0), 3), (Point(-LOOSE, 0, 0), 3)]
        q.hunter.hunt = lambda home, **kw: visited.append(home.x) or HuntResult(reason="no fight")
        facts = SimpleNamespace(name="Q", kill_npcs=[1])
        self.assertEqual(q._hunt_spread(facts, lambda: False, 1200.0, 3, 90.0, (), None).reason, "no way")
        self.assertEqual(sorted(visited), [-LOOSE, LOOSE], "each spot once")


class PartyTest(unittest.TestCase):
    """A party on the ground."""

    def lead(self, here, camp, packs=None):
        """The leader at 0, a monster 700 off among ``camp`` aggressive ones and one 900 off among 1."""
        s, play = make(way="lead")
        s.mob(10, 700, 0, name="Ol Mahum Captain")
        s.mob(11, -900, 0, name="Wolf")
        around = {0: here, 700: camp, -900: 1}
        play.fighter.density = density(members=2, fierce=lambda x: around[min(around, key=lambda k: abs(k - x))],
                                       packs=lambda x: (packs or {}).get(min(around, key=lambda k: abs(k - x)), 1))
        play.tick(time.time())
        return play

    def test_the_leader_does_not_pull_into_the_camp(self):
        self.assertEqual(self.lead(here=1, camp=6).pull, 11)
        self.assertEqual(self.lead(here=1, camp=2).pull, 10)

    def test_nor_where_a_big_pack_comes(self):
        """2026-12-27: a Talakin, its archers and raiders, five at once; two of them are aggressive."""
        self.assertEqual(self.lead(here=1, camp=1, packs={700: 5}).pull, 11)
        self.assertEqual(self.lead(here=1, camp=1, packs={700: 2}).pull, 10)
        self.assertEqual(self.lead(here=1, camp=1, packs={0: 5, 700: 5}).pull, 10, "they stand among them already")

    def test_where_it_stands_among_them_it_goes_on_but_not_to_more(self):
        self.assertEqual(self.lead(here=6, camp=6).pull, 10)
        self.assertEqual(self.lead(here=6, camp=8).pull, 11)

    def test_on_the_ground_of_an_order_it_goes_among_them(self):
        """2026-12-28 13:18:25: three Nightmares 1250-1500 away, a tank and its Bishop told to fight there stood for 40 s."""
        def pulled(field, packs=1):
            s, play = make(way="lead")
            play._radius, play.field = 3000.0, field
            s.mob(10, 1300, 0, name="Nightmare Keeper")
            play.fighter.density = density(members=2, fierce=lambda at: 16 if at > 1000 else 0, packs=lambda at: packs if at > 1000 else 1)
            play.tick(time.time())
            return play.pull

        self.assertEqual(pulled(Point(2000, 0, -5000)), 10)
        self.assertEqual(pulled(None), 0, "nobody named the ground")
        self.assertEqual(pulled(Point(2000, 0, -5000), packs=5), 0, "nor into a pack")

    def test_with_only_the_camp_in_sight_it_looks_for_another_place(self):
        play = self.lead(here=1, camp=6)
        play.pull = 0
        play.session.world.target_id = 0
        play.session.world._ignored_entries.pop(11, None)
        play.session.char.radar.entries.pop(11, None)
        play.tick(time.time())
        self.assertEqual((play.pull, play.note), (0, "too many aggressive monsters there"))

    def test_the_place_of_a_small_party(self):
        def chosen(*fierce):
            f = finder(places=[{"place": str(n), "count": 20, "distance": 0, "crowd": 5, "fierce": n} for n in fierce])
            f.size = 3
            return {f._choose_place(1000.0) for _ in range(40)}

        self.assertEqual(chosen(1, 6), {"1"})
        self.assertEqual(chosen(5, 6), {"5"}, "with nothing better the least of them")

    def test_no_place_with_packs(self):
        def place(name, pack, count=20, **more):
            return {"place": name, "count": count, "distance": 0, "crowd": 5, "fierce": 3, "pack": pack, **more}

        def chosen(*places):
            f = finder(places=list(places))
            return {f._choose_place(1000.0) for _ in range(40)}

        self.assertEqual(chosen(place("Fortress", 4, 900), place("Hill", 1, fierce=7)), {"Hill"})
        self.assertEqual(chosen(place("Fortress", 4), place("Isle", 3)), {"Fortress", "Isle"}, "all are like that")
        self.assertEqual(chosen(place("Fortress", 4), place("Hill", 1, deadly=True)), {"Fortress"})
        hill = place("Hill", 1, fierce=4)
        for size, able in ((3, {"Hill", "Den"}), (2, {"Den"})):
            f = finder(places=[hill, place("Den", 2, fierce=2)])
            f.size = size
            self.assertEqual({p["place"] for p in f._open_places(size)}, able)
        f = finder(places=[place("Fortress", 4), place("Hill", 1)])
        self.assertEqual(f._packed(), {"Fortress"})

    def test_a_place_that_killed_the_party_is_remembered_after_it(self):
        f = finder(places=[])
        f.place, f.state = "Fortress", PLAYING
        for i in range(PARTY_DEATHS):
            f.life.falls.append(1000.0 + i)
        f._leave(1010.0)
        self.assertIn("Fortress", f._bad)
        f.place = "Hill"
        f.life.moved()
        f._leave(1020.0)
        self.assertNotIn("Hill", f._bad)

    def test_the_place_is_weighed_for_those_who_go(self):
        """2026-12-26: chosen for five, and two went there."""
        for size, there in ((5, "Rich"), (2, "Calm")):
            f = finder(party=[{"name": n, "distance": 100} for n in "ABCD"[:size - 1]], places=[
                {"place": "Rich", "count": 900, "distance": 0, "crowd": 5, "fierce": 6},
                {"place": "Calm", "count": 20, "distance": 0, "crowd": 5, "fierce": 1}])
            f.size, f.organizes, f.place, f.state, f.since, f._asked_ready = 5, True, "Rich", GATHERING, 4000.0, 1.0
            f._gather(5000.0, True)
            self.assertEqual(f.place, there)
            f.place = "Elsewhere"  # agreed on by name, its monsters are not known
            f._asked_ready = 1.0
            f._gather(5000.0, True)
            self.assertEqual(f.place, "Elsewhere")


if __name__ == "__main__":
    unittest.main()
