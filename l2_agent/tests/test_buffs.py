"""The buff reminder of the society: when, to whom, how often, and the thanks."""

import random
import unittest

from l2_agent.society.buffs import AGAIN_S, AGENT_EVERY_S, ASK, THANKS, BuffReminder

MIGHT, SHIELD = 1068, 1040


def status(buffs, party=True, play="looks for a monster", attacked=False, name="Bramwell"):
    members = [{"name": "Seliora", "class_id": 15}, {"name": "Borvik", "class_id": 54}] if party else \
        [{"name": "Borvik", "class_id": 54}]
    return {"name": name, "party": members, "play": play, "target": None, "dead": False,
            "monsters": [{"name": "Lith Guard", "attacks_me": attacked}],
            "buffs": [{"id": i, "left": left} for i, left in buffs.items()]}


def asks(text):
    return any(text == a.format(short="Sel") for a in ASK)


class BuffReminderTest(unittest.TestCase):
    def setUp(self):
        self.r = BuffReminder(random.Random(1))

    def test_a_fallen_buff_is_asked_for_and_thanked(self):
        self.assertIsNone(self.r.line("Bramwell", status({MIGHT: 900, SHIELD: 900}), 0.0))
        self.assertTrue(asks(self.r.line("Bramwell", status({SHIELD: 600}), 300.0)))
        self.assertIsNone(self.r.line("Bramwell", status({SHIELD: 590}), 310.0))  # once
        self.assertIn(self.r.line("Bramwell", status({MIGHT: 1200, SHIELD: 1200}), 330.0), THANKS)

    def test_one_that_ends_soon(self):
        self.r.line("Bramwell", status({MIGHT: 900}), 0.0)
        self.assertTrue(asks(self.r.line("Bramwell", status({MIGHT: 20}), 880.0)))

    def test_not_in_a_fight(self):
        self.r.line("Bramwell", status({MIGHT: 900}), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({}, play="fight"), 300.0))
        self.assertIsNone(self.r.line("Bramwell", status({}, attacked=True), 301.0))
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 302.0)))

    def test_no_buffer_no_asking(self):
        self.r.line("Bramwell", status({MIGHT: 900}, party=False), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({}, party=False), 300.0))

    def test_one_agent_per_buffer_and_not_too_often(self):
        for name in ("Bramwell", "Borvik"):
            self.r.line(name, status({MIGHT: 900}, name=name), 0.0)
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 300.0)))
        self.assertIsNone(self.r.line("Borvik", status({}, name="Borvik"), 310.0))  # the buffer was just told
        self.assertIsNone(self.r.line("Bramwell", status({}), 300.0 + AGENT_EVERY_S + 1))  # unanswered: waits longer
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 300.0 + AGAIN_S + 1)))

    def test_own_buffs_are_not_asked_for(self):
        self.r.line("Bramwell", status({2035: 900}), 0.0)  # a potion
        self.assertIsNone(self.r.line("Bramwell", status({}), 300.0))


if __name__ == "__main__":
    unittest.main()
