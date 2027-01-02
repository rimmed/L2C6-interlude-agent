"""
Riding a strider on a long way: when, and that the weapon is in the hand again after it (``l2_agent/pets/rider.py``).

Run from ``l2_agent/``: ``python -m unittest tests.test_rider``.
"""

import struct
import time
import unittest
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.pets.control import GET_OFF
from l2_agent.pets.keeper import PetKeeper
from l2_agent.testing.books import books_for_module
from l2_agent.travel import Traveller
from l2_client import packets
from tests.test_pets import STRIDER, Server, ride

SWORD, SHIELD, HELMET, FOOD = 30, 31, 32, 5168
GOAL = Point(40_000, 0, 0)


def setUpModule():
    books_for_module()


class Stable(Server):
    """A server that takes weapon and shield off who gets on, and leaves them off."""

    hungry = False

    def __init__(self, level=50, strider=55, out=True, **info):
        super().__init__(npc=STRIDER, out=out, **{"mountable": 1, "left": 300, "level": strider, **info})
        self.char.items[0]["enchant"] = strider
        self.char.items += [{"object_id": 9, "item_id": FOOD, "count": 50}]
        self.char.items += [{"object_id": o, "item_id": i, "count": 1, "equipped": 1} for o, i in ((SHIELD, 18), (HELMET, 43), (SWORD, 1))]
        self.char.class_id, self.char.level, self.char.skills, self.char.run_spd = 1, level, [], 120
        self.char.cur_mp = self.char.max_mp = self.char.cur_hp = self.char.max_hp = 100
        self.item_count = lambda i: sum(x["count"] for x in self.items_of(i))
        self.knowledge = SimpleNamespace(item=lambda i: {"type": "Weapon" if i == 1 else "Armor"}, item_name=str)
        self.encoder = SimpleNamespace(_cooldown_until={})
        self.party = None

    def worn(self):
        return {i["object_id"] for i in self.char.items if i.get("equipped")}

    def send(self, data):
        riding, opcode = bool(self.char.mount_type), data[2]
        if opcode == 0x45 and riding and self.hungry:
            self.sent.append(data)
            return
        super().send(data)
        if opcode == 0xAA and struct.unpack_from("<i", data, 3)[0] == GET_OFF:
            self.world.handle(ride(0), time.time())
        if self.char.mount_type and not riding:
            for i in self.char.items:
                i["equipped"] = int(bool(i.get("equipped")) and i["object_id"] == HELMET)
        if opcode == 0x14 and not self.char.mount_type:
            oid = struct.unpack_from("<i", data, 3)[0]
            for i in self.char.items:
                if i["object_id"] == oid and oid >= SWORD:
                    i["equipped"] = 1

    def keeper(self, joy=0.5) -> PetKeeper:
        self.pet_keeper = PetKeeper(self, joy=joy)
        return self.pet_keeper


class RiderTest(unittest.TestCase):
    def test_on_and_off(self):
        s = Stable()
        rider = s.keeper().rider
        self.assertTrue(rider.up(40_000))
        self.assertTrue(rider.control.riding)
        self.assertEqual(s.worn(), {HELMET})
        self.assertTrue(rider.down())
        self.assertFalse(rider.control.riding)
        self.assertEqual(s.worn(), {SWORD, SHIELD, HELMET})
        uses = [struct.unpack_from("<i", d, 3)[0] for d in s.sent if d[2] == 0x14]
        self.assertEqual(uses, [SWORD, SHIELD])

    def test_calls_it_first(self):
        s = Stable(out=False)
        self.assertTrue(s.keeper().rider.up(40_000))

    def test_what_is_not_worth_it(self):
        for what, server, way, joy in (("a short way", Stable(), 3000, 1.0), ("little won", Stable(), 6000, 0.0),
                                       ("far too strong for its rider", Stable(level=45), 40_000, 1.0)):
            with self.subTest(what):
                self.assertFalse(server.keeper(joy).rider.worth(way, time.time()))
        self.assertTrue(Stable().keeper(1.0).rider.worth(6000, time.time()), "for the joy of it")
        fast = Stable()
        fast.char.run_spd = 160
        self.assertFalse(fast.keeper().rider.worth(40_000, time.time()))

    def test_when_nobody_is_let_on(self):
        now = time.time()
        for what in ("fight", "party", "dead", "sitting"):
            with self.subTest(what):
                s = Stable()
                rider = s.keeper().rider
                self.assertTrue(rider.may(now))
                if what == "fight":
                    s.world.last_hit_at = now - 5.0
                elif what == "party":
                    s.party = SimpleNamespace(members={1: {}})
                else:
                    setattr(s.world, what, True)
                self.assertFalse(rider.may(now))

    def test_a_refusal_is_not_asked_for_again_at_once(self):
        s = Stable()
        rider = s.keeper().rider
        s.refuses = 1008
        self.assertFalse(rider.up(40_000))
        sent = len(s.sent)
        self.assertFalse(rider.up(40_000))
        self.assertEqual(len(s.sent), sent)

    def test_off_a_hungry_one(self):
        s = Stable()
        rider = s.keeper().rider
        rider.up(40_000)
        s.hungry = True
        self.assertTrue(rider.down())
        self.assertEqual(s.sent[-3], packets.build_user_command(GET_OFF))
        self.assertIn(SWORD, s.worn())

    def test_thrown_off_or_left_up_there(self):
        for thrown in (True, False):
            with self.subTest(thrown=thrown):
                s = Stable()
                keeper = s.keeper()
                keeper.rider.up(40_000)
                if thrown:
                    s.world.handle(ride(0), time.time())
                self.assertTrue(keeper.tick(time.time(), calm=True))
                self.assertFalse(keeper.control.riding)
                self.assertEqual(s.worn(), {SWORD, SHIELD, HELMET})


class WayTest(unittest.TestCase):
    """:meth:`Traveller.walk` with a strider."""

    def walk(self, s, *events, target=GOAL):
        """``events``: what happens in each leg of the way, the last one arrives."""
        t, legs, left = Traveller.__new__(Traveller), [], list(events)

        def move_to(goal, arrive, timeout, stop):
            legs.append(bool(s.char.mount_type))
            t.nav.stepped, t.nav.interrupted = True, False
            if not left:
                return True
            left.pop(0)()
            t.nav.interrupted = stop()
            return not t.nav.interrupted

        attackers = []
        fighter = SimpleNamespace(attackers=lambda now=None: attackers, runs_on=lambda: False, threat_ahead=lambda: False,
                                  mate_attacked=lambda now: None, defend=lambda *a, **k: (self.fights.append(s.worn()), attackers.clear()))
        self.fights = []
        t.session, t.fighter, t.observer, t.taste = s, fighter, None, None
        t.nav = SimpleNamespace(move_to=move_to, trip=None, stepped=True, interrupted=False, stand_up=lambda: None, geomap=None)
        t._run_until = t._fled_at = t._no_scroll_until = 0.0
        t._fights, t._trip, t._ignored_at = [], None, None
        self.attackers = attackers
        ok = Traveller.walk.__wrapped__(t, target) if hasattr(Traveller.walk, "__wrapped__") else t.walk(target)
        return ok, legs

    def test_a_long_way_is_ridden(self):
        s = Stable()
        s.keeper()
        self.assertEqual(self.walk(s), (True, [True]))
        self.assertFalse(s.char.mount_type)
        self.assertEqual(s.worn(), {SWORD, SHIELD, HELMET})

    def test_a_short_way_and_no_strider(self):
        s = Stable()
        s.keeper()
        self.assertEqual(self.walk(s, target=Point(900, 0, 0)), (True, [False]))
        self.assertEqual(self.walk(Stable()), (True, [False]))

    def test_it_fights_on_foot_with_the_sword_and_rides_on(self):
        s = Stable()
        rider = s.keeper().rider

        def attacked():
            self.attackers.append({"name": "Wolf"})
            s.world.last_hit_at = time.time()

        def calm():
            s.world.last_hit_at = time.time() - 20.0
            rider._looked_at = 0.0

        ok, legs = self.walk(s, attacked, calm)
        self.assertEqual((ok, legs), (True, [True, False, True]))
        self.assertEqual(self.fights, [{SWORD, SHIELD, HELMET}])
        self.assertEqual(s.worn(), {SWORD, SHIELD, HELMET})


if __name__ == "__main__":
    unittest.main()
