"""When a quest of the second class calls the character away from other work (:meth:`Character._called_away`)."""
import time
import unittest
from types import SimpleNamespace

from l2_agent.character import Character, Option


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


class ClassQuestCalls(unittest.TestCase):
    """When the quest of the first class wants the character for itself."""

    def calls(self, due=True, second_class=0, saving=False, fear=0.0, failures=None, passed=(0, 0.0), fists=False) -> bool:
        c = SimpleNamespace(_career_due=lambda: due, _wants_fists=lambda: fists,cfg=SimpleNamespace(second_class=second_class), career=SimpleNamespace(due=lambda: due),
                            failures=failures or {}, _quest_calls=(0.0, False), _quest_passed=passed, _saving=lambda: saving, _fear=lambda: fear)
        return Character.class_quest_calls(c)

    def test_it_calls(self):
        self.assertTrue(self.calls())
        self.assertTrue(self.calls(failures={"career": (1.0, time.time())}))
        for why in ({"due": False}, {"second_class": 43}, {"saving": True}, {"fear": 2.0},
                    {"failures": {"career": (2.0, time.time())}}):
            self.assertFalse(self.calls(**why), why)
        self.assertTrue(self.calls(due=False, fists=True))  # the weapon for it comes first

    def test_not_while_the_player_would_rather_hunt(self):
        career, hunt = Option(("career",), 0.74), Option(("hunt",), 1.0)
        c = SimpleNamespace(_quest_passed=(0, 0.0))
        after = lambda *steps, options=(hunt, career): [Character._note_passed(c, list(options), s) for s in steps] and \
            self.calls(passed=c._quest_passed)
        self.assertTrue(after(("hunt",)))
        self.assertTrue(after(("career",), ("hunt",), ("market_sell",)))
        self.assertFalse(after(("hunt",)))
        c._quest_passed = 0, time.time() - 1.0  # it looked for a party meanwhile
        self.assertTrue(after(("market_sell",)))
        self.assertTrue(after(("hunt",), ("hunt",), options=(hunt,)))  # the quest was not open
        self.assertFalse(after(("hunt",), ("hunt",)))
        self.assertTrue(after(("career",)))


class DeathsAtTheQuest(unittest.TestCase):
    """2026-12-30: 20 deaths in the Elven Ruins at levels 20-26, one after the other."""

    def character(self, level, proof=False):
        c = SimpleNamespace(cfg=SimpleNamespace(second_class=0), state=SimpleNamespace(quest_slow={}), _career_deaths=[],
                            session=SimpleNamespace(char=SimpleNamespace(level=level)), fighter=SimpleNamespace(deaths=0))
        c.career = SimpleNamespace(due=lambda: True, has_proof=lambda: proof, weapon=lambda: 0,
                                   profession=SimpleNamespace(quest_id=408))
        return c

    def go(self, c, dies=True, moves=False):
        def advance():
            c.fighter.deaths += dies
            return moves
        c.career.advance = advance
        return Character._do_career(c)

    def test_after_two_it_waits_two_levels(self):
        c = self.character(21)
        self.go(c)
        self.assertTrue(Character._career_due(c), "one may be bad luck")
        self.go(c)
        self.assertFalse(Character._career_due(c))
        c.session.char.level = 22
        self.assertFalse(Character._career_due(c))
        c.session.char.level = 23
        self.assertTrue(Character._career_due(c))

    def test_what_it_brought_counts(self):
        c = self.character(21)
        for moves in (False, True, False):
            self.go(c, dies=not moves, moves=moves)
        self.assertTrue(Character._career_due(c))

    def test_with_the_proof_it_does_not_wait(self):
        c = self.character(21, proof=True)
        self.go(c)
        self.go(c)
        self.assertTrue(Character._career_due(c))


if __name__ == "__main__":
    unittest.main()
