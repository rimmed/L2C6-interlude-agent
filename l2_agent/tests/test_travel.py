"""The traveller picks the spawn of an NPC it can get to, not the one nearest as the crow flies."""

import math
import random
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

from l2_agent.agent import GEODATA
from l2_agent.geomap import GeoMap
from l2_agent.hunting import Hunter
from l2_agent.journal import Journal
from l2_agent.kbservice.store import KbStore
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import Knowledge, Point
from l2_agent.market.places import FAR_MARKETS, MARKETS
from l2_agent.navigation import Navigator
from l2_agent.testing.books import books_for_module
from l2_agent.travel import PASSAGES, REFUSED_S, SCROLL_SAVES, Frozen, Hop, Traveller, realm
from l2_client import packets

HERE = Point(12504, 16367, -4584)  # the Dark Elf Village
BEHIND_MOUNTAINS = Point(42924, -41424, -2188)  # 65 000 away: too far to walk, the gatekeepers ask 36 000
OVER_A_GATEKEEPER = Point(-12345, 121695, -2984)  # 108 000 away, one teleport for 10 000
TOWN = Point(-12672, 122776, -3116)


def setUpModule():
    books_for_module()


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
    s.knowledge.harsh_ways = lambda ways, level: [False] * len(ways)  # no destination is dangerous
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


class HarshTest(unittest.TestCase):
    """2026-12-31: to the Plains of the Lizardmen 30 000 on foot from Hardin's Academy, the gatekeeper offers the place itself."""

    PLAINS, ACADEMY, GATE = Point(87252, 85514, -3056), Point(105884, 109744, -3170), Point(82992, 53171, -1492)

    def plan(self, goal, harsh, level=34):
        """``harsh``: (from, to) -> whether that way is."""
        t = traveller(100000, level)
        asked = []
        t.session.knowledge.harsh_ways = lambda ways, level: asked.append(ways) or [harsh(*w) for w in ways]
        t._network = lambda: [(30177, self.GATE, [Hop(30177, "Plains", 0, self.PLAINS), Hop(30177, "Academy", 0, self.ACADEMY)])]
        t._towns = t._network
        hops = [[h.destination for h in t.plan(goal, start=self.GATE)] for _ in range(2)]
        self.assertEqual(hops[0], hops[1])
        self.assertLessEqual(len([w for w in asked if len(w) > 1]), 2, "asked once for a goal")
        return hops[0]

    def test_the_place_itself_whatever_stands_there(self):
        for harsh in (lambda a, b: b == self.PLAINS, lambda a, b: False):
            self.assertEqual(self.plan(self.PLAINS, harsh), ["Plains"])

    def test_another_one_when_the_way_on_from_it_is_harsh(self):
        between = Point(98000, 98500, -3100)
        self.assertEqual(self.plan(between, lambda a, b: False), ["Academy"])
        self.assertEqual(self.plan(between, lambda a, b: a == self.ACADEMY and b == between), ["Plains"])
        self.assertEqual(self.plan(between, lambda a, b: a == b == self.ACADEMY, level=10), ["Plains"], "it stands at the arrival")

    def test_nobody_walks_half_the_world_for_it(self):
        near = Point(88000, 80000, -3100)
        self.assertEqual(self.plan(near, lambda a, b: a != self.ACADEMY and b == near), ["Plains"], "5500 past them, not 35 000 around")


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

    def test_a_scroll_when_it_saves_most_of_the_walk(self):
        """Night of 2027-01-01: members walked 13 000 past monsters to where a gatekeeper lets one out."""
        t, goal = self.start(self.GOAL), self.MINES
        for far, reads in ((SCROLL_SAVES + 500, 1), (SCROLL_SAVES - 500, 0)):
            read = []
            t.session.position = (goal.x, goal.y + int(far), goal.z)
            t.session.distance = Point(*t.session.position).distance
            t._towns = lambda: [(1, self.GATE, [])]
            back = t.escape
            t.escape = lambda back=back: read.append(1) or back()
            self.assertTrue(t.reach(goal))
            self.assertEqual(len(read), reads, far)

    def test_out_of_the_field_when_the_gatekeeper_leads_on(self):
        field = Point(-5000, 0, 0)
        for goal, scrolls, until, leaves, read in ((self.GOAL, 1, 0.0, True, True), (self.GOAL, 0, 0.0, True, False),
                                                   (self.GOAL, 1, time.time() + 60, True, False), (self.GOAL, 1, 0.0, False, False),
                                                   (Point(0, 98000, 0), 1, 0.0, True, False)):
            with self.subTest(goal=goal, scrolls=scrolls, leaves=leaves):
                t = self.start(field)
                self.assertEqual(t.on_foot_to(self.GOAL), self.GOAL)
                t.session.item_count, t._no_scroll_until = lambda i, n=scrolls: n, until
                t.observer = SimpleNamespace(may_leave=lambda ok=leaves: ok)
                self.assertEqual(t.read_out(goal), read)
                self.assertEqual(t.session.position == (self.GATE.x, self.GATE.y, self.GATE.z), read)
        self.assertEqual(self.start(Point(0, 95000, 0)).on_foot_to(self.GOAL), self.GATE, "to the gatekeeper first")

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

    def test_not_by_a_gatekeeper_feet_do_not_reach(self):
        """2026-12-30: to the Sea of Spores and from there, over the mountains, to the gatekeeper of the Elven Village."""
        far, goal = Point(50000, 100000, 0), Point(21000, 10000, 0)
        t = self.start(self.GATE)
        t._network = lambda: [(1, self.GATE, [Hop(1, "Shore", 10, self.SHORE), Hop(1, "Mines", 100000, Point(52000, 100000, 0))]),
                              (2, Point(30000, 20000, 0), [Hop(2, "Ruins", 10, Point(20000, 12000, 0))]),
                              (3, far, [Hop(3, "Ruins", 10, Point(20000, 12000, 0))])]
        t._towns = t._network
        shut = (self.SHORE, Point(30000, 20000, 0))
        t.nav = SimpleNamespace(geomap=object(), way=lambda a, b: None if (a, b) == shut or b == goal and a.distance(goal.x, goal.y) > 9000 else [b])
        go = {"Shore": self.SHORE, "Mines": Point(52000, 100000, 0), "Ruins": Point(20000, 12000, 0)}

        def teleport(npc_id, destination, **kw):
            t.jumps.append(destination)
            p = go[destination]
            t.session.position, t.session.distance = (p.x, p.y, p.z), p.distance
            t.session.world.teleports += 1
            return True

        t.teleport = teleport
        self.assertTrue(t.reach(goal))
        self.assertEqual(t.jumps, ["Mines", "Ruins"])

    def test_a_town_no_way_leads_on_from_is_still_changed_in(self):
        """2026-12-30: the Elven Village, looked up in vain itself, was barred as a stop to the Elven Fortress too."""
        village, fort = Point(40000, 60000, 0), Point(22000, 3000, 0)
        t = self.start(self.GATE)
        t._network = lambda: [(1, self.GATE, [Hop(1, "Village", 10, village)]), (2, village, [Hop(2, "Fortress", 10, fort)])]
        t._dead_end(village, self.GOAL, "no way")
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Village", "Fortress"])

    def test_ways_looked_up_in_vain_are_no_legs(self):
        """2026-12-30: ten dead ends before the Elven Ruins, and the journey ended after its first teleport."""
        t = self.start(self.GATE)
        shut = [Point(20000 + i, 500, 0) for i in range(14)]
        t._network = lambda: [(1, self.GATE, [*(Hop(1, f"Shut {i}", 1, p) for i, p in enumerate(shut)), Hop(1, "Mines", 5000, self.MINES)])]
        t.nav = SimpleNamespace(geomap=object(), way=lambda a, b: None if a in shut else [b])
        t._leads_on = lambda a, b, near=0.0: a not in shut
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

    def test_off_a_ledge_nothing_leads_down_from_to_the_gatekeeper(self):
        """2026-12-28: with the clan's herb ten minutes on a ledge, the gatekeeper near as the crow flies."""
        ledge = Point(self.GATE.x + 9000, self.GATE.y, 0)
        t = self.start(ledge)
        teleport, read, back = t.teleport, [], t.escape
        t.teleport = lambda *a, **kw: t.session.position[0] == self.GATE.x and teleport(*a, **kw)
        t.escape = lambda: read.append(t.session.position) or back()
        self.assertTrue(t.reach(self.GOAL))
        self.assertEqual(read[0], (ledge.x, ledge.y, ledge.z))
        t = self.start(ledge)
        t.teleport = lambda *a, **kw: False  # nor from the town: given up, no second scroll
        read.clear()
        back = t.escape
        t.escape = lambda: read.append(t.session.position) or back()
        self.assertFalse(t.reach(self.GOAL))
        self.assertEqual(len(read), 1)

    def test_unstuck_where_no_gatekeeper_is_near_and_no_scroll_is_left(self):
        t = self.start(Point(-100000, 0, 0))
        t.session.item_count = lambda i: 0
        t._unstuck, t.escape = t.escape, None
        self.assertTrue(t.reach(self.GOAL))

    def test_not_among_monsters_far_above_its_level_when_there_is_another_way(self):
        t = self.start(self.GATE)
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Shore"])
        t.session.knowledge = SimpleNamespace(harsh_ways=lambda ways, level: [a == b == self.SHORE for a, b in ways])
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

    def test_cruma_tower_is_shut_above_its_level(self):
        """2026-12-28: a healer of level 57 paid twice for the way to Mozella, who lets nobody above 55 in."""
        marsh, porta, third = Point(20000, 110000, -3400), Point(11598, 120256, -12085), Point(17000, 112000, -6600)
        t = self.start(marsh)
        t._network = lambda: PASSAGES
        for level, way in ((55, [30483]), (56, None)):
            t.session.char.level = level
            hops = t.plan(porta)
            self.assertEqual(hops and [h.npc_id for h in hops], way)
        self.assertEqual([h.npc_id for h in t.plan(marsh, start=third)], [31843, 30485, 30484], "out it comes")

    def test_a_gatekeeper_that_refused_is_not_asked_again_soon(self):
        t = self.start(self.GATE)
        del t.teleport
        t.fee, t.visit = lambda *a: 100, lambda *a, **kw: SimpleNamespace(links=[])
        t.talker = SimpleNamespace(choose=lambda dialog, *patterns: "link", follow=lambda link, **kw: None)
        t.fighter.attackers = lambda: [1]
        self.assertFalse(Traveller.teleport.__wrapped__(t, 1, "Shore"))
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Shore"], "a monster was at it")
        t.fighter.attackers = lambda: []
        self.assertFalse(Traveller.teleport.__wrapped__(t, 1, "Shore"))
        self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Mines"])
        self.assertFalse(Traveller._refused, "each character has its own")
        with mock.patch("l2_agent.travel.time.time", lambda now=time.time(): now + REFUSED_S + 1.0):
            self.assertEqual([h.destination for h in t.plan(self.GOAL)], ["Shore"])

    def test_the_marsh_over_the_tower_is_no_town(self):
        t = self.start(Point(16504, 113544, -3576))  # Lorain
        store = KbStore(KbTables.shared())
        t.session.knowledge, t.session.char.class_id = Knowledge(store=store), 16
        t._towns = store.gatekeepers
        for level in (30, 57):
            t.session.char.level = level
            self.assertEqual(t.here.name, "Dion")
            self.assertFalse(t.town.contains(*t.session.position[:2]))
            self.assertTrue(t.town.contains(17032, 146072), "the square of Dion")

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
        t.fighter = SimpleNamespace(attackers=lambda: attackers, outclassed=lambda: False, runs_on=lambda: False, defend=lambda timeout, or_run: attackers.clear())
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
        t.nav.move_to, t.nav.interrupted, t.nav.stepped = lambda *a: False, False, True
        t._shut_in, t.no_way = lambda: False, lambda *_: True
        t.session.journal = Journal(None)
        self.assertFalse(t.walk(self.GOAL))
        t._no_scroll_until, t._ignored_at = time.time() + 300, Point(10, 0, 0)
        with self.assertRaises(Frozen):
            t.walk(self.GOAL)
        t.nav.stepped = False  # no way on the map: the server was not asked for a step
        self.assertFalse(t.walk(self.GOAL))
        t.nav.stepped, t._ignored_at = True, Point(5000, 0, 0)  # it has walked since
        self.assertFalse(t.walk(self.GOAL))

    def test_runs_on_out_of_a_fight_without_an_end(self):
        t = self.start(Point(0, 0, 0))
        s, clock = t.session, [1000.0]
        s.char = SimpleNamespace(level=41, class_id=1, cur_hp=90, max_hp=100)
        t._fights, t._run_until = deque(maxlen=8), 0.0

        def defend(timeout, or_run):
            clock[0] += timeout

        t.fighter = SimpleNamespace(deaths=0, attackers=lambda: [1], outclassed=lambda: False, runs_on=lambda: False, defend=defend)
        with mock.patch("l2_agent.travel.time.time", lambda: clock[0]):
            self.assertTrue(t._disturbed())
            t._deal_with_it()
            self.assertFalse(t._disturbed())  # runs on
            s.char.cur_hp = 30
            self.assertTrue(t._disturbed())  # no longer: too little HP

    def test_a_strong_one_joins_the_fight_with_a_weak_one(self):
        """2027-01-01: a healer alone had stopped for a weak monster; a strong one came, and it stood there until it was dead."""
        t, strong, fights = self.start(Point(0, 0, 0)), [], []
        t.session.char = SimpleNamespace(level=39, class_id=15, cur_hp=90, max_hp=100)
        t._fights = deque(maxlen=8)

        def defend(timeout, or_run):
            fights.append(or_run)
            strong.append(1)

        t.fighter = SimpleNamespace(deaths=0, attackers=lambda: [1], runs_on=lambda: bool(strong), defend=defend)
        t._deal_with_it()
        t._deal_with_it()
        self.assertEqual(fights, [True], "the walk goes on then")

    def test_no_scroll_to_the_end_for_one_that_would_be_dead_before(self):
        t, now, left = self.start(Point(0, 0, 0)), [1000.0], []
        s = t.session
        t.nav, t.observer = SimpleNamespace(stand_up=lambda: None), None
        s.items_of, s.send, s.cast_broken_at = lambda _i: [{"object_id": 1}], lambda _p: None, 0.0
        s.world = SimpleNamespace(teleports=0, dead=False, events=SimpleNamespace(deaths=0), cast_until=0.0)
        t.fighter = SimpleNamespace(attackers=lambda: [1])

        def read(blow: float) -> float:
            """Its HP when it gives the scroll up, or at the end of the cast."""
            s.char, s.world.cast_until = SimpleNamespace(cur_hp=1000.0), now[0] + 21.0

            def wait_until(cond, seconds):
                end = now[0] + seconds
                while not cond() and now[0] < end and s.char.cur_hp > 0:
                    now[0] += 0.5
                    s.char.cur_hp -= blow / 2
                left.append(s.char.cur_hp)

            s.wait_until, s.idle = wait_until, lambda _s: None
            with mock.patch("l2_agent.travel.time.time", lambda: now[0]):
                t._read_escape()
            return left[-1]

        self.assertGreater(read(100.0), 700)
        self.assertLess(read(10.0), 800, "it lives through this: read on")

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
                t = self.at(spot, class_id)
                t.session.char.level = 75 if town in FAR_MARKETS else 21
                self.assertEqual(t.here.name, town)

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

    def test_level_15_in_giran_and_dion_goes_to_gludio(self):
        """2026-12-26: at 15-17 there is nothing around Dion and Giran, and they stood in town all evening."""
        for town in ("Giran", "Dion"):
            for level in (15, 16, 17):
                t = self.at(MARKETS[town])
                t.session.char.level = level
                t.session.knowledge = SimpleNamespace(hunting_grounds=lambda area, *_, **__: [] if area.name in ("Giran", "Dion") else [
                    {"name": area.name, "level": 15, "count": 5, "cx": -14000, "cy": 123000, "cz": -3000}])
                hunter = Hunter(t.session, t, None, None)
                hunter._way = lambda ground: 0.0
                self.assertEqual(hunter._choose_ground(level, keep=False)["name"], "Gludio")


@unittest.skipUnless(GEODATA.exists(), "no geodata here")
class CounterTest(unittest.TestCase):
    """Behind the counter of Giran's armour shop the ground lets nobody out: 12 of 100 read a Scroll of Escape there."""

    PETA, SQUARE = Point(79711, 150788, -3520), Point(80520, 147976, -3504)

    def test_talks_over_the_counter(self):
        geomap, walks = GeoMap(), []
        route = geomap.find_path(self.SQUARE, self.PETA)
        self.assertIsNone(geomap.find_path(route[-1], self.SQUARE), "the trap")
        t = Traveller.__new__(Traveller)
        t.session = SimpleNamespace(position=(self.SQUARE.x, self.SQUARE.y, self.SQUARE.z))
        t.nav, t.rng = SimpleNamespace(geomap=geomap), random.Random(1)
        t.walk = lambda goal, arrive, timeout: walks.append((goal, arrive))
        t._walk_up_to(SimpleNamespace(x=self.PETA.x, y=self.PETA.y, z=self.PETA.z))
        (goal, arrive), = walks
        self.assertLessEqual(goal.distance(self.PETA.x, self.PETA.y) + arrive, 250)
        self.assertIsNotNone(GeoMap().find_path(goal, self.SQUARE))


class EscapeTest(unittest.TestCase):
    """Traveller.escape: how long it stands there."""

    def escape(self, happens, sitting=False):
        now = [1000.0]
        world = SimpleNamespace(dead=False, teleports=0, cast_until=0.0, sitting=sitting, events=SimpleNamespace(deaths=0))
        self.sent = []
        s = SimpleNamespace(world=world, cast_broken_at=0.0, items_of=lambda _i: [{"object_id": 1}], send=self.sent.append,
                            journal=mock.MagicMock())

        def wait_until(done, seconds):
            until = now[0] + seconds
            while not done() and now[0] < until:
                now[0] += 0.1
                happens(s, now[0] - 1000.0, now[0])

        s.wait_until, s.idle = wait_until, lambda seconds: None
        t = Traveller.__new__(Traveller)
        t.session, t.observer, t.nav, s.position = s, None, Navigator(s), (0, 0, 0)
        t.fighter = SimpleNamespace(attackers=list)
        with mock.patch("l2_agent.travel.time.time", lambda: now[0]):
            return Traveller.escape.__wrapped__(t), now[0] - 1000.0

    @staticmethod
    def cast(s, at, now):
        if 0.3 < at < 0.5:
            s.world.cast_until = now + 20.0

    def test_arrives(self):
        def happens(s, at, now):
            self.cast(s, at, now)
            if at > 20 and not s.world.teleports:
                s.cast_broken_at, s.world.teleports = now, 1

        ok, took = self.escape(happens)
        self.assertTrue(ok)
        self.assertLess(took, 21)

    def test_stands_up_first(self):
        """2026-12-27: the server refuses the scroll of one that sits; it sat on for sixteen minutes."""
        def happens(s, at, now):
            s.world.sitting = s.world.sitting and len(self.sent) < 1
            if len(self.sent) > 1:
                s.world.teleports = 1

        self.assertTrue(self.escape(happens, sitting=True)[0])
        self.assertEqual(self.sent, [packets.build_request_action_use(0), packets.build_use_item(1)])

    def test_broken_by_a_blow(self):
        def happens(s, at, now):
            self.cast(s, at, now)
            if 5 < at < 5.15:
                s.cast_broken_at = now

        ok, took = self.escape(happens)
        self.assertFalse(ok)
        self.assertLess(took, 7)

    def test_never_begins(self):
        """Asked twice, then the scroll is left alone for a while."""
        ok, took = self.escape(lambda *_: None)
        self.assertFalse(ok)
        self.assertLess(took, 10)


class BlindWalkTest(unittest.TestCase):
    """2026-12-27: over a minute of detours on the way to a spot inside a wall."""

    def test_given_up_soon(self):
        now = [1000.0]
        world = SimpleNamespace(sitting=False, dead=False, teleports=0)
        s = SimpleNamespace(world=world, position=(0, 0, 0), stance_at=0.0, motion=None, send=lambda _p: None, tracker=None,
                            pump=lambda step: now.__setitem__(0, now[0] + step), distance=lambda x, y: math.hypot(x, y),
                            wait_until=lambda *_: None)
        nav = Navigator(s)
        nav.geomap = SimpleNamespace(find_path=lambda *_: None)
        nav._route = lambda _target: None
        asked = []
        with mock.patch("l2_agent.navigation.time.time", lambda: now[0]):
            self.assertFalse(nav.move_to(Point(500, 0, 0), interrupt=lambda: asked.append(1)))
        self.assertLess(now[0] - 1000.0, 20.0)
        self.assertGreater(len(asked), 50, "who walks is asked all the time")


class GoHomeTest(unittest.TestCase):
    """Traveller.go_home: a scroll, else the way on foot, else /unstuck."""

    def go(self, scrolls=0, way=True, escapes=True):
        done = []
        s = SimpleNamespace(position=(0, 0, 0), items_of=lambda _i: [{}] * scrolls, world=SimpleNamespace(dead=False))
        t = Traveller.__new__(Traveller)
        t.session = s
        t.town_gate = lambda: TOWN
        t.escape = lambda: done.append("scroll") or escapes
        t.plan = lambda _goal: [] if way else None
        t.reach = lambda goal, arrive: done.append("walk") or goal == TOWN
        t._unstuck = lambda: done.append("unstuck") or True
        with mock.patch.object(Traveller, "here", None), \
                mock.patch.object(Traveller, "town", SimpleNamespace(contains=lambda *_a: False)):
            self.assertTrue(t.go_home())
        return done

    def test_ways(self):
        self.assertEqual(self.go(scrolls=1), ["scroll"])
        self.assertEqual(self.go(scrolls=1, escapes=False), ["scroll", "walk"])
        self.assertEqual(self.go(), ["walk"])
        self.assertEqual(self.go(way=False), ["unstuck"], "ptlr401: 67 000 from Gludin")


class StanceTest(unittest.TestCase):
    """The server walks nobody until 2.5 s after the character began to stand up: 142 times "Stuck" right after the login."""

    def navigator(self, sitting: bool, stance_ago: float):
        now, sent = [1000.0], []
        world = SimpleNamespace(sitting=sitting, dead=False, teleports=0)
        s = SimpleNamespace(world=world, position=(0, 0, 0), stance_at=now[0] - stance_ago)

        def send(packet):
            sent.append((now[0], packet))
            if packet == "stand" and now[0] - s.stance_at >= 2.5:
                world.sitting, s.stance_at = False, now[0]

        def wait_until(done, seconds):
            until = now[0] + seconds
            while not done() and now[0] < until:
                now[0] += 0.1

        s.send, s.wait_until = send, wait_until
        nav = Navigator(s)
        with mock.patch("l2_agent.navigation.time.time", lambda: now[0]), \
                mock.patch("l2_agent.navigation.packets.build_request_action_use", lambda *a: "stand"), \
                mock.patch("l2_agent.navigation.packets.build_move_to_location", lambda *a: "move"):
            nav._send_leg(Point(500, 0, 0))
        return sent, s

    def test_just_sat_down(self):
        sent, s = self.navigator(sitting=True, stance_ago=0.5)
        self.assertEqual([p for _, p in sent], ["stand", "move"])
        self.assertFalse(s.world.sitting)
        self.assertGreaterEqual(sent[1][0] - s.stance_at, 2.5)

    def test_standing_goes_at_once(self):
        sent, _ = self.navigator(sitting=False, stance_ago=60.0)
        self.assertEqual(sent, [(1000.0, "move")])


if __name__ == "__main__":
    unittest.main()
