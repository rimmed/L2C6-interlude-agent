"""The gestures the mind may send stay in the range the server takes (2..13); any other id gets the character kicked."""

import unittest

from l2_agent.mind.directives import GESTURES


class GestureRangeTest(unittest.TestCase):
    """The ids of the gestures."""

    def test_every_gesture_is_one_the_server_takes(self):
        self.assertTrue(all(2 <= g <= 13 for g in GESTURES.values()), GESTURES)


if __name__ == "__main__":
    unittest.main()
