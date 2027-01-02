"""
The quests whose tokens are traded for scrolls (:mod:`l2_agent.enchant.sources`): the table against the scripts, the choice
of a trade, a round with a fake quest runner.

Run from ``l2_agent/``: ``python -m unittest tests.test_enchant_sources``.
"""

import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.enchant import rules
from l2_agent.enchant.sources import ADENA, ScrollSources, read_table
from l2_agent.enchant.wish import ScrollWish
from l2_agent.kb import Rates
from l2_agent.kbservice.bestiary import SCROLL_SOURCES, Bestiary
from l2_agent.session import parse_links

QUESTS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/scripts/quests"
TABLE = json.loads(SCROLL_SOURCES.read_text())
WP_D, AM_D = rules.PLAIN["D"]


class Session:
    def __init__(self, **bag):
        self.bag = {int(k[1:]): n for k, n in bag.items()}
        self.knowledge = SimpleNamespace(npc_name=str, scroll_sources=lambda make: make(TABLE))

    @property
    def adena(self):
        return self.bag.get(ADENA, 0)

    def item_count(self, i):
        return self.bag.get(i, 0)

    def wait_until(self, check, timeout):
        return check()

    def idle(self, s):
        pass


def choice(risk=0.5, scroll=6000.0, uses=()):
    return SimpleNamespace(taste=SimpleNamespace(persona=SimpleNamespace(risk=risk)), uses=lambda s: list(uses),
                           sells_for=lambda i: scroll * (8 if i in (WP_D,) else 1) if i in rules.SCROLLS else 100.0)


class Runner:
    """Gives ``pace`` tokens a hunt; an NPC takes the needs of the trade whose path was followed."""

    def __init__(self, session, quest, pace=40, reason="timeout", starts=True):
        self.s, self.quest, self.pace, self.reason, self.starts = session, quest, pace, reason, starts
        self.taken, self.asked, self.hunts, self.traded = {}, [], 0, []
        self.book = SimpleNamespace(facts=lambda i: SimpleNamespace(id=i, name=str(i)))
        self.talker = self

    def refresh(self):
        return self.taken

    def advance(self, npc, facts):
        self.asked.append(npc)
        if self.starts:
            self.taken = {facts.id: 1}
        return object()

    def hunt_spread(self, facts, until, timeout, max_deaths):
        self.hunts += 1
        i = self.quest.tokens[0]
        self.s.bag[i] = self.s.item_count(i) + self.pace
        return SimpleNamespace(reason="done" if until() else self.reason)

    def _page(self):
        return SimpleNamespace(links=[SimpleNamespace(command=f"bypass Script Q {e}.htm") for t in self.quest.trades for e in t.path])

    def open(self, npc, facts):
        self.npc, self.walked = npc, ()
        self._settle()
        return self._page()

    def follow(self, link):
        self.walked += (re.search(r"(\S+)\.htm", link.command)[1],)
        self._settle()
        return self._page()

    def _settle(self):
        for t in self.quest.trades:
            if t.npc == self.npc and t.path == self.walked:
                i = self.quest.tokens[0]
                self.traded.append(t)
                self.s.bag[i] = 0 if t.all_of else self.s.bag[i] - t.needs
                self.s.bag[ADENA] = self.s.adena + 1000


class TableTest(unittest.TestCase):
    def test_sources_are_in_the_scripts(self):
        for quest_id, q in TABLE["quests"].items():
            (java,) = QUESTS.glob(f"Q00{quest_id}_*/*.java")
            text = java.read_text()
            pages = "".join(p.read_text() for p in java.parent.glob("*.htm"))
            for number in (q["start"], *q["tokens"], *map(int, q["gives"]), *(t["npc"] for t in q["trades"])):
                self.assertRegex(text, rf"\b{number}\b", quest_id)
            for event in {e for t in q["trades"] for e in t["path"]}:
                self.assertIn(f"{event}.htm", pages)
            for t in q["trades"]:
                self.assertAlmostEqual(sum(p for p, _ in t["out"]), 1.0, places=2)
                for _, got in t["out"]:
                    for item in got:
                        self.assertRegex(text, rf"\b{item}\b")

    def test_a_link_never_closed_does_not_hide_the_next(self):
        page = '<a action="bypass Script Q 30291-05.htm">Thanks<a><br><a action="bypass Script Q 30291-07.htm">Reward?</a>'
        self.assertEqual([(lk.command[-8:-4], lk.text) for lk in parse_links(page)], [("1-05", "Thanks"), ("1-07", "Reward?")])

    def test_served(self):
        served = Bestiary().scroll_sources()["quests"]
        rates = Rates.load()
        self.assertAlmostEqual(served["365"]["gives"]["20836"], 0.36 * rates.quest_kills)
        self.assertEqual(served["365"]["trades"][0]["out"], [[1.0, {"57": 1600 * rates.quest_adena}]])
        self.assertEqual(served["660"]["trades"][1]["out"][1][1]["956"], 1)


class TradeTest(unittest.TestCase):
    def setUp(self):
        self.quests = read_table(TABLE)

    def sources(self, session=None, **kw):
        session = session or Session(i57=100_000)
        return ScrollSources(session, None, choice(**kw))

    def test_an_ordinary_player_takes_the_sure_adena(self):
        for quest_id in (365, 660):
            best = self.sources().trade(self.quests[quest_id])
            self.assertEqual(best.path, self.quests[quest_id].trades[0].path)

    def test_a_scroll_worth_much_makes_the_lottery_better(self):
        best = self.sources(uses=[400_000.0]).trade(self.quests[660])
        self.assertFalse(best.all_of)

    def test_a_gambler_plays_earlier(self):
        plays = [risk for risk in (0.1, 0.5, 1.0) if not self.sources(risk=risk, scroll=9000.0).trade(self.quests[660]).all_of]
        self.assertEqual(plays, [1.0])

    def test_only_what_the_tokens_are_enough_for(self):
        self.assertIsNone(self.sources().trade(self.quests[660], 44))
        poor = ScrollSources(Session(i57=10), None, choice(uses=[1e7]))
        self.assertEqual(poor.trade(self.quests[365], 5).npc, 30095)  # no adena for Collob

    def test_liked_by_what_it_brings(self):
        s = self.sources()
        self.assertEqual(s.liked(1, 1000.0), 0.0)
        self.assertGreater(s.liked(365, 1500.0), s.liked(660, 1500.0))
        self.assertLess(s.liked(365, 1500.0), 0.31)


class RoundTest(unittest.TestCase):
    def setUp(self):
        self.quests = read_table(TABLE)

    def go(self, quest_id, session=None, stop=lambda: False, uses=(), **kw):
        session = session or Session(i57=1000)
        runner = Runner(session, self.quests[quest_id], **kw)
        sources = ScrollSources(session, runner, choice(uses=uses))
        return sources.run(quest_id, lambda: False, stop, 900.0), runner, session

    def test_takes_hunts_and_sells(self):
        result, runner, s = self.go(365)
        self.assertEqual((result, runner.asked, runner.hunts, [t.npc for t in runner.traded]), ("paused", [30095], 1, [30095]))
        self.assertEqual(s.item_count(5873), 0)

    def test_too_few_tokens_wait(self):
        result, runner, s = self.go(660)
        self.assertEqual((result, runner.traded, s.item_count(8074)), ("paused", [], 40))
        self.assertEqual(self.go(660, s)[1].traded, [self.quests[660].trades[0]])

    def test_lottery_until_the_tokens_are_gone(self):
        result, runner, s = self.go(660, pace=520, uses=[400_000.0] * 9)
        self.assertEqual(result, "paused")
        self.assertTrue(runner.traded and not any(t.all_of for t in runner.traded))

    def test_not_taken_not_reached_called_away(self):
        self.assertEqual(self.go(365, starts=False)[0], "refused")
        self.assertEqual(self.go(365, pace=0, reason="no spawn")[0], "stuck")
        result, runner, _ = self.go(365, stop=lambda: True)
        self.assertEqual((result, runner.traded), ("paused", []))


class HopesTest(unittest.TestCase):
    def test_a_poor_one_hunts_for_scrolls_too(self):
        c = choice(uses=[9000.0])
        c.session, c.value = Session(), lambda i: 6000.0
        self.assertEqual(ScrollWish(c).hopes()[AM_D], 7200)
        c.uses = lambda s: []
        self.assertEqual(ScrollWish(c).hopes(), {})


if __name__ == "__main__":
    unittest.main()
