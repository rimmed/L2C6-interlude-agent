"""
What the run of 100 agents for ten hours (2026-12-25/26) showed: places that kill are left alone, a small party keeps out
of the crowded ones, the leader does not call for ever, one deal at a time, talks end without «сек, афк».

Run from ``l2_agent/``: ``python -m unittest tests.test_deadly``.
"""

import math
import random
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import pandas as pd

from l2_actor.world import WorldState
from l2_client.packets import GameServerPacket
from l2_agent.combat import Fighter, HuntResult
from l2_agent.deadly import DEATHS, DEATHS_S, GROWN, HUMBLE_S, LAST_S, WEAKEST, DeadlyPlaces
from l2_agent.hunting import Hunter
from l2_agent.density import spots_for
from l2_agent.kbservice.places import _apart, hunting_places
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import NO_WAY
from l2_agent.knowledge import Point
from l2_agent.market.deal import DealResult
from l2_agent.mind.directives import Directive
from l2_agent.mind.mind import CLOSES, GOODBYES, STAND_IN_S, Mind
from l2_agent.quests import QuestRunner
from l2_agent.society.ads import GATHERS, Ad
from l2_agent.society.party_finder import CALLS, GATHERING, PLAYING, PartyFinder, Say
from l2_agent.society.party_life import PARTY_DEATHS, PartyLife
from l2_agent.society.style import ukrainian


def deadly(x, y, times=DEATHS, level=25, at=None):
    out = DeadlyPlaces()
    for _ in range(times):
        out.died(x, y, level, time.time() if at is None else at)
    return out


class DeathTest(unittest.TestCase):
    """A death is told once, also when it leaves the game dead and comes back so (run of 2027-01-01)."""

    def die(self, hp):
        world = WorldState(None, None)
        user = {"object_id": 7, "x": 0, "y": 0, "z": 0, "cur_hp": hp, "max_hp": 100}
        with mock.patch("l2_actor.world.packets.parse_user_info", return_value=user), \
                mock.patch("l2_actor.world.packets.parse_die", return_value={"object_id": 7}):
            for pid in (GameServerPacket.USER_INFO, GameServerPacket.DIE):
                world._handle(bytes((pid,)), 100.0)
        told = []
        fighter = Fighter.__new__(Fighter)
        fighter.session = SimpleNamespace(world=world, position=(0, 0, 0), char=SimpleNamespace(level=20), player_info={},
                                          journal=SimpleNamespace(killer=lambda now: "", write=told.append), raise_due=1.0)
        fighter._death_at, fighter.deaths, fighter.did, fighter.deadly = 0.0, 0, [], DeadlyPlaces()
        fighter.attackers, fighter._raise_wait = lambda now: [], lambda: 0.0
        fighter._on_dead(100.0)
        fighter._on_dead(101.0)
        self.assertTrue(world.dead)
        return fighter.deaths, len(told)

    def test_once(self):
        self.assertEqual(self.die(80), (1, 1))

    def test_not_again_at_the_login(self):
        self.assertEqual(self.die(0), (0, 0))


class DeadlyTest(unittest.TestCase):
    """The character's memory of its deaths."""

    def test_two_deaths_near_by_and_not_for_ever(self):
        self.assertFalse(deadly(0, 0, DEATHS - 1, at=0.0).avoids(0, 0, 25, 10.0))
        places = deadly(0, 0, at=0.0)
        self.assertTrue(places.avoids(1500, 0, 25, 10.0))
        self.assertFalse(places.avoids(9000, 0, 25, 10.0))
        self.assertFalse(places.avoids(0, 0, 25 + GROWN, 10.0), "it has grown")
        self.assertFalse(places.avoids(0, 0, 25, DEATHS_S + 1.0))

    def test_alone_not_back_to_the_last_death(self):
        places = deadly(0, 0, 1, at=0.0)
        self.assertTrue(places.avoids(1500, 0, 25, 60.0, alone=True))
        self.assertFalse(places.avoids(1500, 0, 25, 60.0), "a party may")
        self.assertFalse(places.avoids(1500, 0, 25, LAST_S + 1.0, alone=True), "later it may try again")

    def test_all_around_has_killed_it(self):
        """2026-12-26: with every ground near by deadly, the shaman drew one of them by lot."""
        hunter = self.hunter(DeadlyPlaces())
        near, far = ({"name": n, "level": 25, "count": 5, "cx": x, "cy": 0, "cz": 0} for n, x in (("Near", 4000), ("Far", 90000)))
        here = hunter.traveller.here
        hunter.session.knowledge.hunting_grounds = lambda area, *a, **k: [near] if area is here else [far]
        hunter._deadly[Point(0, 0, 0)] = time.time()
        self.assertEqual({hunter._choose_ground(25.0, False)["name"] for _ in range(10)}, {"Far"})
        hunter._deadly[Point(0, 0, 0)] = time.time() - DEATHS_S
        self.assertEqual(hunter._choose_ground(25.0, False)["name"], "Near")

    def test_deaths_at_many_places(self):
        """2026-12-27: a warlock of level 67 died five times in half an hour, each time thousands away from the last one."""
        places = DeadlyPlaces()
        places.died(107346, -996, 67, 0.0, alone=True, by=(64, 62, 60))
        self.assertIsNone(places.ceiling(67, 10.0), "one is bad luck")
        places.died(186417, 22613, 67, 155.0, alone=True, by=(61, 61, 62))
        self.assertEqual(places.ceiling(67, 160.0), 59)
        places.died(174196, -8764, 67, 900.0, alone=True, by=(72, 70))
        self.assertEqual(places.ceiling(67, 901.0), 58)
        self.assertIsNone(places.ceiling(67 + GROWN, 901.0), "it has grown")
        places.proved()
        places.proved()
        self.assertIsNone(places.ceiling(67, 902.0), "it goes well again")
        for alone, now in ((False, 10.0), (True, HUMBLE_S + 1.0)):
            places = DeadlyPlaces()
            for x in (0, 90000):
                places.died(x, 0, 67, 0.0, alone=alone, by=(62,))
            self.assertIsNone(places.ceiling(67, now))

    def test_newbies_keep_the_weakest_monsters(self):
        """2026-12-29: at level 5 the limit fell to 0 and less, there was no ground and they stood for an hour."""
        for level, deaths in ((3, 3), (5, 2), (5, 8), (6, 4)):
            places = DeadlyPlaces()
            for n in range(deaths):
                places.died(9000 * n, 0, level, 0.0, alone=True, by=(level,))
            self.assertEqual(places.ceiling(level, 1.0), WEAKEST, (level, deaths))
        places = DeadlyPlaces()
        for x in (-90000, -50000, -10000):
            places.died(x, 0, 5, time.time(), alone=True, by=(3,))
        hunter, asked = self.hunter(places), []
        hunter.session.char.level = 5
        hunter.session.knowledge.hunting_grounds = lambda area, level, below, above, **k: asked.append((level - below, level + above)) or []
        hunter._elsewhere = lambda: []
        hunter._choose_ground(5.0, False)
        self.assertTrue(asked)
        self.assertTrue(all(low <= 1 and high == WEAKEST for low, high in asked), asked)

    def test_easier_monsters_here_where_no_way_leads_on(self):
        """Too poor for the gatekeeper: what gives a little adena where it stands, before the ground it cannot get to."""
        hunter = self.hunter(DeadlyPlaces())
        hunter._elsewhere = lambda: []
        far, easy = ({"name": n, "level": lv, "count": 5, "cx": x, "cy": 0, "cz": 0} for n, lv, x in (("Far", 25, 50000), ("Easy", 12, 4000)))
        hunter.session.knowledge.hunting_grounds = lambda area, level, below, above, **k: [
            g for g in (far, easy) if level - below <= g["level"] <= level + above]
        self.assertEqual(hunter._choose_ground(24.0, False)["name"], "Far")
        hunter.ground = None
        hunter._unreachable.add(Point(50000, 0, 0))
        self.assertEqual(hunter._choose_ground(24.0, False)["name"], "Easy")

    def test_weaker_monsters_after_them(self):
        places = DeadlyPlaces()
        for x in (-90000, -50000):
            places.died(x, 0, 25, time.time(), alone=True, by=(25,))
        hunter, asked = self.hunter(places), []
        hunter.session.knowledge.hunting_grounds = lambda area, level, below, above, **k: asked.append((below, above)) or []
        hunter._elsewhere = lambda: []
        hunter._choose_ground(24.0, False)
        self.assertEqual(asked, [(7, -3), (20, -8)], "then those weaker yet")
        q = QuestRunner.__new__(QuestRunner)
        q.session, q.hunter, q.area, q._unreachable = hunter.session, hunter, None, set()
        k = hunter.session.knowledge
        k.npc, k.spawns_of = lambda m: {"level": m}, lambda ids: [{"cx": 9000 * m, "cy": 0, "cz": 0, "count": 1} for m in ids]
        facts = SimpleNamespace(kill_npcs=[20, 24])
        self.assertEqual([p.x for p, _ in q._spawns(facts)], [180000], "the quest's weaker ones")
        hunter.session.party = SimpleNamespace(members={7: {}})
        self.assertEqual(len(q._spawns(facts)), 2, "with a party it is another matter")

    def test_the_way_to_the_ground_ends_when_a_party_calls(self):
        """2026-12-27: one joined a party on its way to a ground and walked on for twelve minutes; the leader waited five."""
        hunter, called = self.hunter(DeadlyPlaces()), []
        hunter.fighter.deaths = 0
        hunter.session.distance = lambda x, y: 9000.0
        hunter.traveller.held_back = False

        def reach(home, arrive, interrupt=None):
            called.append(True)
            return not interrupt()
        hunter.traveller.reach = reach
        result = hunter.hunt_ground(24.0, False, until=lambda: bool(called), timeout=60.0)
        self.assertEqual((result.reason, result.kills), ("done", 0))
        self.assertEqual(hunter._unreachable, set(), "nothing is wrong with the ground")

    def hunter(self, places):
        grounds = [{"name": n, "level": 25, "count": 5, "cx": x, "cy": 0, "cz": 0} for n, x in (("Bad", 0), ("Good", 50000))]
        s = SimpleNamespace(char=SimpleNamespace(level=25, class_id=1), position=(0, 0, 0), adena=0, knowledge=SimpleNamespace(
            hunting_grounds=lambda *a, **k: grounds, spawn_points=lambda m: [Point(0, 0, 0), Point(50000, 0, 0)],
            dangerous_at=lambda points, level: [False] * len(points)))
        s.distance = lambda x, y: Point(0, 0, 0).distance(x, y)
        t = SimpleNamespace(here=SimpleNamespace(contains=lambda x, y: True), plan=lambda *a, **k: [], plan_from_town=lambda *a, **k: [])
        return Hunter(s, t, SimpleNamespace(deadly=places), None)

    def test_hunting_alone_goes_elsewhere(self):
        hunter = self.hunter(deadly(0, 0))
        hunter.ground = {"name": "Bad", "level": 25, "cx": 0, "cy": 0}
        for keep in (True, False):
            self.assertEqual({hunter._choose_ground(25.0, keep)["name"] for _ in range(10)}, {"Good"})
        self.assertEqual({hunter._monster_spot([1]).x for _ in range(10)}, {50000})

    def test_back_to_the_only_place_when_a_quest_must_have_them(self):
        hunter = self.hunter(None)
        hunter.avoids = lambda x, y: True
        self.assertIsNone(hunter._monster_spot([1]))
        hunter.must = True
        self.assertIsNotNone(hunter._monster_spot([1]))

    def test_a_quest_moves_on_to_another_spawn(self):
        """RedRider and linvo went back to the same quest monsters all night."""
        places = DeadlyPlaces()
        hunter = self.hunter(places)
        homes = []

        def hunt(home, **k):
            homes.append(home.x)
            if home.x == 0:
                for _ in range(min(k["max_deaths"], DEATHS)):
                    places.died(0, 0, 25, time.time())
                return HuntResult(deaths=DEATHS, reason="deaths")
            return HuntResult(kills=3, reason="done")

        hunter.hunt = hunt
        runner = QuestRunner.__new__(QuestRunner)
        runner.session, runner.hunter, runner.area, runner._unreachable = hunter.session, hunter, None, set()
        runner.session.players_near = lambda *a: 0
        runner.session.world = SimpleNamespace(dead=False)
        runner.session.knowledge.npc = lambda m: {"level": 25}
        runner.session.knowledge.spawns_of = lambda ids: [{"cx": x, "cy": 0, "cz": 0, "count": 3} for x in (0, 50000)]
        runner.traveller = SimpleNamespace(reach=lambda *a, **k: True)
        facts = SimpleNamespace(name="Q", kill_npcs=[1])
        runner._draw_spot = lambda spots: min((p for p, _ in spots), key=lambda p: p.x)
        done = []
        runner.session.world.dead, back = True, []
        hunter.fighter.revive, hunter.fighter.recover = lambda: back.append(1), lambda: None
        result = runner.hunt_spread(facts, until=lambda: bool(done) or 50000 in homes, timeout=600.0)
        self.assertEqual((homes, result.reason), ([0, 50000], "done"))
        self.assertEqual(back, [1], "from the town, not from the ground it lies on")
        self.assertEqual([p.x for p, _ in runner._spawns(facts)], [50000])
        # a hunt the clan waits for: stronger monsters too, and the deaths of late say nothing. 2026-12-28 a member of level
        # 55 stood in town for a herb of level 54 shamans
        runner.levels, hunter.must, seen = 2, False, []
        runner._hunt_spread = lambda *a: seen.append((runner.levels, hunter.must))
        runner.hunt_spread(facts, until=lambda: False, timeout=1.0, levels=6)
        self.assertEqual((seen, runner.levels, hunter.must), ([(6, True)], 2, False))


def finder(**status):
    persona = SimpleNamespace(teamplay=0.9, social=0.5, extraversion=0.5, agreeableness=0.5, openness=0.5)
    f = PartyFinder(persona, random.Random(3))
    f.told({"name": "Me", "level": 28, "class_id": 4, "time": 0.0, "party": [], "places": [],
            "directives": [{"id": "x", "kind": "lead", "args": {}}], **status}, "tank")
    return f


class PlaceTest(unittest.TestCase):
    """Where a party goes."""

    def test_the_crowd_is_what_lives_around_the_spot(self):
        npcs = pd.DataFrame([{"id": i, "type": "Monster", "level": lv} for i, lv in ((1, 28), (2, 15), (3, 33))])
        near = [(1, 0, 0), (1, 900, 0), (3, 0, 900), (2, 100, 0), (1, 100, 900), (1, 5000, 0)]
        spawns = pd.DataFrame([{"npc_id": n, "cx": x, "cy": 0, "cz": z if n != 3 else 0, "count": 4, "spawn_name": "18_23"}
                               for n, x, z in near])
        tables = SimpleNamespace(npcs=npcs, spawns=spawns, dangerous=lambda *a: False, fierce_at=lambda p, lv: [0] * len(p), tough_at=lambda p, lv: [1.0] * len(p),
                                 fierce_along=lambda a, b, lv: 7,
                                 packs_at=lambda p, lv: [1] * len(p), pack_along=lambda a, b, lv: 4, teleports=pd.DataFrame(
            [{"name": "Temple", "type": "NORMAL", "x": 0, "y": 0, "z": 0}]))
        levels = spawns["npc_id"].map(npcs.set_index("id")["level"])
        arrays = SimpleNamespace(_tough_arrays=(*(spawns[c].to_numpy(float) for c in ("cx", "cy", "cz")), levels.to_numpy(),
                                                spawns["count"].to_numpy(float), None))
        tables.monsters_near = lambda *a: KbTables.monsters_near(arrays, *a)
        place, = hunting_places(tables, 28)
        self.assertEqual(place["fierce"], 7, "the way there counts")
        self.assertEqual((place["pack"], place["way_pack"]), (4, 4))
        self.assertEqual((place["count"], place["crowd"]), (16, 12), "not the weak, those a floor lower or far away")

    def test_spawns_without_a_name_count_where_few_have_one(self):
        """2026-12-27: Hot Springs and Varka were left out: at level 78 there was no place at all."""
        npcs = pd.DataFrame([{"id": 1, "type": "Monster", "level": 76}])
        teleports = pd.DataFrame([{"name": n, "type": "NORMAL", "x": x, "y": 0, "z": 0}
                                  for x, n in enumerate(("Springs", "Tower", "Woods", "Fields", "Hills"))])
        teleports["x"] *= 50_000
        rows = [("Springs", 0, None), ("Tower", 6000, None), ("Woods", 0, "18_23")]

        def places(rows):
            at = dict(zip(teleports["name"], teleports["x"]))
            spawns = pd.DataFrame([{"npc_id": 1, "cx": at[n], "cy": 0, "cz": z, "count": 20, "spawn_name": name}
                                   for n, z, name in rows])
            tables = SimpleNamespace(npcs=npcs, spawns=spawns, teleports=teleports, dangerous=lambda *a: False,
                                     fierce_at=lambda p, lv: [0] * len(p), tough_at=lambda p, lv: [1.0] * len(p), fierce_along=lambda a, b, lv: 0,
                                     packs_at=lambda p, lv: [1] * len(p), pack_along=lambda a, b, lv: 1,
                                     monsters_near=lambda *a: 5)
            return {p["place"] for p in hunting_places(tables, 77)}

        self.assertEqual(places(rows), {"Springs", "Woods"}, "not what lives high over the exit")
        named = [(n, 0, "18_23") for n in ("Woods", "Fields", "Hills")]
        self.assertEqual(places(rows[:1] + named), {"Woods", "Fields", "Hills"}, "enough with a name")

    def test_a_small_party_keeps_out_of_the_crowd(self):
        places = [{"place": "Crowded", "count": 900, "distance": 0, "crowd": 15}, {"place": "Loose", "count": 20, "distance": 0, "crowd": 5}]
        f = finder(places=places)
        for size, party in ((3, []), (5, []), (3, [{"name": n} for n in "ABCDEFGH"])):
            f.size = size
            f._status["party"] = party
            chosen = {f._choose_place(1000.0) for _ in range(30)}
            self.assertEqual("Crowded" in chosen, len(party) == 8, (size, party))

    def test_not_where_it_died(self):
        places = [{"place": "Bad", "count": 900, "distance": 0, "deadly": True}, {"place": "Good", "count": 20, "distance": 0}]
        f = finder(places=places)
        self.assertEqual({f._choose_place(1000.0) for _ in range(30)}, {"Good"})
        for place in ("Bad", "Good"):
            f.ads.heard(Ad(place + "Lead", GATHERS, 990.0, low=23, high=33, wanted={"tank"}, place=place))
        self.assertEqual([ad.author for ad in f._fitting(1000.0)], ["GoodLead"])

    def test_who_leaves_for_its_deaths_does_not_come_back(self):
        f = finder(party=[{"name": "Lead", "leader": True, "distance": 100}], party_leader="Lead", places=[{"place": "Bad", "count": 9}])
        f._status["time"] = 1000.0
        f.step(1000.0)
        f.state, f.place = PLAYING, "Bad"
        for i in range(5):
            f.life.died(1000.0 + i)
        f._status["time"] = 1010.0
        f.step(1010.0)
        self.assertEqual(f._choose_place(1011.0), "")

    def test_the_members_deaths_count_for_the_leader(self):
        life = PartyLife(SimpleNamespace(teamplay=0.5), random.Random(1))
        life.begin(0.0)
        for i in range(PARTY_DEATHS):
            self.assertFalse(life.too_hard(i * 10.0))
            life.sees([{"name": "A", "hp": 0}, {"name": "B", "hp": 50}], i * 10.0)
            life.sees([{"name": "A", "hp": 0}, {"name": "B", "hp": 50}], i * 10.0 + 1)  # still lies there
            life.sees([{"name": "A", "hp": 70}, {"name": "B", "hp": 50}], i * 10.0 + 5)
        self.assertTrue(life.too_hard(60.0))


class CallTest(unittest.TestCase):
    """«погнали в ...»: Eltida said it 260 times in the night, standing where it had gone to."""

    def play(self, seconds, **status):
        f = finder(party=[{"name": "Heal", "class_id": 15, "level": 28, "distance": 100}], party_leader="me", **status)
        f._status["time"] = 1000.0
        f.step(1000.0)
        f.state, f.place, f.size, f.trip, f._seen = PLAYING, "Fortress", 2, None, {"Heal"}
        lines, now = [], 1000.0
        for _ in range(seconds):
            now += 1.0
            f._status["time"] = now
            for o in f.step(now):
                if isinstance(o, Say):
                    lines.append(o.text)
                elif o["kind"] in ("prepare", "travel"):
                    f.event({"kind": "directive_done", "id": o["id"], "note": ""}, now)
        return f, lines

    places = [{"place": "Fortress", "count": 50, "distance": 14000}, {"place": "Hill", "count": 50, "distance": 20000}]

    def test_the_place_is_the_one_it_went_to(self):
        _, lines = self.play(600, places=self.places, went={"place": "Fortress", "distance": 400})
        self.assertEqual(lines, [])

    def test_a_place_it_never_gets_to_is_given_up(self):
        f, lines = self.play(3600, places=self.places[:1])
        self.assertLessEqual(len(lines), 21)
        f, lines = self.play(900, places=self.places)
        self.assertEqual(sum("Fortress" in line for line in lines), CALLS)
        self.assertEqual(f.place, "Hill")

    def test_the_mind_shows_where_it_went(self):
        m = Mind.__new__(Mind)
        at = {25: 0, 27: 14000, 23: 50000}
        m.session = SimpleNamespace(char=SimpleNamespace(level=27), position=(0, 0, 0), party=None, knowledge=SimpleNamespace(
            hunting_places=lambda level: [{"place": "Fortress", "x": at[level], "y": 0, "z": 0, "count": 50, "crowd": 4}]
            if level in at else []))
        m.character = SimpleNamespace(traveller=SimpleNamespace(reach=lambda *a, **k: True),
                                      fighter=SimpleNamespace(deadly=deadly(14000, 0, level=27)))
        m._places_of = (0, [])
        self.assertIsNone(m._went_to())
        self.assertTrue(m._travel("Fortress", 25)[0])
        self.assertEqual(m._went_to(), {"place": "Fortress", "distance": 0})
        m._ways = {}
        seen = {"place": "Fortress", "count": 50, "crowd": 4, "fierce": 0, "way": 0, "pack": 0, "tough": 0}
        self.assertEqual(m._places(), [{**seen, "under": 0, "distance": 14000, "deadly": True},
                                       {**seen, "under": 4, "distance": 50000}])


class GroundOfTheLeaderTest(unittest.TestCase):
    """2026-12-30: each went to the ground of the place for its own level, up to 20000 from the leader."""

    def mind(self, at, town=False, way=True):
        place = {"place": "Fortress", "count": 50, "crowd": 4, "exit": [0, 0, 0], "x": 9000, "y": 0, "z": 0}
        m = Mind.__new__(Mind)
        m.session = SimpleNamespace(char=SimpleNamespace(level=25), position=(-9000, 0, 0), players={}, player_info={},
                                    distance=lambda x, y: math.hypot(-9000 - x, y), own_windows=set(), knowledge=SimpleNamespace(hunting_places=lambda level: [place]),
                                    party=SimpleNamespace(members={7: {"name": "Lead", "pos": at}}))
        geomap = SimpleNamespace(find_path=lambda a, b: [b] if way or b.x == 9000 else None)
        self.went = []
        m.character = SimpleNamespace(traveller=SimpleNamespace(
            nav=SimpleNamespace(geomap=geomap), in_a_town=lambda x, y: town, on_foot_to=lambda goal: None,
            reach=lambda spot, **k: self.went.append((spot.x, spot.y)) or True), fighter=SimpleNamespace(nav=None))
        m._places_of, m._ways = (0, []), {}
        return m

    def test_it_goes_where_the_leader_hunts(self):
        for at, more, goal in (((15000, 6000, 0), {}, (15000, 6000)), ((15000, 6000, 0), {"town": True}, (9000, 0)),
                               ((15000, 6000, 0), {"way": False}, (9000, 0)), ((40000, 0, 0), {}, (9000, 0)),
                               ((300, 0, 0), {}, (9000, 0)), (None, {}, (9000, 0))):
            with self.subTest(at=at, **more):
                m = self.mind(at, **more)
                self.assertTrue(m._travel("Fortress", 25, "Lead")[0])
                self.assertEqual(self.went, [goal])
                self.assertEqual(m._went[1:], goal)

    def test_beside_the_leader_it_walks_behind_that_one(self):
        m = self.mind((-8800, 0, 0))
        self.assertEqual(m._travel("Fortress", 25, "Lead"), (True, "goes along with Lead"))
        self.assertEqual(self.went, [])


class SpotsTest(unittest.TestCase):
    """2026-12-30: every party of a level went to the one spot of a place."""

    def test_the_service_gives_spots_apart_from_each_other(self):
        first, *looked = [{"x": x, "y": 0, "n": i} for i, x in enumerate((0, 1000, 3000, 4000, 6000, 9000, 12000, 15000, 18000))]
        self.assertEqual([p["x"] for p in _apart(first, [first, *looked])], [3000, 6000, 9000, 12000, 15000])

    def test_each_party_has_its_own_favourite_and_its_members_know_it(self):
        place = {"place": "Fortress", "x": 0, "y": 0, "crowd": 4,
                 "spots": [{"x": 3000, "y": 0, "crowd": 4}, {"x": 6000, "y": 0, "crowd": 4}, {"x": 9000, "y": 0, "crowd": 90}]}
        first = [spots_for(place, 4, 25, f"Lead{i}")[0]["x"] for i in range(60)]
        self.assertEqual(set(first), {0, 3000, 6000}, "not into the crowd")
        self.assertEqual(first, [spots_for(place, 4, 25, f"lead{i}")[0]["x"] for i in range(60)])

    def mind(self):
        spot = {"y": 0, "z": 0, "crowd": 1, "fierce": 0, "way": 0}
        place = {"place": "Fortress", "count": 50, "exit": [-9000, 0, 0], "x": 0, **spot, "others": [],
                 "spots": [{"x": 3000, **spot}, {"x": 6000, **spot}]}
        m = Mind.__new__(Mind)
        party = SimpleNamespace(members={7: {"name": "Heal", "pos": None}})
        m.session = SimpleNamespace(char=SimpleNamespace(level=25), position=(0, 0, 0), party=party, world=SimpleNamespace(teleports=0, dead=False), players={}, player_info={},
                                    conn=SimpleNamespace(character_name="Lead"), own_windows=set(),
                                    distance=lambda x, y: math.hypot(m.session.position[0] - x, m.session.position[1] - y),
                                    knowledge=SimpleNamespace(hunting_places=lambda level: [place] if level == 25 else []))

        def reach(spot, **_):
            m.session.position = (spot.x, spot.y, spot.z)
            return True

        m.character = SimpleNamespace(traveller=SimpleNamespace(
            nav=SimpleNamespace(geomap=SimpleNamespace(find_path=lambda a, b: [b])), reach=reach, in_a_town=lambda x, y: False, on_foot_to=lambda goal: None,
            walk=lambda spot, **_: reach(spot)),
            fighter=SimpleNamespace(nav=None, deadly=deadly(9e6, 0, level=25)))
        m._places_of, m._ways = (0, []), {}
        return m

    def test_elsewhere_is_a_spot_not_seen_taken(self):
        m = self.mind()
        self.assertTrue(m._travel("Fortress", 25)[0])
        been = [m.session.position[0]]
        for _ in range(2):
            self.assertNotIn("taken", m._places()[0])
            self.assertTrue(m._travel("Fortress", 25, elsewhere=True)[0])
            been.append(m.session.position[0])
        self.assertEqual(sorted(been), [0, 3000, 6000])
        self.assertFalse(m._travel("Fortress", 25, elsewhere=True)[0])
        self.assertTrue(m._places()[0]["taken"])
        self.assertTrue(m._travel("Fortress", 25)[0], "told to go there it goes all the same")
        m._taken = tuple((x, y, time.time() - 1) for x, y, _ in m._taken)
        self.assertNotIn("taken", m._places()[0], "after a while it looks again")


class WayToThePlaceTest(unittest.TestCase):
    """2026-12-27: two of level 40 jumped to the Enchanted Valley for nine minutes, its spot lay behind rocks."""

    def mind(self, *closed):
        spot = {"y": 0, "z": 0, "crowd": 1, "fierce": 0, "way": 0}
        places = [{"place": n, "count": 50, "exit": [0, 0, 0], "x": x, **spot, "others": [{"x": x + 1, **spot}]}
                  for n, x in (("Valley", 100), ("Hill", 200))]
        m = Mind.__new__(Mind)
        m.session = SimpleNamespace(char=SimpleNamespace(level=40), position=(0, 0, 0), party=None,
                                    knowledge=SimpleNamespace(hunting_places=lambda level: places))
        geomap = SimpleNamespace(find_path=lambda a, b: None if b.x in closed else [b])
        self.went = []
        m.character = SimpleNamespace(traveller=SimpleNamespace(
            nav=SimpleNamespace(geomap=geomap), reach=lambda spot, **k: self.went.append(spot.x) or True),
            fighter=SimpleNamespace(deadly=deadly(9e6, 0, level=40)))
        m._places_of, m._ways = (0, []), {}
        return m

    def test_the_next_spot_when_the_first_is_shut(self):
        m = self.mind(100)
        self.assertTrue(m._travel("Valley", 40)[0])
        self.assertEqual(self.went, [101])

    def test_no_journey_to_where_no_way_leads(self):
        m = self.mind(100, 101)
        ok, note = m._travel("Valley", 40)
        self.assertEqual((ok, note.startswith(NO_WAY), self.went), (False, True, []))
        for _ in range(6):  # a way at a call
            m._places()
        self.assertEqual({p["place"] for p in m._places()}, {"Hill"})

    def test_the_leader_takes_another_place(self):
        f = finder(party=[{"name": "A", "distance": 100}], party_leader="me",
                   places=[{"place": n, "count": 50, "distance": 0} for n in ("Valley", "Hill")])
        f.state, f.place, f.organizes = GATHERING, "Valley", True
        f._travel(1000.0)
        f._arrived(False, f"{NO_WAY} to Valley", 1001.0)
        self.assertEqual((f.place, f.trip.args["place"]), ("Hill", "Hill"))


class DealCommandTest(unittest.TestCase):
    """The deal command from the directive to the desk (2026-12-26: a wrong name in between, every deal of a run failed)."""

    def test_the_partner_calls_it_off(self):
        m = Mind.__new__(Mind)
        chat, seen = [], []

        def deal(social, player, give, take, say, spoke, wait_s, off, place, town, heard):
            seen.append(off())
            self.assertEqual((place.npc, town, heard()), ("Aldo", "Dion", None))
            chat.append({"time": time.time(), "channel": "whisper", "name": "Kupets", "text": "стою біля гк", "own": False})
            self.assertEqual(heard().npc, "Trisha", "the place it names later")
            chat.append({"time": time.time(), "channel": "whisper", "name": "Kupets", "text": "сорі, відбій, домовився з іншим", "own": False})
            seen.append(off())
            return DealResult("called_off")

        m.character = SimpleNamespace(market=SimpleNamespace(deal=deal))
        m.session = SimpleNamespace(chat=chat, world=SimpleNamespace(dead=False))
        m.social, m.chatter, m.feed = None, None, SimpleNamespace(emit=lambda kind, **k: seen.append((kind, k["status"])))
        d = Directive("d", "deal", {"player": "Kupets", "give": [{"item_id": 57, "count": 5}], "town": "Dion", "place": "біля складу, Aldo"})
        self.assertEqual(m._act(d), (False, "called_off"))
        self.assertEqual(seen, [False, True, ("deal_done", "called_off")])


class SilenceTest(unittest.TestCase):
    """A line the mind does not answer: 662 times «сек, афк» in one night."""

    def mind(self, *lines, whispered=0):
        m, now = Mind.__new__(Mind), 10000.0
        said = []
        m._mind_at, m._stood_in = 0.0, 0.0
        m.talk = SimpleNamespace(is_away=lambda now: False)
        m.session = SimpleNamespace(conn=SimpleNamespace(character_name="Me"), chat=[
            {"time": now - 100.0, "channel": ch, "name": "Kavron", "text": text, "own": False} for ch, text in lines])
        m.chatter = SimpleNamespace(say=lambda channel, text, **k: said.append((channel, text, k["to"])))
        m._whispered = {"kavron": [now - 300.0] * whispered}
        return m, said, now

    def test_a_talk_that_has_run_out_ends_with_a_goodbye_once(self):
        m, said, now = self.mind(("whisper", "а ти де качаєшся?"), whispered=2)
        m._stand_in(now)
        self.assertEqual([(s[0], s[2]) for s in said], [("whisper", "Kavron")])
        self.assertIn(said[0][1], GOODBYES)
        m.session.chat.append({"time": now + 10, "channel": "whisper", "name": "Kavron", "text": "то де?", "own": False})
        m._stand_in(now + 10 + STAND_IN_S)
        self.assertEqual(len(said), 1)

    def test_everything_else_stays_without_a_word(self):
        for line in (("whisper", "привіт, як справи?"), ("party", "Me, ти де?")):
            m, said, now = self.mind(line)
            m._stand_in(now)
            self.assertEqual(said, [])

    def test_nobody_answers_a_goodbye(self):
        for text in GOODBYES:
            self.assertTrue(CLOSES.match(text), text)
            self.assertTrue(ukrainian(text), text)


if __name__ == "__main__":
    unittest.main()
