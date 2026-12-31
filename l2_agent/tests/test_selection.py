"""
``l2_agent.selection``: the client's target is the server's, whoever clicked.

Run from ``l2_agent/``: ``python -m unittest tests.test_selection``.
"""

import random
import struct
import unittest
from types import SimpleNamespace

from l2_agent.dialog import Talker
from l2_agent.journal import Journal
from l2_agent.market.browse import ShopBrowser
from l2_agent.mind.healer import HealerPlay
from l2_agent.selection import ANSWER_S, MY_TARGET_SELECTED, TARGET_UNSELECTED, Selection, SETTLES_S
from l2_agent.session import Session
from l2_agent.travel import LED_AWAY_TIMES, Traveller
from l2_client import packets

ME, MERCHANT, MOB, OTHER, MATE, ITEM = 1, 20, 30, 31, 40, 50
SHIELD = 1040


class Server(Session):
    """A session whose server keeps the target as the real one does, and says on whom each cast goes."""

    def __init__(self):
        entries = {oid: {"object_id": oid, "x": 0, "y": 0, "z": 0} for oid in (MOB, OTHER)}
        char = SimpleNamespace(object_id=ME, x=0, y=0, z=0, radar=SimpleNamespace(entries=entries))
        self.world = SimpleNamespace(char=char, pos=(0, 0, 0), target_id=0, sitting=False, dead=False)
        self.tracker = SimpleNamespace(tracks={})
        self.npcs = {oid: SimpleNamespace(object_id=oid, npc_id=7, x=50, y=0, z=0) for oid in (MERCHANT, MOB, OTHER)}
        self.players, self.servitors, self.party = {MATE: (10, 0)}, {}, None
        self.journal, self.selection = Journal(), Selection(self)
        self.conn = SimpleNamespace(send=self.arrives)
        self.shops, self.store_list, self.dialog = {MATE: {"x": 10, "y": 0, "name": "Gnom"}}, None, None
        self.encoder = SimpleNamespace(_cooldown_until={})
        self.aimed, self.casts = 0, []

    def arrives(self, packet):
        kind, oid = packet[2], struct.unpack_from("<i", packet, 3)[0] if len(packet) >= 7 else 0
        if kind == packets.GameClientPacket.ACTION and oid != ITEM:
            self.aimed = oid
        elif packet == packets.build_use_skill(SHIELD):
            self.casts.append(self.aimed)

    def wait_until(self, predicate, timeout, step=0.1):
        return predicate()


def healer(s):
    h = HealerPlay.__new__(HealerPlay)
    h.session, h._cast_at, h.casts, h._knows = s, {}, {}, lambda _skill: True
    return h


def person(oid):
    return {"id": oid, "me": oid == ME, "at": (10, 0, 0), "hp": 1.0}


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.s = Server()
        self.healer = healer(self.s)

    def test_a_buff_on_itself_after_a_talk_with_a_merchant(self):
        """2026-12-31 08:02:20: Shield, Mental Shield and Focus went to the merchant Poesia."""
        self.assertTrue(self.healer._cast(SHIELD, person(ME), 100.0))
        talker = Talker.__new__(Talker)
        talker.session = self.s
        talker.open(self.s.npcs[MERCHANT])
        self.assertEqual(self.s.aimed, MERCHANT)
        self.assertTrue(self.healer._cast(SHIELD, person(ME), 200.0))
        self.assertEqual(self.s.casts, [ME, ME])

    def test_a_spell_waits_until_the_click_has_taken(self):
        """2026-12-31 11:50:16.733: the server cast Focus on the merchant and took the click after it."""
        waited, idle = [], []
        self.s.idle = idle.append

        def wait_until(on, timeout):
            waited.append(on())
            self.s.selection.handle(bytes([MY_TARGET_SELECTED]) + struct.pack("<ih", ME, 0), 100.0)
            waited.append((on(), len(self.s.casts)))
            return True

        self.s.wait_until = wait_until
        self.healer._cast(SHIELD, person(ME), 100.0)
        self.assertEqual((waited, self.s.casts, self.s.world.target_id), ([False, (True, 0)], [ME], ME))
        self.assertEqual(idle, [SETTLES_S], "the word comes a moment before the target")

    def test_a_buff_on_itself_after_a_look_into_a_store(self):
        self.healer._cast(SHIELD, person(ME), 100.0)
        browser = ShopBrowser.__new__(ShopBrowser)
        browser.session = self.s
        browser.look(MATE)
        self.assertEqual(self.s.aimed, MATE)
        self.healer._cast(SHIELD, person(ME), 200.0)
        self.assertEqual(self.s.casts, [ME, ME])

    def test_the_right_target_is_not_clicked_again(self):
        """A second click on a player is a walk after it, one on a monster a blow."""
        self.healer._cast(SHIELD, person(MATE), 100.0)
        sent = []
        self.s.conn.send = sent.append
        self.healer._cast(SHIELD, person(MATE), 200.0)
        self.assertEqual(sent, [packets.build_use_skill(SHIELD)])

    def test_the_fight_forgets_a_target_somebody_else_clicked_away(self):
        self.s.send(packets.build_action(MOB, 0, 0, 0))
        self.s.world.target_id = MOB
        self.s.send(packets.build_action(ITEM, 5, 5, 0))
        self.assertEqual(self.s.world.target_id, MOB, "loot is picked up, not aimed at")
        self.s.send(packets.build_attack_request(MOB, 0, 0, 0))
        self.assertEqual(self.s.world.target_id, MOB)
        self.s.send(packets.build_action(MERCHANT, 0, 0, 0))
        self.assertEqual(self.s.world.target_id, 0)

    def test_the_server_has_the_last_word(self):
        said = lambda pid, oid: bytes([pid]) + struct.pack("<ihi", oid, 0, 0)  # noqa: E731
        for body, now, left in ((said(MY_TARGET_SELECTED, MOB), 100.0, MOB), (said(TARGET_UNSELECTED, OTHER), 100.0, MOB),
                                (said(TARGET_UNSELECTED, ME), 100.0, 0), (said(MY_TARGET_SELECTED, MERCHANT), 100.0, 0),
                                (said(MY_TARGET_SELECTED, MERCHANT), ANSWER_S / 2, MOB)):
            self.s.world.target_id, self.s.selection._clicked_at = MOB, 0.0
            self.s.selection.handle(body, now)
            self.assertEqual(self.s.world.target_id, left, (body[0], now))


class LedAwayTest(unittest.TestCase):
    def test_a_house_the_server_leads_away_from_is_given_up(self):
        """2026-12-31: aden128 went to and fro in Dion, 20 walks of 25 s for one merchant."""
        s, walks = SimpleNamespace(position=(500, 0, 0), knowledge=SimpleNamespace(npc_name=str)), []
        s.distance = lambda _x, _y: 2000.0
        t = Traveller.__new__(Traveller)
        t.session, t.rng, t.walk = s, random.Random(1), lambda *_a, **_k: walks.append(1)
        self.assertFalse(t._walk_around(SimpleNamespace(npc_id=7, x=0, y=0, z=0)))
        self.assertEqual(len(walks), LED_AWAY_TIMES)
        walks.clear()
        s.distance = lambda _x, _y: 200.0
        self.assertFalse(t._walk_around(SimpleNamespace(npc_id=7, x=0, y=0, z=0)))
        self.assertEqual(len(walks), 16, "beside it, it tries every side")


if __name__ == "__main__":
    unittest.main()
