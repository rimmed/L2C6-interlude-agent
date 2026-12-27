"""
A support too high to fight alone (``roles.hunts_alone``): no hunt and no quest to kill for without a party.

Run from ``l2_agent/``: ``python -m unittest tests.test_lone_support``.
"""

import random
import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.mind.mind import Mind  # noqa: F401 (the character imports it when it logs in)
from l2_agent.roles import hunts_alone

BISHOP, WARLOCK = 16, 14


def character(class_id=BISHOP, level=58, alone=True, mind=True):
    c = Character.__new__(Character)
    c.session = SimpleNamespace(char=SimpleNamespace(class_id=class_id, level=level), quests={}, position=(0, 0, 0),
                                knowledge=SimpleNamespace(quests_starting_in=lambda here, level: [1000, 1001],
                                                          nearest_spawn=lambda *a: None))
    c.hunter, c.cfg = SimpleNamespace(alone=alone), SimpleNamespace(second_class=0)
    c.mind = SimpleNamespace(interrupt=lambda: False) if mind else None
    c.persona = SimpleNamespace(progress=0.5, exploration=0.5, conscientiousness=0.5, traits={}, motives={})
    c.state = SimpleNamespace(done_quests=[], failed={}, quest_slow={})
    c.traveller = SimpleNamespace(here=None, nearest=lambda npcs: 1)
    kills = {1000: [20000], 1001: []}
    c.quests = SimpleNamespace(too_hard=lambda q: False, book=SimpleNamespace(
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


if __name__ == "__main__":
    unittest.main()
