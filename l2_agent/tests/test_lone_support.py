"""
A support too high to fight alone (``roles.hunts_alone``): no hunt and no quest to kill for without a party.

Run from ``l2_agent/``: ``python -m unittest tests.test_lone_support``.
"""

import functools
import random
import time
import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.deadly import HUMBLE_S, DeadlyPlaces
from l2_agent.density import Density, most_fierce
from l2_agent.geomap import GeoMap
from l2_agent.hunting import Hunter
from l2_agent.kbservice.store import KbStore
from l2_agent.kbservice.tables import KbTables
from l2_agent.knowledge import DATA_DIR, Knowledge
from l2_agent.mind import tuning
from l2_agent.mind.mind import Mind  # noqa: F401 (the character imports it when it logs in)
from l2_agent.roles import hunts_alone
from l2_agent.travel import Traveller

BISHOP, WARLOCK = 16, 14


def character(class_id=BISHOP, level=58, alone=True, mind=True):
    c = Character.__new__(Character)
    c.session = SimpleNamespace(char=SimpleNamespace(class_id=class_id, level=level), quests={}, position=(0, 0, 0),
                                knowledge=SimpleNamespace(quests_starting_in=lambda here, level: [1000, 1001],
                                                          nearest_spawn=lambda *a: None))
    c.hunter, c.cfg = SimpleNamespace(alone=alone), SimpleNamespace(second_class=0)
    c.mind = SimpleNamespace(interrupt=lambda: False, tuning=dict(tuning.DEFAULTS)) if mind else None
    c.fighter = SimpleNamespace(deadly=DeadlyPlaces())
    c.persona = SimpleNamespace(progress=0.5, exploration=0.5, risk=0.5, conscientiousness=0.5, traits={}, motives={})
    c.state = SimpleNamespace(done_quests=[], failed={}, quest_slow={}, quest_deaths={})
    c.traveller = SimpleNamespace(here=None, nearest=lambda npcs: 1)
    kills = {1000: [20000], 1001: []}
    c.quests = SimpleNamespace(too_hard=lambda q: False, hard_way=lambda q, bold=0: False, book=SimpleNamespace(
        facts=lambda q: SimpleNamespace(kill_npcs=kills[q], start_npcs=[1], talk_npcs=[], min_level=50)))
    c._saving, c._quest_waits, c._near = lambda: False, lambda q: False, lambda npc, floor: 1.0
    c.rng = random.Random(1)
    return c


class LoneSupportTest(unittest.TestCase):
    def test_who_hunts_alone(self):
        self.assertFalse(hunts_alone(BISHOP, 58))
        self.assertTrue(hunts_alone(15, 25), "a cleric of level 25 does as well as the others")
        self.assertTrue(hunts_alone(WARLOCK, 58))

    def test_quests(self):
        for kw, quests in (({}, [1001]), ({"alone": False}, [1000, 1001]), ({"class_id": WARLOCK}, [1000, 1001]),
                           ({"mind": False}, [1000, 1001])):
            c = character(**kw)
            self.assertEqual(sorted(o.step[1] for o in c._quest_options()), quests, kw)

    def test_it_waits_in_a_town(self):
        c, went = character(), []
        c.traveller.town = SimpleNamespace(contains=lambda x, y: bool(went))
        c.traveller.go_home = lambda: went.append(True) or True
        c.fighter, c.clan_desk = SimpleNamespace(attackers=lambda: []), None
        c.session.world = SimpleNamespace(dead=False)
        waits = []
        c.session.wait_until = lambda what, seconds: waits.append((what(), seconds))
        self.assertTrue(c._do_company())
        c.mind.interrupt = lambda: True  # somebody takes it along
        self.assertTrue(c._do_company())
        self.assertEqual((len(went), [w for w, _ in waits]), (1, [False, True]))

    def test_who_wakes_in_a_camp_leaves_it(self):
        def camp(town=False, alone=True, closed=True, scrolls=1):
            c, went = character(alone=alone), []
            c.traveller.town = SimpleNamespace(contains=lambda x, y: town)
            c.traveller.escape = lambda: went.append("scroll")
            c.fighter = SimpleNamespace(density=SimpleNamespace(closed_to_one=lambda spot: closed))
            c.session.world, c.session.items_of = SimpleNamespace(dead=False), lambda item: [1] * scrolls
            c.leave_for_the_night()
            return c._woke_in_a_camp(), went

        self.assertEqual(camp(), (True, ["scroll"]))
        self.assertEqual(camp(alone=False), (False, ["scroll"]), "it comes back without the party")
        self.assertEqual(camp(scrolls=0), (True, []))
        for kw in ({"town": True}, {"closed": False}):
            self.assertEqual(camp(**kw), (False, []), kw)

    def test_after_a_long_wait_it_hunts_weak_monsters(self):
        """2026-12-27: five clerics of level 31-33 stood in Dion for up to 50 minutes of an hour."""
        c, now = character(class_id=15, level=33), time.time()
        self.assertTrue(c._needs_party())
        self.assertEqual(c._lightly(), 0, "it has only begun to wait")
        c._lone_since = now - 21 * 60
        self.assertTrue(c._needs_party(), "still: no quest to kill for")
        self.assertEqual(c._lightly(), 6)
        for times in (1, 2):
            c.fighter.deadly.died(times * 9000, 0, 33, now, alone=True, by=(27,))
            c.fighter.deadly.proved()  # a good hunt in between takes nothing off
            self.assertEqual(c._lightly(), 6 if times == 1 else 0)
        self.assertFalse(c.fighter.deadly.often_alone(now + HUMBLE_S + 1.0))

    def test_after_deaths_alone_it_waits_once_more_and_not_for_the_hour(self):
        now = time.time()
        for level, ago, lightly in ((45, 10, 0), (45, 21, 6), (62, 9, 6), (77, 21, 0)):
            c = character(level=level)
            c._lone_since = now - 3000.0
            for _ in range(2):
                c.fighter.deadly.died(0, 0, level, now - ago * 60.0, alone=True, by=(level,))
            self.assertEqual(c._lightly(), lightly, (level, ago))

    def test_waits_nobody_comes_in_end(self):
        """2026-12-28: a healer waited seventeen times on end, 47 minutes of an hour, though it might have hunted."""
        def company(c):
            return next((o.score for o in c.options() if o.step == ("company",)), 0.0)

        c, comes = character(), []
        c.mood = SimpleNamespace(boredom=0.0)
        c.traveller.town = SimpleNamespace(contains=lambda x, y: True)
        c.traveller.region = SimpleNamespace(area=None, travel_to="")
        c.fighter.attackers, c.clan_desk, c.signs, c.market = lambda: [], None, None, None
        c.career = None
        c.trainer = SimpleNamespace(due=lambda: [], books_wanted=lambda: [])
        c.errands = SimpleNamespace(pending=lambda: "", wants_gemstone=lambda: False, books=lambda w: {}, buff_guide=lambda: None)
        c.equipment = SimpleNamespace(need_of_shop=lambda x: 0.0, upgrade=lambda: None, bare=lambda: False)
        c.hunt_check = SimpleNamespace(ready=lambda in_town: True)
        c.arms = SimpleNamespace(due=lambda: False)
        c.guild_arms = SimpleNamespace(near=lambda: False, trip=lambda: 0.0)
        c._may_look_for_shots = lambda: False
        c.mind.interrupt = lambda: bool(comes)
        c.session.world = SimpleNamespace(dead=False)
        c.session.wait_until = lambda what, seconds: what()
        liked = [company(c)]
        for _ in range(3):
            self.assertTrue(c._do_company())
            liked.append(company(c))
        for before, after in zip(liked, liked[1:]):
            self.assertAlmostEqual(after, before / 2, places=3)
        self.assertGreater(liked[-1], 0.0, "it may not hunt yet")
        c._lone_since = time.time() - 21 * 60
        self.assertEqual((company(c), any(o.step == ("hunt",) for o in c.options())), (0.0, True))
        c.equipment.bare, c.equipment.upgrade, c.failures = lambda: True, lambda: {"merchant": 1, "gain": 1.0, "worn": 0.0}, {}
        self.assertEqual([o.step for o in c.options()], [("gear", 58)], "its weapon broke: nothing before a new one")
        c.failures["gear"] = (1.0, time.time())
        self.assertGreater(len(c.options()), 1)
        c.equipment.bare = lambda: False
        comes.append(1)
        c._do_company()
        self.assertAlmostEqual(c._waits_in_vain(), 3.0, places=2, msg="somebody came: not in vain")
        c.hunter.alone = False
        c._needs_party()
        self.assertEqual((c._waits_in_vain(), c._lone_since), (0.0, 0.0))

    def test_the_numbers_are_in_the_tuning(self):
        c = character()
        c._lone_since = time.time() - 600.0
        for after, below, levels in ((20.0, 6.0, 0), (5.0, 9.0, 9), (0.0, 6.0, 0)):
            c.mind.tuning.update(support_alone_after_min=after, support_alone_below=below)
            self.assertEqual(c._lightly(), levels)

    def test_a_party_in_between(self):
        c = character()
        c._lone_since, c.hunter.alone = 1.0, False
        self.assertFalse(c._needs_party())
        self.assertEqual(c._lone_since, 0.0)
        c._lone_since = 1.0
        c.mind.run_mode = lambda mode: setattr(c.hunter, "alone", True) or True  # it broke up meanwhile
        c._do_mind("party_play")
        self.assertTrue(c._needs_party())
        self.assertEqual(c._lightly(), 0, "the wait begins anew")


@unittest.skipUnless((DATA_DIR / "l2jc6_geodata.parquet").exists(), "no geodata")
class QuietGroundTest(unittest.TestCase):
    """On the real map: weak monsters, hardly an aggressive one, no packs, and feet lead there."""

    def test_grounds_of_clerics(self):
        store, geomap = KbStore(KbTables.shared()), GeoMap()
        store.gatekeepers = functools.lru_cache(store.gatekeepers)
        for level, at in ((33, (18748, 145437, -3132)), (58, (146783, 25808, -2008))):  # Dion, Aden
            s = SimpleNamespace(char=SimpleNamespace(class_id=15 if level < 40 else BISHOP, level=level, skills=[], race=0, items=[]),
                                position=at, adena=300_000, party=None, knowledge=Knowledge(store=store), quests={},
                                items_of=lambda i: [], item_count=lambda i: 0, world=SimpleNamespace(dead=False))
            fighter = SimpleNamespace(density=Density(s), deadly=DeadlyPlaces())
            hunter = Hunter(s, Traveller(s, SimpleNamespace(geomap=geomap), None, fighter), fighter, None)
            hunter.lightly = 6
            for _ in range(3):
                ground = hunter._choose_ground(level - 1.0, False)
                spot = hunter._middle(ground)
                self.assertTrue(6 <= level - ground["level"] <= 12, ground)
                self.assertLess(fighter.density.fierce([(spot.x, spot.y, spot.z)])[0], most_fierce(1))
                self.assertLessEqual(fighter.density.packs([(spot.x, spot.y, spot.z)])[0], 1)
                self.assertTrue(hunter._has_way(ground), ground)


if __name__ == "__main__":
    unittest.main()
