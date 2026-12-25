"""The way back to the hunt: the spot a fight leaves, when the character goes back, the mind's step with fakes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.mind import hunt_spot as H
from l2_agent.mind.hunt_spot import HuntSpot, back_to_spot

SPOT = (1000.0, 2000.0, -3000.0)
TOWN = (40000.0, 2000.0, -3000.0)  # 39 000 away


class HuntSpotTest(unittest.TestCase):
    """The rules of :class:`HuntSpot`."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "hunt_spot.json"
        self.spot = HuntSpot(self.path)

    def test_a_fight_makes_the_spot_and_it_is_kept(self):
        self.assertFalse(self.spot.seen(SPOT, "looks for a monster", now=0))
        self.assertIsNone(self.spot.spot)
        for note in ("fight", "pulls Ol Mahum", "aggression on Orc", "guards: attacks Orc", "casts Heal"):
            self.assertTrue(self.spot.seen(SPOT, note, now=0), note)
        again = HuntSpot(self.path)  # a new login
        self.assertEqual((again.spot.x, again.spot.y, again.spot.z), SPOT)

    def test_back_from_a_town_after_a_while(self):
        self.spot.seen(SPOT, "fight", now=0)
        in_town = lambda: True  # noqa: E731
        self.assertIsNone(self.spot.way_back(TOWN, in_town, now=100))  # just arrived: the party gathers
        self.assertIsNone(self.spot.way_back(TOWN, in_town, now=100 + H.SETTLE_S - 1))
        self.assertEqual(self.spot.way_back(TOWN, in_town, now=100 + H.SETTLE_S), Point(1000, 2000, -3000))
        self.spot.went_back()
        self.assertIsNone(self.spot.way_back(TOWN, in_town, now=101 + H.SETTLE_S))  # a failed way: wait again

    def test_not_back_near_the_spot_nor_out_of_town_nearby(self):
        self.spot.seen(SPOT, "fight", now=0)
        near = (SPOT[0] + H.FAR - 100, SPOT[1], SPOT[2])
        self.assertIsNone(self.spot.way_back(near, lambda: True, now=0))
        self.assertIsNone(self.spot.way_back(near, lambda: True, now=1000))
        out = (SPOT[0] + 5000, SPOT[1], SPOT[2])  # a chase, a wrong turn: the play's business
        self.assertIsNone(self.spot.way_back(out, lambda: False, now=0))
        self.assertIsNone(self.spot.way_back(out, lambda: False, now=1000))
        very = (SPOT[0] + H.VERY_FAR + 100, SPOT[1], SPOT[2])  # anywhere this far: back
        self.spot.way_back(very, lambda: False, now=0)
        self.assertIsNotNone(self.spot.way_back(very, lambda: False, now=H.SETTLE_S))

    def test_an_old_spot_is_forgotten(self):
        self.spot.seen(SPOT, "fight", now=0)
        self.spot.way_back(TOWN, lambda: True, now=H.KEEP_S + 1)
        self.assertIsNone(self.spot.way_back(TOWN, lambda: True, now=H.KEEP_S + 1 + H.SETTLE_S))

    def test_in_town_is_asked_only_when_it_matters(self):
        self.spot.seen(SPOT, "fight", now=0)
        asked = []
        self.spot.way_back(SPOT, lambda: asked.append(1) or True, now=5)
        self.assertEqual(asked, [])


class BackToSpotTest(unittest.TestCase):
    """:func:`back_to_spot` with a fake mind: who goes, what it buys, the way there."""

    def make(self, kind="lead", args=None, position=TOWN, in_town=True, dead=False, tuning=1.0, shots=1000,
             potions=20, leader_at=None):
        reached, bought, said, events = [], [], [], []
        town = SimpleNamespace(contains=lambda x, y: in_town)
        items = {1463: shots, 1060: potions}
        session = SimpleNamespace(position=position, world=SimpleNamespace(dead=dead), party={"a": 1}, adena=50000,
                                  item_count=lambda i: items.get(i, 0))
        character = SimpleNamespace(
            traveller=SimpleNamespace(town=town, reach=lambda p, arrive, interrupt: reached.append(p) or True),
            equipment=SimpleNamespace(_shot_item=lambda: 1463, supply=lambda care, gear: bought.append(care) or True))
        play = SimpleNamespace(where=lambda oid: leader_at, member_id=lambda name: 7)
        mind = SimpleNamespace(character=character, session=session, tuning={"return_to_spot": tuning},
                               spot=HuntSpot(None, clock=lambda: 100.0), play=play, _stock_shots=lambda: 0,
                               chatter=SimpleNamespace(say=lambda ch, text: said.append(text)),
                               book=SimpleNamespace(interrupt=lambda g: False),
                               feed=SimpleNamespace(emit=lambda kind, **kw: events.append(kind)))
        mind.spot.seen(SPOT, "fight", now=0)
        mind.spot._away_since = -1e9  # away long enough
        return mind, reached, bought, said, events

    def test_the_leader_goes_back_and_says_so(self):
        mind, reached, bought, said, events = self.make()
        self.assertTrue(back_to_spot(mind, "lead", {}, 0))
        self.assertEqual(reached, [Point(1000, 2000, -3000)])
        self.assertEqual(bought, [])  # the bag is full
        self.assertEqual(said, ["йдемо назад на спот"])
        self.assertEqual(events, ["back_to_spot"])
        self.assertIsNone(mind.play)

    def test_it_buys_first_when_short(self):
        mind, reached, bought, *_ = self.make(shots=10)
        self.assertTrue(back_to_spot(mind, "lead", {}, 0))
        self.assertEqual(bought, [1.0])
        mind, reached, bought, *_ = self.make(potions=0)
        back_to_spot(mind, "lead", {}, 0)
        self.assertEqual(bought, [1.0])

    def test_who_stays(self):
        for kw, kind, args in (({"tuning": 0.0}, "lead", {}),  # the mind turned it off
                               ({}, "hold", {}),  # hold: where it is
                               ({}, "lead", {"x": 1, "y": 2}),  # the mind's own spot
                               ({"dead": True}, "lead", {}),
                               ({"leader_at": (TOWN[0] + 500, TOWN[1], TOWN[2])}, "party_play", {"leader": "Osri"})):
            mind, reached, *_ = self.make(**kw)
            self.assertFalse(back_to_spot(mind, kind, args, 0), (kw, kind, args))
            self.assertEqual(reached, [])

    def test_a_follower_whose_leader_is_far_goes_by_itself(self):
        mind, reached, bought, said, _ = self.make(leader_at=(SPOT[0], SPOT[1], SPOT[2]))
        self.assertTrue(back_to_spot(mind, "party_play", {"leader": "Osri"}, 0))
        self.assertEqual(len(reached), 1)
        self.assertEqual(said, [])  # only the leader speaks


if __name__ == "__main__":
    unittest.main()
