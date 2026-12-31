"""
A trade request the server refuses ends at once, and "too far" has the character learn where it stands.

Run from ``l2_agent/``: ``python -m unittest tests.test_trade_request``.
"""

import struct
import time
import unittest
from types import SimpleNamespace

from l2_agent.journal import Journal
from l2_agent.mind.mind import Mind
from l2_agent.session import Session
from l2_agent.social import IN_A_STORE, TOO_FAR, Social
from l2_agent.tracking import STOP_MOVE, Tracker
from l2_client import packets

ME, OTHER, Z = 1, 7, -3168


class Server(Session):
    """The session with a server that has the character at ``really``, whatever the client thinks."""

    def __init__(self, thinks, really, other, partner_store=False):
        char = SimpleNamespace(object_id=ME, x=0, y=0, z=Z, run_spd=100, move_multiplier=1.0,
                               radar=SimpleNamespace(entries={}))
        self.world = SimpleNamespace(char=char, pos=thinks, _ignored_entries={}, dead=False)
        self.cfg, self.npcs, self.ground = SimpleNamespace(server_speed=1.0), {}, None
        self.players = {OTHER: other[:2]}
        self.tracker, self.journal = Tracker(self), Journal()
        self.trade, self.trade_request, self.system_messages, self._transaction_at = None, None, [], 0.0
        self.really, self.other, self.partner_store, self.asked, self._late = really, other, partner_store, 0, []

    def send(self, packet):
        if packet == packets.build_trade_request(OTHER):
            self.asked += 1
            far = abs(self.really[0] - self.other[0]) + abs(self.really[1] - self.other[1]) > 150
            if self.partner_store or far:
                self._late.append(lambda: self.system_messages.append((time.time(), IN_A_STORE if self.partner_store else TOO_FAR)))
            else:
                self.trade = SimpleNamespace(partner_id=OTHER)
        elif packet == packets.build_move_to_location(*self.world.pos, *self.world.pos):
            body = bytes([STOP_MOVE]) + struct.pack("<iiiii", ME, *self.really, 0)
            self._late.append(lambda: self.tracker.handle(body, time.time()))

    def pump(self, timeout=0.05):
        time.sleep(0.005)
        late, self._late = self._late, []
        for word in late:
            word()

    def wait_until(self, predicate, timeout, step=0.1):
        end = time.time() + timeout
        while not predicate() and time.time() < end:
            self.pump()
        return predicate()


class TradeRequestTest(unittest.TestCase):
    def test_too_far_on_the_same_spot(self):
        """2026-12-31 01:20: two on one spot asked each other for two minutes; the walk's last leg was never made."""
        s = Server(thinks=(0, 0, Z), really=(-300, 100, Z), other=(0, 0, Z))
        social, began = Social(s), time.time()
        self.assertFalse(social.open_trade(OTHER))
        self.assertEqual(social.trade_refused, TOO_FAR)
        self.assertEqual(s.position, (-300, 100, Z), "it knows now")
        self.assertLess(time.time() - began, 3.0)

    def test_a_partner_in_a_store_is_not_waited_for(self):
        s = Server((0, 0, Z), (0, 0, Z), (0, 0, Z), partner_store=True)
        social, began = Social(s), time.time()
        self.assertFalse(social.open_trade(OTHER))
        self.assertEqual(social.trade_refused, IN_A_STORE)
        self.assertLess(time.time() - began, 3.0)

    def test_the_mind_goes_there_and_asks_again(self):
        s, walks = Server((0, 0, Z), (-300, 100, Z), (0, 0, Z)), []

        def walk(target, arrive):
            walks.append(target)
            s.really = s.world.pos = (target.x, target.y, Z)
            s.tracker.tracks.clear()

        mind = SimpleNamespace(session=s, social=Social(s), character=SimpleNamespace(traveller=SimpleNamespace(walk=walk)),
                               _player=lambda _name: OTHER)
        mind._walk_up = lambda oid: Mind._walk_up(mind, oid)
        done = Mind._act(mind, SimpleNamespace(kind="trade_open", args={"player": "Aldric"}))
        self.assertEqual((done, len(walks), s.asked), ((True, ""), 1, 2))

    def test_where_a_player_is_on_its_way(self):
        s = Server((0, 0, Z), (0, 0, Z), (900, 0, Z))
        s.tracker._move(OTHER, (900, 0, Z), (0, 0, Z), time.time())
        self.assertEqual(s.players[OTHER], (0, 0))
        self.assertGreater(s.player_at(OTHER)[0], 800)
        self.assertIsNone(s.player_at(99))


if __name__ == "__main__":
    unittest.main()
