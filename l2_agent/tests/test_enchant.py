"""
Enchanting (:mod:`l2_agent.enchant`): the rules against the server's own files, reading a scroll, and gear that counts its
pluses. The server here answers as ``RequestEnchantItem.java`` does.

Run from ``l2_agent/``: ``python -m unittest tests.test_enchant``.
"""

import random
import re
import struct
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.enchant import enchanter, rules
from l2_agent.enchant.enchanter import BROKEN, RAISED, REFUSAL, RESET, Enchanter
from l2_agent.gear import GearRater
from l2_agent.journal import Journal
from l2_client import packets

SERVER = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude"
DATA = SERVER / "dist/game/data"


def item(item_id, type_="Weapon", bodypart="rhand", grade="D", weapon_type="SWORD", **stats):
    return {"item_id": item_id, "name": f"item {item_id}", "type": type_, "bodypart": bodypart, "crystal_type": grade,
            "weapon_type": weapon_type if type_ == "Weapon" else None, "armor_type": None, "for_npc": None, "price": 100000.0,
            "is_magic_weapon": False, "crystal_count": 101, "stats": stats}


SWORD, BETTER, BOW, ROBE, RING, SHIELD, C_SWORD, GLOVES = range(1, 9)
ITEMS = {SWORD: item(SWORD, pAtk=92.0, mAtk=54.0), BETTER: item(BETTER, pAtk=95.0, mAtk=54.0),
         BOW: item(BOW, bodypart="lrhand", weapon_type="BOW", pAtk=150.0),
         ROBE: item(ROBE, "Armor", "onepiece", pDef=90.0), RING: item(RING, "Armor", "rfinger;lfinger", mDef=20.0),
         SHIELD: item(SHIELD, "Armor", "lhand"), C_SWORD: item(C_SWORD, grade="C", pAtk=120.0),
         GLOVES: item(GLOVES, "Armor", "gloves", pDef=20.0)}
WP_D, AM_D = rules.PLAIN["D"]
WP_D_BLESSED = rules.BLESSED["D"][0]


class ServerRules(unittest.TestCase):
    """The tables here are those of the server."""

    def test_the_scrolls(self):
        told = {int(e.get("id")): e for e in ET.parse(DATA / "EnchantItemData.xml").getroot().iter("enchant")}
        self.assertEqual(set(told), set(rules.SCROLLS))
        kinds = {}
        for path in (DATA / "stats/items").glob("*.xml"):
            for m in re.finditer(r'<item id="(\d+)"[^>]*>(.*?)</item>', path.read_text(encoding="utf-8"), re.S):
                if int(m[1]) in told:
                    kinds[int(m[1])] = re.search(r'name="etcitem_type" val="(\w+)"', m[2])[1]
        for item_id, scroll in rules.SCROLLS.items():
            self.assertEqual(told[item_id].get("targetGrade"), scroll.grade)
            never = scroll.fails == rules.NEVER
            self.assertEqual((told[item_id].get("maxEnchant"), told[item_id].get("bonusRate")),
                             (None, "100") if never else (str(rules.HIGHEST), None))
            self.assertEqual(kinds[item_id].endswith("_WP"), scroll.weapon, item_id)
            if not never:
                self.assertEqual(kinds[item_id].startswith("BLESS"), scroll.fails == rules.RESETS)

    def test_the_chances(self):
        groups = {g.get("name"): {c.get("enchant"): float(c.get("chance")) for c in g.iter("current")}
                  for g in ET.parse(DATA / "EnchantItemGroups.xml").getroot().iter("enchantRateGroup")}
        for name, safe in (("ARMOR_GROUP", rules.SAFE), ("FIGHTER_WEAPON_GROUP", rules.SAFE), ("MAGE_WEAPON_GROUP", rules.SAFE),
                           ("FULL_ARMOR_GROUP", rules.SAFE_WHOLE)):
            self.assertEqual(groups[name][f"0-{safe - 1}"], 100.0)
            self.assertEqual(groups[name][f"{safe}-15"], rules.CHANCE * 100)
        scroll = rules.SCROLLS[AM_D]
        self.assertEqual([rules.chance(scroll, ITEMS[ROBE], p) for p in (0, 3, 4, 15, 16)], [1.0, 1.0, 0.66, 0.66, 0.0])
        self.assertEqual(rules.chance(scroll, ITEMS[GLOVES], 3), 0.66)

    def test_which_piece(self):
        self.assertTrue(rules.fits(rules.SCROLLS[WP_D], ITEMS[SWORD]))
        for piece in (C_SWORD, RING):
            self.assertFalse(rules.fits(rules.SCROLLS[WP_D], ITEMS[piece]))

    def test_what_a_plus_adds(self):
        self.assertEqual([rules.added(ITEMS[SWORD], p, False) for p in (0, 3, 5)], [0.0, 6.0, 14.0])
        self.assertEqual(rules.added(ITEMS[BOW], 4, False), 20.0)
        self.assertEqual(rules.added(ITEMS[C_SWORD], 3, True), 9.0)
        self.assertEqual([rules.added(ITEMS[GLOVES], p, False) for p in (3, 6)], [3.0, 12.0])
        self.assertEqual(rules.added(ITEMS[SHIELD], 6, False), 0.0)
        java = (SERVER / "java/org/l2jmobius/gameserver/model/stats/functions/FuncEnchant.java").read_text()
        self.assertNotIn("SHIELD_DEFENCE", java)


class FakeServer:
    """A session with the server's side of enchanting behind it."""

    def __init__(self, *bag, lucky=True, refuses=()):
        self.char = SimpleNamespace(items=[], class_id=0, level=40, skills=[], private_store_type=0)
        for n, (item_id, kw) in enumerate(bag, 100):
            self.char.items.append({"item_id": item_id, "object_id": n, "count": 1, "equipped": 0, "enchant": 0, **kw})
        self.knowledge = SimpleNamespace(item=ITEMS.get, item_name=str)
        self.world, self.trade = SimpleNamespace(dead=False), None
        self.journal, self.listeners, self.system_messages = Journal(), [], []
        self.lucky, self.refuses, self.active, self.silent, self.sent = lucky, refuses, None, False, []

    def entry(self, oid):
        return next((i for i in self.char.items if i["object_id"] == oid), None)

    def idle(self, _seconds):
        pass

    def wait_until(self, predicate, _timeout, _step=0.1):
        return bool(predicate())

    def send(self, data):
        self.sent.append(data[2])
        if self.silent:
            return
        if data[2] == packets.GameClientPacket.USE_ITEM:
            scroll = self.entry(struct.unpack_from("<i", data, 3)[0])
            if self.active is None:
                self.active = scroll["object_id"]
                for hear in self.listeners:
                    hear(bytes([0x6F]) + struct.pack("<i", scroll["item_id"]), time.time())
        elif data[2] == packets.GameClientPacket.REQUEST_ENCHANT_ITEM:
            piece, scroll, self.active = self.entry(struct.unpack_from("<i", data, 3)[0]), self.entry(self.active), None
            if piece is None or scroll is None or piece["item_id"] in self.refuses:
                self.system_messages.append((time.time(), 423 if piece is None else 355))
                return
            scroll["count"] -= 1
            if not scroll["count"]:
                self.char.items.remove(scroll)
            if piece["enchant"] < 3 or self.lucky:
                piece["enchant"] += 1
            elif rules.SCROLLS[scroll["item_id"]].fails == rules.RESETS:
                piece.update(enchant=0, equipped=0)
            else:
                self.char.items.remove(piece)


class ReadingAScroll(unittest.TestCase):
    """:class:`Enchanter` against that server."""

    def read(self, server, scroll=0, piece=1):
        reader = Enchanter(server, random.Random(1))
        return reader, reader.read(server.char.items[scroll], server.char.items[piece])

    def test_a_plus_more(self):
        server = FakeServer((WP_D, {"count": 2}), (SWORD, {"equipped": 1}))
        reader, result = self.read(server)
        self.assertEqual((result, server.char.items[1]["enchant"], server.char.items[0]["count"]), (RAISED, 1, 1))
        self.assertEqual(reader.read(*server.char.items), RAISED)
        self.assertEqual(server.char.items[0]["enchant"], 2)

    def test_broken_and_reset(self):
        for scroll, expected, left in ((WP_D, BROKEN, 0), (WP_D_BLESSED, RESET, 1)):
            with self.subTest(expected):
                server = FakeServer((scroll, {}), (SWORD, {"enchant": 3}), lucky=False)
                self.assertEqual(self.read(server)[1], expected)
                self.assertEqual(len(server.char.items), left)

    def test_refused_once_is_not_tried_again(self):
        server = FakeServer((WP_D, {}), (SWORD, {}), refuses=(SWORD,))
        reader, result = self.read(server)
        self.assertEqual((result, reader.refused), (REFUSAL, {SWORD}))
        sent = len(server.sent)
        self.assertEqual(reader.read(*server.char.items), REFUSAL)
        self.assertEqual(len(server.sent), sent)

    def test_not_sent_at_all(self):
        """Of another grade, or with a store open: the scroll stays."""
        server = FakeServer((WP_D, {}), (C_SWORD, {}), (SWORD, {}))
        self.assertEqual(self.read(server)[1], REFUSAL)
        server.char.private_store_type = 1
        self.assertEqual(self.read(server, piece=2)[1], REFUSAL)
        self.assertEqual(server.sent, [])

    def test_a_scroll_left_open_is_cancelled_first(self):
        server = FakeServer((AM_D, {}), (WP_D, {}), (SWORD, {}))
        server.active = 100
        self.assertEqual(self.read(server, 1, 2)[1], RAISED)
        self.assertEqual(server.entry(100)["count"], 1)

    def test_silence(self):
        server = FakeServer((WP_D, {}), (SWORD, {}))
        server.silent = True
        with mock.patch.object(Journal, "write") as written:
            self.assertEqual(self.read(server)[1], "")
        self.assertEqual((written.call_args[0][0]["kind"], written.call_args[0][0]["status"]), ("enchant", "failed"))
        self.assertEqual(enchanter.judge(None, BROKEN, {}), ("ok", ""))


class GearCountsPluses(unittest.TestCase):
    """:class:`~l2_agent.gear.GearRater` sees how far a piece is enchanted."""

    def test_a_plus_six_is_not_put_away_for_a_little_better_one(self):
        server = FakeServer((SWORD, {"equipped": 1, "enchant": 6}), (BETTER, {}))
        rater = GearRater(server)
        self.assertEqual(rater.best_in_bag(), {})
        server.char.items[0]["enchant"] = 0
        self.assertEqual(rater.best_in_bag()["weapon"]["item_id"], BETTER)
        server.char.items[1].update(item_id=SWORD, enchant=1)  # of two alike the enchanted one
        self.assertEqual(rater.best_in_bag()["weapon"]["enchant"], 1)
        self.assertEqual(rater.worn()["weapon"], 92.0)


if __name__ == "__main__":
    unittest.main()
