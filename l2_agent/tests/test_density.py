"""
Where too many aggressive monsters stand close: a lone hunter, a quest and a small party keep out, the leader does not
pull its party into a camp.

Run from ``l2_agent/``: ``python -m unittest tests.test_density``.
"""

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.density import FROM_LEVEL, Density, most_fierce
from l2_agent.hunting import Hunter
from l2_agent.kbservice.client import KbError
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import Knowledge, Point
from l2_agent.quests import QuestRunner
from l2_agent.society.party_finder import GATHERING
from tests.test_deadly import finder
from tests.test_kb import world
from tests.test_party_play import make

CAMP, LOOSE = 0, 50000


def density(level=30, members=1, fierce=lambda x: 6 if x < 5000 else 1):
    """``fierce``: how many live around x."""
    asked = []

    def fierce_at(points, _level):
        asked.append(points)
        return [fierce(p.x) for p in points]

    party = SimpleNamespace(members=dict.fromkeys(range(members - 1))) if members > 1 else None
    out = Density(SimpleNamespace(char=SimpleNamespace(level=level), party=party, knowledge=SimpleNamespace(fierce_at=fierce_at)))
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

    def test_the_tables_count_the_aggressive_ones_on_the_floor(self):
        with tempfile.TemporaryDirectory() as folder:
            world(Path(folder))
            t = KbTables(folder, prefix="t_")
            spots = [(1000, 1000, -3000), (1000, 1000, -2000), (50000, 50000, -3000)]
            self.assertEqual(t.fierce_at(spots, 30), [3, 0, 0], "not on another floor, not the peaceful ones")
            self.assertEqual(t.fierce_at(spots, 35), [0, 0, 0], "those far under the level do not count")
            self.assertEqual(t.fierce_along((-9000, 1000, -2500), (9000, 1000, -2500), 30), 3, "on the way, a hill between")
            self.assertEqual(t.fierce_along((-9000, 9000, -2500), (9000, 9000, -2500), 30), 0)

    def test_an_old_service_does_not_stop_the_hunt(self):
        asked = []

        def call(method, **_):
            asked.append(method)
            raise KbError("unknown method 'fierce_at'")

        k = Knowledge.__new__(Knowledge)
        k.kb, k._no_fierce = SimpleNamespace(call=call), False
        with self.assertLogs("l2_agent.knowledge", "WARNING"):
            self.assertIsNone(k.fierce_at([Point(0, 0, 0)], 30))
        self.assertIsNone(k.fierce_at([Point(0, 0, 0)], 30))
        self.assertEqual(len(asked), 1)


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


class PartyTest(unittest.TestCase):
    """A party on the ground."""

    def lead(self, here, camp):
        """The leader at 0, a monster 700 off among ``camp`` aggressive ones and one 900 off among 1."""
        s, play = make(way="lead")
        s.mob(10, 700, 0, name="Ol Mahum Captain")
        s.mob(11, -900, 0, name="Wolf")
        around = {0: here, 700: camp, -900: 1}
        play.fighter.density = density(members=2, fierce=lambda x: around[min(around, key=lambda k: abs(k - x))])
        play.tick(time.time())
        return play

    def test_the_leader_does_not_pull_into_the_camp(self):
        self.assertEqual(self.lead(here=1, camp=6).pull, 11)
        self.assertEqual(self.lead(here=1, camp=2).pull, 10)

    def test_where_it_stands_among_them_it_goes_on_but_not_to_more(self):
        self.assertEqual(self.lead(here=6, camp=6).pull, 10)
        self.assertEqual(self.lead(here=6, camp=8).pull, 11)

    def test_with_only_the_camp_in_sight_it_looks_for_another_place(self):
        play = self.lead(here=1, camp=6)
        play.pull = 0
        play.session.world.target_id = 0
        play.session.world._ignored_entries.pop(11, None)
        play.session.char.radar.entries.pop(11, None)
        play.tick(time.time())
        self.assertEqual((play.pull, play.note), (0, "looks for a monster"))

    def test_the_place_of_a_small_party(self):
        def chosen(*fierce):
            f = finder(places=[{"place": str(n), "count": 20, "distance": 0, "crowd": 5, "fierce": n} for n in fierce])
            f.size = 3
            return {f._choose_place(1000.0) for _ in range(40)}

        self.assertEqual(chosen(1, 6), {"1"})
        self.assertEqual(chosen(5, 6), {"5"}, "with nothing better the least of them")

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
