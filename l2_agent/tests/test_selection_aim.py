"""A buff goes to whom the server has as the target, not to the merchant of a moment ago."""

import struct
import unittest
from types import SimpleNamespace

from l2_agent.selection import MY_TARGET_SELECTED, SETTLES_S, TAKES_S, Selection, aim

ME, LARA = 268488424, 268463377


class Server:
    """Tells the client of its new target 5 ms before it has it, as ``Player.setTarget`` does."""

    def __init__(self, answers=True):
        self.now, self.target, self.answers, self.due = 0.0, LARA, answers, []
        self.position = (0, 0, 0)
        self.world = SimpleNamespace(target_id=LARA, char=SimpleNamespace(object_id=ME, radar=SimpleNamespace(entries={})))
        self.npcs, self.players, self.servitors, self.party = {LARA: 1}, {}, {}, None
        self.selection = Selection(self)

    def send(self, packet):
        self.selection.sent(packet, self.now)
        if self.answers:
            self.due = [(self.now + 0.001, "word"), (self.now + 0.006, "target")]

    def wait_until(self, predicate, timeout):
        end = self.now + timeout
        while not predicate():
            if self.now >= end:
                return False
            self.now += 0.001
            for _, what in [d for d in self.due if d[0] <= self.now]:
                if what == "word":
                    self.selection.handle(struct.pack("<BiH", MY_TARGET_SELECTED, ME, 0), self.now)
                else:
                    self.target = ME
            self.due = [d for d in self.due if d[0] > self.now]
        return True

    def idle(self, seconds):
        self.wait_until(lambda: False, seconds)


class AimTest(unittest.TestCase):
    def test_the_spell_comes_after_the_target_not_after_the_word_of_it(self):
        """2026-12-31: Might on Lara the trader in the millisecond in which the server had told of the new target."""
        s = Server()
        aim(s, ME)
        self.assertEqual((s.target, s.world.target_id), (ME, ME))
        self.assertLess(s.now, SETTLES_S + 0.05)

    def test_no_word_no_long_wait(self):
        s = Server(answers=False)  # it had this target already: the server says nothing
        aim(s, ME)
        self.assertEqual(s.world.target_id, ME)
        self.assertLess(s.now, TAKES_S + 0.05)


if __name__ == "__main__":
    unittest.main()
