"""When a quest of the second class calls the character away from other work (:meth:`Character._called_away`)."""
import unittest
from types import SimpleNamespace

from l2_agent.character import Character


def character(due: list[bool], second_class: int = 43):
    """A character whose career is due as ``due[0]`` says."""
    c = SimpleNamespace(cfg=SimpleNamespace(second_class=second_class), career=SimpleNamespace(due=lambda: due[0]))
    c._career_calls = lambda: Character._career_calls(c)
    return c


class CalledAway(unittest.TestCase):
    """Work gives way to a quest that becomes due, not to one the character left for the work."""

    def test_becomes_due(self):
        """Set aside at the start, open again later."""
        due = [False]
        called = Character._called_away(character(due))
        self.assertFalse(called())
        due[0] = True
        self.assertTrue(called())

    def test_due_already(self):
        """The hunt was chosen over the quest: it is not broken off."""
        self.assertFalse(Character._called_away(character([True]))())

    def test_no_second_class(self):
        """An ordinary character is never called."""
        due = [False]
        called = Character._called_away(character(due, second_class=0))
        due[0] = True
        self.assertFalse(called())


if __name__ == "__main__":
    unittest.main()
