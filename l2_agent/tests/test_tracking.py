"""
``l2_agent.tracking``: where the monsters and the character are between the server's packets.

Run from ``l2_agent/``: ``python -m unittest tests.test_tracking``.
"""

import struct
import unittest
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.tracking import CHANGE_MOVE_TYPE, MOVE_TO_PAWN, STOP_MOVE, Track, Tracker
from l2_client.packets import GameServerPacket as G

ME, MOB, OTHER, TANK = 1, 10, 11, 2
Z = -5000


def moves(oid, start, end):
    return bytes([G.CHAR_MOVE_TO_LOCATION]) + struct.pack("<iiiiiii", oid, *end, *start)


def runs_at(oid, target, reach, start, aim):
    return bytes([MOVE_TO_PAWN]) + struct.pack("<iiiiiiiii", oid, target, reach, *start, *aim)


def blow(attacker, target, at, aim):
    return bytes([G.ATTACK]) + struct.pack("<iiiB", attacker, target, 30, 0) + struct.pack("<iii", *at) \
        + struct.pack("<H", 0) + struct.pack("<iii", *aim)


def stops(oid, at):
    return bytes([STOP_MOVE]) + struct.pack("<iiiii", oid, *at, 0)


class TrackerTest(unittest.TestCase):
    def setUp(self):
        entries = {MOB: {"object_id": MOB, "x": 0, "y": 0, "z": Z}, OTHER: {"object_id": OTHER, "x": 0, "y": 900, "z": Z}}
        char = SimpleNamespace(object_id=ME, x=1000, y=0, z=Z, run_spd=100, move_multiplier=1.0,
                               radar=SimpleNamespace(entries=entries))
        world = SimpleNamespace(char=char, pos=(1000, 0, Z), _ignored_entries={})
        npcs = {oid: SimpleNamespace(x=e["x"], y=e["y"], z=Z) for oid, e in entries.items()}
        self.s = SimpleNamespace(world=world, npcs=npcs, players={TANK: (500, 0)}, cfg=SimpleNamespace(server_speed=1.0))
        self.t = Tracker(self.s)
        self.t.speeds[MOB] = (200.0, 50.0, True)

    def entry(self, oid=MOB):
        e = self.s.world.char.radar.entries.get(oid) or self.s.world._ignored_entries[oid]
        return e["x"], e["y"], e["z"]

    def test_a_track_is_counted_by_the_clock(self):
        track = Track((0, 0, Z), (100, 0, Z), 10.0, 50.0)
        self.assertEqual(track.position(9.0), (0, 0, Z), "not before it began")
        self.assertEqual(track.position(11.0), (50, 0, Z))
        self.assertTrue(track.moving(11.0))
        self.assertEqual(track.position(20.0), (100, 0, Z))
        self.assertTrue(track.arrived(20.0))

    def test_a_walking_player_is_not_yet_where_it_goes(self):
        self.assertIsNone(self.t.walker(TANK, 10.0))
        self.t.handle(moves(TANK, (500, 0, Z), (3000, 0, Z)), 10.0)
        x, y, _ = self.t.walker(TANK, 11.0)
        self.assertTrue(500 < x < 800 and y == 0, x)
        self.assertEqual(self.s.players[TANK], (3000, 0))
        self.assertIsNone(self.t.walker(TANK, 100.0), "arrived")
        self.t.handle(moves(TANK, (3000, 0, Z), (500, 0, Z)), 100.0)
        self.t.handle(stops(TANK, (2900, 0, Z)), 101.0)
        self.assertEqual((self.t.walker(TANK, 101.0), self.s.players[TANK]), (None, (2900, 0)))

    def test_a_walking_monster_is_on_the_radar_where_it_is_now(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.sync(11.0)
        self.assertEqual(self.entry(), (200, 0, Z))
        self.t.sync(13.0)
        self.assertEqual(self.entry(), (400, 0, Z))
        self.assertNotIn(MOB, self.t.tracks, "arrived: nothing left to count")

    def test_a_monster_kept_off_the_radar_is_followed_too(self):
        self.s.world._ignored_entries[MOB] = self.s.world.char.radar.entries.pop(MOB)
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.sync(11.0)
        self.assertEqual(self.entry(), (200, 0, Z))

    def test_a_monster_runs_up_to_its_reach(self):
        self.t.handle(runs_at(MOB, TANK, 40, (0, 0, Z), (500, 0, Z)), 10.0)
        self.assertEqual(self.t.tracks[MOB].follows, TANK)
        self.assertEqual(self.t.position(MOB, 11.0), (200, 0, Z))
        self.assertAlmostEqual(self.t.position(MOB, 20.0)[0], 465, delta=1)
        self.assertEqual(self.s.players[TANK], (500, 0))

    def test_a_blow_tells_where_both_stand(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(blow(MOB, TANK, (150, 20, Z), (190, 20, Z)), 11.0)
        self.assertFalse(self.t.moving(MOB, 11.0))
        self.assertEqual(self.entry(), (150, 20, Z))
        self.assertEqual(self.s.players[TANK], (190, 20))

    def test_a_monster_hit_on_its_way_goes_on(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(blow(TANK, MOB, (500, 0, Z), (100, 0, Z)), 11.0)
        self.assertEqual(self.t.position(MOB, 11.0), (100, 0, Z))
        self.assertEqual(self.t.position(MOB, 12.0), (300, 0, Z))

    def test_stop_and_walk(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(bytes([CHANGE_MOVE_TYPE]) + struct.pack("<iii", MOB, 0, 0), 11.0)
        self.assertEqual(self.t.position(MOB, 12.0), (250, 0, Z), "a second at a run, one at a walk")
        self.t.handle(stops(MOB, (260, 5, Z)), 12.5)
        self.assertEqual(self.t.position(MOB, 20.0), (260, 5, Z))

    def test_the_dead_lie_where_they_fell(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(bytes([G.DIE]) + struct.pack("<iiiiiii", MOB, 0, 0, 0, 0, 0, 0), 11.0)
        self.assertEqual(self.t.position(MOB, 20.0), (200, 0, Z))

    def test_a_teleport_forgets_everybody(self):
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(bytes([G.TELEPORT_TO_LOCATION]) + struct.pack("<iiii", ME, 9, 9, Z), 11.0)
        self.assertEqual((self.t.tracks, self.t.speeds), ({}, {}))

    def test_an_attack_order_ends_at_the_first_corner(self):
        asked = []

        def last_free(start, goal, reach, speed):
            asked.append((start, goal, speed))
            return Point(800, 0, Z), False

        self.t.order_end = last_free
        self.t.handle(runs_at(ME, MOB, 40, (1000, 0, Z), (0, 0, Z)), 10.0)
        self.assertEqual(asked, [(Point(1000, 0, Z), Point(35, 0, Z), 100.0)])
        self.assertEqual(self.t.position(ME, 11.0), (900, 0, Z))
        self.assertEqual(self.t.position(ME, 20.0), (800, 0, Z), "stands at the corner, not at the target")

    def test_a_player_on_its_way_is_not_there_yet(self):
        """2026-12-31: a trade was asked of one still walking up, and refused as too far."""
        self.t.handle(moves(TANK, (500, 0, Z), (980, 0, Z)), 10.0)
        self.assertEqual(self.s.players[TANK], (980, 0), "where it goes")
        self.assertEqual(self.t.position(TANK, 11.0), (620, 0, Z))
        self.t.sync(20.0)
        self.assertEqual(self.t.tracks, {}, "it has arrived")
        self.t.handle(moves(TANK, (980, 0, Z), (0, 0, Z)), 21.0)
        self.t.handle(stops(TANK, (900, 0, Z)), 22.0)
        self.assertEqual((self.s.players[TANK], self.t.tracks), ((900, 0), {}))

    def test_switched_off_it_is_as_before(self):
        self.t.enabled = False
        self.t.handle(moves(MOB, (0, 0, Z), (400, 0, Z)), 10.0)
        self.t.handle(runs_at(ME, MOB, 40, (990, 0, Z), (0, 0, Z)), 10.0)
        self.t.sync(12.0)
        self.assertEqual(self.entry(), (0, 0, Z), "the radar keeps the first place")
        self.assertEqual(self.t.position(ME, 12.0), (990, 0, Z), "an attack order moves nobody")
        self.t.handle(blow(TANK, MOB, (500, 0, Z), (450, 0, Z)), 13.0)
        self.assertEqual(self.entry(), (450, 0, Z), "but a blow tells the place")
        self.t.handle(moves(ME, (990, 0, Z), (790, 0, Z)), 14.0)
        self.assertEqual(self.t.position(ME, 15.0), (890, 0, Z), "its own walk is counted all the same")


if __name__ == "__main__":
    unittest.main()
