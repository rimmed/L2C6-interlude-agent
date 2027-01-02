"""
The pets: their book against the server it was read from, their packets, and the orders (``l2_agent/pets``).

Run from ``l2_agent/``: ``python -m unittest tests.test_pets``.
"""

import json
import struct
import time
import unittest
from types import SimpleNamespace

from geo import dungeons
from geo import pets as table
from l2_actor.world import WorldState
from l2_agent.journal import Journal
from l2_agent.kbservice.bestiary import PETS
from l2_agent.pets.bag import SLOTS
from l2_agent.pets.book import PetBook
from l2_agent.pets.control import PetControl
from l2_agent.pets.keeper import PetKeeper, companion
from l2_agent.testing.books import books_for_module
from l2_client import packets

WOLF, WIND, STRIDER, BABY = 12077, 12311, 12526, 12780
COLLAR, BUGLE, WOLF_FOOD, POTION = 2375, 4422, 2515, 1060
ME, PET = 77, 500
GEAR = (2505, 3439)


def setUpModule():
    books_for_module()


def text(s: str) -> bytes:
    return s.encode("utf-16-le") + b"\0\0"


def pet_info(npc=WOLF, oid=PET, left=200, lasts=400, dead=0, name="", mountable=0, kind=2, level=15) -> bytes:
    """As ``PetInfo.java`` writes it."""
    return (b"\xb1" + struct.pack("<iiii", kind, oid, npc + 1000000, 0) + struct.pack("<iiiii", 10, 20, 30, 0, 0)
            + struct.pack("<10i", *[1] * 10) + struct.pack("<4d", *[1.0] * 4) + struct.pack("<3i", 0, 0, 0)
            + bytes((1, 1, 0, dead, 1)) + text(name) + text("Me") + struct.pack("<3i", 1, 0, 0)
            + struct.pack("<8i", left, lasts, 90, 100, 40, 50, 0, level) + struct.pack("<3q", 130000, 127158, 180000)
            + struct.pack("<2i", 400, 54510) + struct.pack("<11i", *range(11)) + struct.pack("<H", mountable)
            + b"\0" + b"\0\0" + b"\0" + struct.pack("<2i", 1, 1))


def pet_status(left, lasts, level=16, kind=2) -> bytes:
    return (b"\xb5" + struct.pack("<iiiii", kind, PET, 11, 21, 31) + text("Me") + struct.pack("<7i", left, lasts, 80, 110, 41, 51, level)
            + struct.pack("<3q", 181000, 180000, 240000))


def item(object_id, item_id, count, equipped=0) -> bytes:
    return struct.pack("<HiiiHHHiHH", 4, object_id, item_id, count, 5, 0, equipped, 0, 0, 0)


def pet_bag(*items) -> bytes:
    return b"\xb2" + struct.pack("<H", len(items)) + b"".join(items)


def pet_change(change, body) -> bytes:
    return b"\xb3" + struct.pack("<H", 1) + struct.pack("<H", change) + body


def ride(on, who=ME) -> bytes:
    return b"\x86" + struct.pack("<7i", who, on, on, 1000000 + STRIDER * on, 1, 2, 3)


def world() -> WorldState:
    w = WorldState(SimpleNamespace(), lambda data: None)
    w.char.object_id = ME
    return w


class TableTest(unittest.TestCase):
    """The table of the knowledge service."""

    @unittest.skipUnless(dungeons.DATA.is_dir(), "no server in this checkout")
    def test_it_is_the_servers(self):
        self.assertEqual(json.loads(PETS.read_text()), json.loads(json.dumps(table.pets())), "the datapack changed: python -m geo.pets")


class BookTest(unittest.TestCase):
    """What an agent reads of the pets."""

    def setUp(self):
        self.book = PetBook()

    def test_what_calls_what(self):
        self.assertEqual(self.book.called_by(COLLAR).npc_id, WOLF)
        self.assertIsNone(self.book.called_by(POTION))
        self.assertEqual({k.npc_id for k in self.book.kinds if k.rides}, {12526, 12527, 12528})
        self.assertTrue(self.book.kind(BABY).mends_owner)

    def test_only_the_actions_the_server_knows(self):
        self.assertEqual([(k.skill_id, k.action, k.helps, k.reuse_s) for k in self.book.kind(WIND).skills],
                         [(4710, 1003, False, 12), (4711, 1004, True, 1200)])

    def test_gear(self):
        wolf = [g for g in self.book.kind(WOLF).gear if g.weapon]
        self.assertIn((2505, 4), [(g.item, g.strength) for g in wolf])
        self.assertFalse({g.item for g in wolf} & {g.item for g in self.book.kind(STRIDER).gear})

    def test_food(self):
        wolf = self.book.kind(WOLF)
        self.assertEqual(self.book.fills(wolf.foods[0]), 100)
        self.assertEqual(self.book.fills(COLLAR), 0)
        self.assertEqual(self.book.food_an_hour(wolf, 40, 1.0), 3600)
        self.assertEqual(self.book.food_an_hour(wolf, 40, 0.0), 720)

    def test_a_level(self):
        strider = self.book.kind(STRIDER)
        self.assertEqual((self.book.level(strider, 55).ride, self.book.level(strider, 55).owner_keeps), (150, 84))
        self.assertEqual(self.book.level(strider, 99), self.book.level(strider, 80))


class PacketTest(unittest.TestCase):
    """What the server tells of a pet, in the client's picture of the world."""

    def setUp(self):
        self.world = world()
        self.char = self.world.char

    def test_the_whole_of_a_pet(self):
        self.world.handle(pet_info(name="Rex", mountable=1), 1.0)
        pet = self.char.pet
        self.assertEqual((pet["npc_id"], pet["name"], pet["left"], pet["lasts"], pet["level"]), (WOLF, "Rex", 200, 400, 15))
        self.assertEqual((pet["exp"], pet["exp_from"], pet["exp_to"], pet["load"], pet["max_load"], pet["mountable"]),
                         (130000, 127158, 180000, 400, 54510, True))

    def test_it_grows_hungry_and_up(self):
        self.world.handle(pet_info(), 1.0)
        self.world.handle(pet_status(150, 410), 2.0)
        self.assertEqual([self.char.pet[k] for k in ("left", "lasts", "level", "exp", "cur_hp")], [150, 410, 16, 181000, 80])

    def test_a_servitors_life_is_left_alone(self):
        self.world.handle(pet_info(kind=1, left=3600000, lasts=3600000), 1.0)
        self.world.handle(pet_status(5, 10, kind=1), 2.0)
        self.assertEqual((self.char.pet["left"], self.char.pet["level"]), (3600000, 15))

    def test_its_bag(self):
        self.world.handle(pet_info(), 1.0)
        self.world.handle(pet_bag(item(1, WOLF_FOOD, 5), item(2, POTION, 1)), 1.0)
        self.world.handle(pet_change(2, item(1, WOLF_FOOD, 4)), 1.0)
        self.world.handle(pet_change(3, item(2, POTION, 0)), 1.0)
        self.world.handle(pet_change(1, item(3, COLLAR, 1, equipped=1)), 1.0)
        self.assertEqual([(i["object_id"], i["count"], i["equipped"]) for i in self.char.pet_items], [(1, 4, 0), (3, 1, 1)])
        self.world.handle(b"\xb6" + struct.pack("<ii", 2, PET), 2.0)
        self.assertEqual(self.char.pet_items, [])

    def test_on_and_off(self):
        self.world.handle(ride(1, who=ME + 1), 1.0)
        self.assertEqual(self.char.mount_type, 0)
        self.world.handle(ride(1), 1.0)
        self.assertEqual(self.char.mount_type, 1)
        self.world.handle(ride(0), 1.0)
        self.assertEqual(self.char.mount_type, 0)

    def test_the_requests(self):
        self.assertEqual(packets.build_change_pet_name("Ї")[2:], b"\x89\x07\x04\0\0")
        self.assertEqual(packets.build_pet_use_item(7)[2:], b"\x8a" + struct.pack("<i", 7))
        self.assertEqual(packets.build_give_item_to_pet(7, 3)[2:], b"\x8b" + struct.pack("<ii", 7, 3))
        self.assertEqual(packets.build_get_item_from_pet(7, 3)[2:], b"\x8c" + struct.pack("<iii", 7, 3, 0))


class Server:
    """A session whose server follows the orders, or answers with ``refuses``."""

    def __init__(self, npc=WOLF, out=True, **info):
        self.world = world()
        self.char = self.world.char
        self.char.items = [{"object_id": 1, "item_id": COLLAR if npc == WOLF else BUGLE, "count": 1, "enchant": 15},
                           {"object_id": 2, "item_id": WOLF_FOOD, "count": 30}, {"object_id": 3, "item_id": POTION, "count": 2}]
        self.journal = Journal()
        self.lines = []
        self.journal.write = self.lines.append
        self.bag = ()
        self.npc, self.info, self.refuses, self.deaf, self.sent = npc, info, None, False, []
        self.system_messages, self.cast_broken_at, self.position = [], 0.0, (0, 0, 0)
        if out:
            self._comes()

    def _comes(self):
        self.world.handle(pet_info(self.npc, **self.info), time.time())
        self.world.handle(pet_bag(*self.bag), time.time())

    def send(self, data):
        self.sent.append(data)
        opcode, body = data[2], data[3:]
        if self.deaf:
            return
        if self.refuses:
            self.system_messages.append((time.time(), self.refuses))
        elif opcode == 0x14 and body[:4] == struct.pack("<i", 1):
            self.info["oid"] = self.info.get("oid", PET) + 1  # a new one on each call
            self._comes()
        elif opcode == 0x45:
            action = struct.unpack_from("<i", body)[0]
            if action == 19 or action == 38 and not self.char.mount_type:
                self.world.handle(b"\xb6" + struct.pack("<ii", 2, self.char.pet["object_id"]), time.time())
            if action == 38:
                self.world.handle(ride(0 if self.char.mount_type else 1), time.time())
        elif opcode == 0x8B:
            oid, count = struct.unpack("<ii", body)
            mine = next(i for i in self.char.items if i["object_id"] == oid)
            mine["count"] -= count
            self.char.items = [i for i in self.char.items if i["count"]]
            self.world.handle(pet_change(1, item(oid, mine["item_id"], count)), time.time())
        elif opcode in (0x8A, 0x8C):
            its = next(i for i in self.char.pet_items if i["object_id"] == struct.unpack_from("<i", body)[0])
            if opcode == 0x8A and its["item_id"] in GEAR:
                self.world.handle(pet_change(2, item(its["object_id"], its["item_id"], 1, 1 - its["equipped"])), time.time())
                return
            left = its["count"] - (1 if opcode == 0x8A else struct.unpack_from("<i", body, 4)[0])
            self.world.handle(pet_change(2 if left else 3, item(its["object_id"], its["item_id"], left)), time.time())
        elif opcode == 0x89:
            self.world.handle(pet_info(self.npc, **{**self.info, "name": body[:-2].decode("utf-16-le")}), time.time())

    transact = send

    def items_of(self, item_id):
        return [i for i in self.char.items if i["item_id"] == item_id]

    def distance(self, x, y):
        return (x * x + y * y) ** 0.5

    def pump(self, timeout=0.0):
        pass

    idle = pump

    def wait_until(self, predicate, timeout, step=0.1):
        return predicate()

    def orders(self):
        return [struct.unpack_from("<i", d, 3)[0] for d in self.sent if d[2] == 0x45]


class ControlTest(unittest.TestCase):
    """The orders and what came of them."""

    def reason(self, s):
        return s.lines[-1]["status"], s.lines[-1]["reason"]

    def test_out_and_back(self):
        s = Server(out=False)
        pets = PetControl.of(s)
        self.assertIs(PetControl.of(s), pets)
        (collar, kind), = pets.own()
        self.assertEqual(kind.npc_id, WOLF)
        self.assertTrue(pets.call(collar["object_id"]))
        self.assertEqual((pets.kind, pets.fed, pets.obeys, pets.follows), (kind, 50.0, True, True))
        self.assertFalse(pets.call(collar["object_id"]))
        self.assertEqual(self.reason(s), ("refused", "there is one already"))
        self.assertTrue(pets.send_back())
        self.assertIsNone(pets.pet)

    def test_the_bag_is_known_right_after_the_call(self):
        s = Server(out=False)
        s.bag = (item(5, WOLF_FOOD, 7),)
        pets = PetControl(s)
        self.assertTrue(pets.call(1))
        self.assertEqual((pets.bag.count(WOLF_FOOD), pets.pet["bag_seen"]), (7, True))

    def test_the_one_of_the_last_login_comes_instead(self):
        s = Server(out=False)
        s.npc = STRIDER
        self.assertFalse(PetControl(s).call(1))
        self.assertEqual(self.reason(s), ("refused", "another one came back"))

    def test_what_the_server_says_is_the_reason(self):
        s = Server(out=False)
        s.refuses = 578
        self.assertFalse(PetControl(s).call(1))
        self.assertEqual(self.reason(s), ("refused", "in a fight"))
        s.refuses, s.deaf = None, True
        self.assertFalse(PetControl(s).call(1))
        self.assertEqual(self.reason(s), ("failed", "no effect"))

    def test_an_old_word_of_the_server_is_no_answer(self):
        s = Server()
        s.system_messages.append((time.time() - 1.0, 544))
        self.assertTrue(PetControl(s).give(POTION))

    def test_a_servitor_is_no_pet(self):
        pets = PetControl(Server(kind=1))
        self.assertIsNone(pets.pet)
        self.assertFalse(pets.obeys)
        self.assertFalse(pets.call(1), "there is one place for both")

    def test_a_starved_and_a_dead_one(self):
        for info, why in (({"left": 0}, "it does not obey"), ({"dead": 1}, "it is dead")):
            s = Server(**info)
            pets = PetControl(s)
            self.assertFalse(pets.send_back())
            self.assertEqual(self.reason(s), ("refused", why))
            self.assertFalse(pets.follow(False) or pets.attack(9) or pets.stop())
            self.assertEqual(s.sent, [])

    def test_a_hungry_one_is_not_sent_back(self):
        s = Server(left=150)
        self.assertFalse(PetControl(s).send_back())
        self.assertEqual(self.reason(s), ("refused", "it is hungry"))

    def test_its_bag(self):
        s = Server()
        pets = PetControl(s)
        self.assertTrue(pets.give(WOLF_FOOD, 5))
        self.assertTrue(pets.use(WOLF_FOOD))
        self.assertEqual((pets.bag.count(WOLF_FOOD), pets.bag.free_slots, pets.bag.free_load), (4, SLOTS - 1, 54110))
        self.assertTrue(pets.take(WOLF_FOOD, 99), "never more than there is: the server takes that for cheating")
        self.assertEqual(s.sent[-1], packets.build_get_item_from_pet(2, 4))
        self.assertTrue(pets.give(POTION, 50))
        self.assertEqual(s.sent[-1], packets.build_give_item_to_pet(3, 2))
        self.assertFalse(pets.use(WOLF_FOOD))
        self.assertEqual(self.reason(s), ("refused", "none in its bag"))

    def test_a_full_bag(self):
        s = Server()
        s.char.pet_items = [{"object_id": 100 + i, "item_id": 900 + i, "count": 1, "equipped": 0} for i in range(SLOTS)]
        self.assertFalse(PetControl(s).give(POTION))
        self.assertEqual(self.reason(s), ("refused", "its bag is full"))

    def test_its_name(self):
        s = Server()
        pets = PetControl(s)
        self.assertFalse(pets.name("Too long a name"))
        self.assertTrue(pets.name("Сірко"))
        self.assertFalse(pets.name("Rex"))
        self.assertEqual(self.reason(s), ("refused", "it has a name"))

    def test_to_stay_is_a_switch(self):
        s = Server()
        pets = PetControl(s)
        for on in (True, False, False, True, True):
            pets.follow(on)
            self.assertEqual(pets.follows, on)
        self.assertEqual(s.orders(), [15, 15])

    def test_in_a_fight(self):
        s = Server(npc=WIND)
        pets = PetControl(s)
        self.assertTrue(pets.attack(9) and pets.skill(4710, 9) and pets.skill(4711) and pets.stop())
        self.assertFalse(pets.skill(4712), "another one's skill")
        self.assertEqual(s.orders(), [16, 1003, 1004, 17])
        self.assertEqual(s.sent[0], packets.build_action(9, 0, 0, 0), "the server sends it at the character's own target")

    def test_riding(self):
        s = Server(npc=STRIDER, mountable=1, left=300)
        pets = PetControl(s)
        self.assertTrue(pets.mount())
        self.assertTrue(pets.riding)
        self.assertIsNone(pets.pet)
        self.assertFalse(pets.call(1))
        self.assertTrue(pets.dismount())
        self.assertTrue(pets.call(1))

    def test_when_nobody_gets_on(self):
        for info, why in (({"mountable": 0, "left": 300}, "nobody rides it"), ({"mountable": 1, "left": 200}, "it is hungry")):
            s = Server(npc=STRIDER, **info)
            self.assertFalse(PetControl(s).mount())
            self.assertEqual(self.reason(s), ("refused", why))


MOB = 900


class KeeperTest(unittest.TestCase):
    """What the keeper does by itself: :class:`Server` answers, the clock is the real one moved on by hand."""

    def keeper(self, out=True, care=0.5, risk=0.6, npc=WOLF, **info):
        s = Server(npc=npc, out=out, **info)
        s.char.class_id, s.char.level, s.char.cur_mp, s.char.max_mp, s.char.skills = 1, 40, 100, 100, []
        s.item_count = lambda i: sum(x["count"] for x in s.items_of(i))
        s.encoder = SimpleNamespace(_cooldown_until={})
        s.world.encoder = SimpleNamespace(note_pet_skill_used=lambda *a: None)
        s.pet_keeper = k = PetKeeper(s, care, risk)
        return s, k

    def run_(self, k, seconds, calm=True, step=0.5, now=None):
        now = now or time.time()
        for i in range(int(seconds / step)):
            k.tick(now + i * step, calm)
        return now + seconds

    def mob(self, s, far=100, hits=False):
        s.world.target_id = MOB
        s.char.radar.entries[MOB] = {"object_id": MOB, "x": far, "y": 0, "z": 0, "attacking_me_until": time.time() + 1e6 if hits else 0.0}

    def test_calls_it_and_feeds_it(self):
        s, k = self.keeper(out=False)
        now = self.run_(k, 6)
        self.assertIsNone(k.pet(), "right after login the server brings back the last one")
        self.run_(k, 14, now=now)
        self.assertIsNotNone(k.pet())
        self.assertGreater(k.control.bag.count(WOLF_FOOD), 10)
        self.assertEqual(sum(d[2] == 0x8B for d in s.sent), 1, "fed once")

    def test_none_without_food_or_beside_servitors(self):
        s, k = self.keeper(out=False)
        s.char.items = [i for i in s.char.items if i["item_id"] != WOLF_FOOD]
        self.run_(k, 20)
        self.assertEqual(s.sent, [])
        s, k = self.keeper(out=False)
        s.char.class_id = 14
        self.run_(k, 20)
        self.assertEqual(s.sent, [])
        keeper = object()
        self.assertIs(companion(s, SimpleNamespace(of=lambda _: keeper)), keeper)

    def test_not_in_a_fight_and_not_for_ever(self):
        s, k = self.keeper(out=False)
        self.run_(k, 20, calm=False)
        self.assertEqual(s.sent, [])
        s.refuses = 578
        self.run_(k, 60)
        self.assertEqual(len(s.sent), 3, "then it waits two minutes")

    def test_sent_home_when_there_is_nothing_to_eat(self):
        s, k = self.keeper(left=200)
        s.char.items = [i for i in s.char.items if i["item_id"] != WOLF_FOOD]
        self.run_(k, 5)
        self.assertIsNone(k.control.pet)

    def test_a_starved_one_is_fed_by_hand(self):
        s, k = self.keeper(left=0)
        self.run_(k, 8)
        self.assertTrue(any(d[2] == 0x8A for d in s.sent))

    def test_it_fights_its_owners_target(self):
        s, k = self.keeper(npc=WIND)
        self.mob(s, far=900)
        self.run_(k, 3, calm=False)
        self.assertEqual(s.orders(), [16])
        s.char.pet.update(target_id=MOB, attacking_until=time.time() + 1e6, cur_mp=50, max_mp=50)
        self.run_(k, 10, calm=False, now=time.time() + 3)
        self.assertEqual(s.orders(), [16, 1003], "the stun can be used again after 12 s")

    def test_a_careful_owner_waits_until_the_monster_is_near(self):
        s, k = self.keeper(risk=0.2)
        self.mob(s, far=900)
        self.run_(k, 3, calm=False)
        self.assertEqual(s.orders(), [])
        self.mob(s, far=100)
        self.run_(k, 1, calm=False, now=time.time() + 5)
        self.assertEqual(s.orders(), [16])

    def test_back_when_it_is_weak(self):
        s, k = self.keeper()
        self.mob(s)
        self.run_(k, 1, calm=False)
        s.char.pet.update(cur_hp=15, max_hp=100)
        now = self.run_(k, 10, calm=False, now=time.time() + 2)
        self.assertEqual(s.orders(), [16, 17])
        s.char.pet.update(cur_hp=90)
        self.run_(k, 1, calm=False, now=now)
        self.assertEqual(s.orders(), [16, 17, 16])

    def test_potions(self):
        s, k = self.keeper()
        s.char.items[2]["count"] = 20
        self.run_(k, 8)
        self.assertEqual(k.control.bag.count(POTION), 5, "its owner keeps the rest")
        s.char.pet.update(cur_hp=45, max_hp=100)
        self.run_(k, 20, calm=False, now=time.time() + 10)
        self.assertEqual(k.control.bag.count(POTION), 3, "one in 15 s")

    def test_raised_after_the_fight(self):
        s, k = self.keeper(dead=1)
        s.char.items.append({"object_id": 9, "item_id": 737, "count": 1})
        self.assertFalse(k.tick(time.time(), False))
        self.assertTrue(k.tick(time.time(), True))
        self.assertEqual(s.sent[-2:], [packets.build_action(PET, 0, 0, 0), packets.build_use_item(9)])
        s.world.handle(b"\x07" + struct.pack("<i", PET), time.time())
        k.tick(time.time() + 1, True)
        self.assertTrue(k.control.obeys)
        self.assertEqual(sum(d == packets.build_use_item(9) for d in s.sent), 1)

    def test_a_raise_that_does_not_work_is_not_read_for_ever(self):
        s, k = self.keeper(dead=1)
        s.char.items.append({"object_id": 9, "item_id": 737, "count": 9})
        self.run_(k, 60)
        self.assertEqual(s.sent.count(packets.build_use_item(9)), 3)

    def test_it_is_dressed_in_the_better_piece(self):
        s, k = self.keeper()
        s.char.items += [{"object_id": 20, "item_id": 2505, "count": 1}, {"object_id": 21, "item_id": 3439, "count": 1}]
        self.run_(k, 20)
        self.assertEqual([i["item_id"] for i in k.control.bag.worn], [3439])
        self.assertEqual(k.control.bag.count(2505), 0)

    def test_what_is_bought_and_what_is_never_sold(self):
        s, k = self.keeper(care=1.0)
        s.char.items = s.char.items[:1]
        self.assertTrue(k.short())
        cost = {WOLF_FOOD: 120, 737: 2400, 2505: 16800, 3439: 40000}
        got = k.order(200_000, lambda i: cost.get(i, 10**7), lambda i: i in cost)
        self.assertEqual(set(got), {WOLF_FOOD, 737, 2505})
        self.assertLessEqual(got[WOLF_FOOD] * 120, 50_000)
        self.assertEqual(k.order(0, lambda i: cost.get(i, 10**7), lambda i: i in cost), {})
        self.assertLessEqual({COLLAR, WOLF_FOOD, 737}, k.kept())
        self.assertIn(BUGLE, k.things())


if __name__ == "__main__":
    unittest.main()
