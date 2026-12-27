"""The traveller picks the spawn of an NPC it can get to, not the one nearest as the crow flies."""

import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

from l2_agent.hunting import Hunter
from l2_agent.journal import Journal
from l2_agent.knowledge import Point
from l2_agent.market.places import MARKETS
from l2_agent.travel import PASSAGES, Frozen, Hop, Traveller, realm

HERE = Point(12504, 16367, -4584)  # the Dark Elf Village
BEHIND_MOUNTAINS = Point(42924, -41424, -2188)  # 65 000 away: too far to walk, the gatekeepers ask 36 000
OVER_A_GATEKEEPER = Point(-12345, 121695, -2984)  # 108 000 away, one teleport for 10 000
TOWN = Point(-12672, 122776, -3116)


class FakeKnowledge:
    """Two spawns of the NPC."""

    def spawn_points(self, npc_id, area=None):
        return [BEHIND_MOUNTAINS, OVER_A_GATEKEEPER]


def traveller(adena: int, level: int = 41) -> Traveller:
    s = SimpleNamespace(knowledge=FakeKnowledge(), position=(HERE.x, HERE.y, HERE.z), adena=adena,
                        char=SimpleNamespace(level=level))
    s.distance = lambda x, y: HERE.distance(x, y)
    t = Traveller.__new__(Traveller)
    t.session, t.scope, t._dead_ends = s, None, {}
    t._harsh = frozenset  # no destination is dangerous
    t._network = lambda: [(30134, Point(9670, 15537, -4568), [Hop(30134, "The Town of Gludio", 10000, TOWN)])]
    t._towns = t._network
    return t


class EasiestSpawnTest(unittest.TestCase):
    """Traveller._easiest_spawn."""

    def test_the_spawn_one_teleport_away(self):
        self.assertEqual(traveller(15000)._easiest_spawn(1, BEHIND_MOUNTAINS), OVER_A_GATEKEEPER)

    def test_free_below_level_41(self):
        self.assertEqual(traveller(0, level=40)._easiest_spawn(1, BEHIND_MOUNTAINS), OVER_A_GATEKEEPER)

    def test_none_without_the_fee(self):
        self.assertIsNone(traveller(5000)._easiest_spawn(1, BEHIND_MOUNTAINS))


class JourneyTest(unittest.TestCase):
    """2026-12-26: hunts far from every gatekeeper, a shore no way leads inland from, blows that broke the scroll."""

    GOAL, SHORE, MINES = Point(20000, 0, 0), Point(30000, 0, 0), Point(24000, 30000, 0)
    GATE = Point(0, 100000, 0)

    def start(self, at: Point) -> Traveller:
        world = SimpleNamespace(teleports=0, dead=False)
        s = SimpleNamespace(knowledge=None, adena=10**6, char=SimpleNamespace(level=41), world=world,
                            item_count=lambda i: 1, journal=SimpleNamespace(_stack=[SimpleNamespace(kind="journey")],
                                                                            hint=lambda *a: None))
        t = Traveller.__new__(Traveller)
        t.session, t.scope, t._dead_ends, t._lost, t.observer, t.interrupted = s, None, {}, {}, None, False
        t.nav = SimpleNamespace(geomap=None)
        t.fighter = SimpleNamespace(deaths=0)
        t._network = lambda: [(1, self.GATE, [Hop(1, "Shore", 100, self.SHORE), Hop(1, "Mines", 5000, self.MINES)])]
        t._towns = t._network

        def go(p: Point, jump: bool = True) -> bool:
            s.position = (p.x, p.y, p.z)
            s.distance = p.distance
            world.teleports += jump
            return True

        go(at)
        t.escape = lambda: go(self.GATE)
        t.jumps = []

        def teleport(npc_id, destination, **kw):
            t.jumps.append(destination)
            return go({"Shore": self.SHORE, "Mines": self.MINES}[destination])

        t.teleport = teleport
        t.walk = lambda goal, **kw: s.position != (30000, 0, 0) and go(goal, jump=False)
        return t

    def test_from_a_place_nothing_leads_out_of_by_the_scroll(self):
        t = self.start(Point(-100000, 0, 0))
        self.assertIsNone(t.plan(self.GOAL))
        self.assertTrue(t.plan_from_town(self.GOAL))

    def test_another_destination_when_no_way_leads_on_from_one(self):
        t = self.start(self.GATE)
        self.assertTrue(t.reach(self.GOAL))
        self.assertEqual(t.jumps, ["Shore", "Mines"])
        t.jumps.clear()
        t.escape()
        self.assertTrue(t.reach(self.GOAL))
        self.assertEqual(t.jumps, ["Mines"])  # it remembers

    def test_a_destination_the_map_knows_no_way_from_is_not_paid_for(self):
        t = self.start(self.GATE)
        t.nav = SimpleNamespace(geomap=object(), way=lambda a, b: None if a == self.SHORE else [b])
        self.assertTrue(t.reach(self.GOAL))
        self.assertEqual(t.jumps, ["Mines"])

    def test_another_destination_after_a_death_on_the_way_from_one(self):
        t = self.start(self.GATE)
        walk = t.walk

        def die(goal, **kw):
            if t.session.position != (30000, 0, 0):
                return walk(goal)
            t.fighter.deaths += 1
            t.escape()
            return False

        t.walk = die
        beside = Point(self.GOAL.x, 6000, 0)  # another monster of the same kind
        self.assertFalse(t.reach(self.GOAL))
        self.assertTrue(t.reach(beside))
        self.assertEqual(t.jumps, ["Shore", "Mines"])

    def test_not_on_foot_again_from_the_town_it_died_on_the_way_from(self):
        town = Point(self.GATE.x + 300, self.GATE.y, 0)  # as from Giran through the canyon of Tanor, five times
        goal = Point(20000, 85000, 0)
        t = self.start(town)
        t._network = lambda: [(1, self.GATE, [Hop(1, "Mines", 5000, Point(24000, 60000, 0))])]
        self.assertEqual(t.plan(goal), [])

        def die(goal, **kw):
            t.fighter.deaths += 1
            t.session.world.teleports += 1
            return False

        t.walk = die
        self.assertFalse(t.reach(goal))
        self.assertEqual([h.destination for h in t.plan(goal)], ["Mines"])
        t._network = lambda: [(1, self.GATE, [])]
        self.assertEqual(t.plan(goal), [], "there is no other way")

    def test_the_nearest_gatekeeper_however_far_in_the_wilds(self):
        t = self.start(Point(0, 60000, 0))  # 40000 from it as the crow flies
        t.jumps = t.plan(self.GOAL, on_foot=False)
        self.assertTrue(t.jumps)

    def test_unstuck_where_no_gatekeeper_is_near_and_no_scroll_is_left(self):
        t = self.start(Point(-100000, 0, 0))
        t.session.item_count = lambda i: 0
        t._unstuck, t.escape = t.escape, None
        self.assertTrue(t.reach(self.GOAL))

    def test_not_among_monsters_far_above_its_level_when_there_is_another_way(self):
        t = self.start(self.GATE)
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Shore"])
        t.session.knowledge = SimpleNamespace(dangerous_at=lambda points, level, radius: [p == self.SHORE for p in points])
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Mines"])

    def test_into_the_ruins_only_by_their_gatekeeper(self):
        island, harbour, nahir = Point(-84141, 244623, -3729), Point(47938, 230000, -3480), Point(48001, 244347, -6563)
        t = self.start(harbour)
        t._network = lambda: [(1, harbour, [Hop(1, "Island", 100, island)]), *PASSAGES]
        self.assertEqual([h.npc_id for h in t.plan(nahir)], [1, 30427])
        self.assertEqual([h.npc_id for h in t.plan(island, start=nahir)], [30429])
        self.assertEqual(t.fee(30427, "Teleport into the ruins"), 0)

    def test_through_the_floors_of_cruma_tower(self):
        marsh, porta, third = Point(20000, 110000, -3400), Point(11598, 120256, -12085), Point(17000, 112000, -6600)
        t = self.start(marsh)
        t._network = lambda: PASSAGES
        self.assertEqual([h.npc_id for h in t.plan(porta)], [30483])
        self.assertEqual([h.npc_id for h in t.plan(third)], [30483, 30487, 30486])
        self.assertEqual([h.npc_id for h in t.plan(marsh, start=third)], [31843, 30485, 30484])

    def test_a_destination_the_map_knows_a_way_from_is_kept_after_a_lost_walk(self):
        t = self.start(self.GATE)
        t.nav = SimpleNamespace(geomap=object(), way=lambda a, b: [b])
        self.assertFalse(t.reach(self.GOAL))
        self.assertFalse(t._dead_ends)
        t.escape()
        self.assertFalse(t.reach(self.GOAL))  # lost at the same spot again
        t.escape()
        self.assertTrue(t.reach(self.GOAL))
        self.assertEqual(t.jumps, ["Shore", "Shore", "Mines"])

    def test_the_way_it_died_on_is_taken_again_when_there_is_no_other(self):
        porta, marsh = Point(11598, 120256, -12085), Point(20000, 110000, -3400)
        t = self.start(marsh)
        t._network = lambda: PASSAGES
        t._dead_end(PASSAGES[2][2][0].arrival, porta, "died on the way", 12000.0)
        self.assertEqual([h.npc_id for h in t.plan(porta)], [30483])
        t._dead_ends.clear()
        t._dead_end(PASSAGES[2][2][0].arrival, porta, "no way")
        self.assertIsNone(t.plan(porta))

    def test_out_of_the_tower_by_the_scroll(self):
        by_the_exit = Point(17700, 113500, -11671)  # so near that the way on foot would do elsewhere
        t = self.start(by_the_exit)
        towns = t._network()
        t._network = lambda: [*towns, *PASSAGES]
        read, back = [], t.escape
        t.escape = lambda: read.append(t.session.position) or back()
        t.reach(self.GOAL)
        self.assertEqual(read[0], (by_the_exit.x, by_the_exit.y, by_the_exit.z))
        self.assertNotIn("Return to the ground", t.jumps)

    def test_the_scroll_is_read_again_after_a_blow(self):
        t = self.start(self.GATE)
        del t.escape
        attackers, reads = [1], []
        t.fighter = SimpleNamespace(attackers=lambda: attackers, outclassed=lambda: False, defend=attackers.clear)
        t.session.journal._stack[0].kind = "escape"

        def read() -> bool:
            reads.append(bool(attackers))
            attackers[:] = [1] if len(reads) == 1 else []
            return len(reads) == 2

        t._read_escape = read
        self.assertTrue(t.escape())
        self.assertEqual(reads, [False, False])


    def test_a_new_login_when_the_server_ignores_the_steps_too(self):
        t = self.start(Point(0, 0, 0))
        del t.walk
        t.nav.move_to, t.nav.interrupted = lambda *a: False, False
        t._shut_in, t.no_way = lambda: False, lambda: True
        t.session.journal = Journal(None)
        self.assertFalse(t.walk(self.GOAL))
        t._no_scroll_until, t._ignored_at = time.time() + 300, Point(10, 0, 0)
        with self.assertRaises(Frozen):
            t.walk(self.GOAL)
        t._ignored_at = Point(5000, 0, 0)  # it has walked since
        self.assertFalse(t.walk(self.GOAL))

    def test_runs_on_out_of_a_fight_without_an_end(self):
        t = self.start(Point(0, 0, 0))
        s, clock = t.session, [1000.0]
        s.char = SimpleNamespace(level=41, class_id=1, cur_hp=90, max_hp=100)
        t._fights, t._run_until = deque(maxlen=8), 0.0

        def defend(timeout):
            clock[0] += timeout

        t.fighter = SimpleNamespace(deaths=0, attackers=lambda: [1], outclassed=lambda: False, defend=defend)
        with mock.patch("l2_agent.travel.time.time", lambda: clock[0]):
            self.assertTrue(t._disturbed())
            t._deal_with_it()
            self.assertFalse(t._disturbed())  # runs on
            s.char.cur_hp = 30
            self.assertTrue(t._disturbed())  # no longer: too little HP

    def test_drowns_in_a_town(self):
        t, now = self.start(self.GATE), time.time()
        t.session.journal = SimpleNamespace(messages=[(now - n, 297, []) for n in range(9)])
        self.assertTrue(t.drowns_ashore())
        t.session.journal.messages = [(now - 30 - n, 297, []) for n in range(9)]
        self.assertFalse(t.drowns_ashore())  # out of the water since
        t = self.start(self.GOAL)
        t.session.journal = SimpleNamespace(messages=[(now - n, 297, []) for n in range(9)])
        self.assertFalse(t.drowns_ashore())  # perhaps a lake

    def test_the_whole_island(self):
        self.assertEqual(realm(Point(-118618, 224000, 0)), "island")

    def test_a_scroll_the_server_ignores_twice_is_left_alone(self):
        t = self.start(Point(-100000, 0, 0))
        reads = []
        back = t.escape
        del t.escape
        t.session.journal._stack[0].kind = "escape"
        t.fighter.attackers = lambda: []

        def read() -> bool:
            reads.append(1)
            t._ignored = True
            return False

        t._read_escape = read
        self.assertFalse(t.escape())
        self.assertEqual(len(reads), 2)
        t.escape = lambda: self.fail("not again so soon") or back()
        t.session.journal._stack[0].kind = "journey"
        self.assertFalse(t.reach(self.GOAL))


class WhereTest(unittest.TestCase):
    """Traveller.here: the ads name it, and the shops and the monsters are looked for in it."""

    def at(self, spot: Point, class_id: int = 1) -> Traveller:
        t = Traveller.__new__(Traveller)
        t.session = SimpleNamespace(position=(spot.x, spot.y, spot.z), char=SimpleNamespace(class_id=class_id, level=21))
        return t

    def test_every_market_town(self):
        for class_id in (1, 19, 35, 45, 54):  # a human, an elf, a dark elf, an orc, a dwarf
            for town, spot in MARKETS.items():
                self.assertEqual(self.at(spot, class_id).here.name, town)

    def test_no_grounds_around_giran_so_those_of_dion(self):
        t, asked = self.at(MARKETS["Giran"]), []

        def grounds(area, level, **_):
            asked.append(area.name)
            return [] if area.name == "Giran" else [{"name": "Tumran Bugbear", "level": 21, "count": 5,
                                                     "cx": 30000, "cy": 150000, "cz": -3000}]

        t.session.knowledge = SimpleNamespace(hunting_grounds=grounds)
        hunter = Hunter(t.session, t, None, None)
        hunter._way = lambda ground: 0.0
        self.assertEqual(hunter._choose_ground(21, keep=False)["name"], "Tumran Bugbear")
        self.assertEqual(asked, ["Giran", "Dion"])


if __name__ == "__main__":
    unittest.main()
