"""
What a party is gathered for (``society.outing``): the questions a leader asks of its members, and a kind of outing added
beside the hunt and the clan's.

Run from ``l2_agent/``: ``python -m unittest tests.test_outing``.
"""

import random
import re
import unittest

from l2_agent.society.ads import GATHERS, Ad
from l2_agent.society.outing import HuntOuting, Outing, Requirement
from l2_agent.society.party_finder import PartyFinder, Say
from tests.test_party_search import persona


def count(text):
    found = re.search(r"\d+", text)
    return None if found is None else int(found[0]) >= 21


class Cave(HuntOuting):
    """Whoever goes along brings 21 stones."""

    kind = "cave"
    title = "печеру"

    def asks(self):
        return Requirement("stones", ("скільки в тебе каменів?",), count, ("сорі, треба 21",))

    def answer(self, name, text):
        return "маю 30" if "скільки в тебе каменів" in text else None

    def joins(self, ad, now):
        return ad.goal == "cave:2"


class OutingTest(unittest.TestCase):
    def finder(self, name="Me"):
        f = PartyFinder(persona(teamplay=1.0), random.Random(1))
        f.outings = (Cave(f), *f.outings)
        f.told({"name": name, "level": 40, "party": [], "time": 10.0}, "dps")
        return f

    def gathering(self):
        f = self.finder()
        f._begin_party(10.0)
        f.outing = f.outings[0]
        return f

    def said(self, f):
        out, f._out = f._out, []
        return [o.text for o in out if isinstance(o, Say)]

    def whisper(self, f, name, text, now):
        return f.event({"kind": "chat", "channel": "whisper", "name": name, "text": text}, now)

    def test_who_has_it_is_invited(self):
        f = self.gathering()
        self.whisper(f, "Kora", "візьмеш у паті? 41 хіл", 10.0)
        self.assertEqual(self.said(f), ["скільки в тебе каменів?"])
        self.assertFalse(f.promised)
        self.whisper(f, "Kora", "та десь 25", 12.0)
        self.assertEqual(list(f.promised), ["Kora"])

    def test_who_has_too_little_is_told(self):
        f = self.gathering()
        self.whisper(f, "Kora", "візьмеш у паті? 41 хіл", 10.0)
        self.said(f)
        self.whisper(f, "Kora", "15", 12.0)
        self.assertEqual((self.said(f), list(f.promised)), (["сорі, треба 21"], []))

    def test_an_agent_answers_the_question(self):
        f = self.finder()
        self.assertTrue(self.whisper(f, "Kora", "скільки в тебе каменів?", 10.0))
        self.assertEqual(self.said(f), ["маю 30"])

    def test_an_ad_is_judged_by_its_own_kind(self):
        f = self.finder()
        for author, goal in (("Hunter", ""), ("Small", "cave:1"), ("Great", "cave:2")):
            f.ads.heard(Ad(author, GATHERS, 9.0, low=38, high=42, goal=goal))
        self.assertEqual({a.author for a in f._fitting(10.0)}, {"Hunter", "Great"})

    def test_a_usual_hunt_asks_nothing(self):
        f = self.finder()
        self.assertIsNone(f.outing.asks())
        self.assertIs(Outing(f).moves("empty", 0.0), None)


if __name__ == "__main__":
    unittest.main()
