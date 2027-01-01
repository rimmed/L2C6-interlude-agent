"""Tests of the time a crafter gives its work while the players look for its shots."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.craft.workday import LEAST_S, NO_WORK_S, WINDOW_S, WORKS_FROM, WORKS_TO, WorkDay
from l2_agent.market.desk import MarketDesk
from l2_agent.mind.mind import Mind
from l2_agent.society.party_wish import SAYS_YES_FROM, WORK_S, PartyWish


class WorkDayTest(unittest.TestCase):
    """How long it works, and what for."""

    def setUp(self):
        self.now, self.sought, self.wares = 1000.0, True, 0.0
        planner = SimpleNamespace(sought=lambda: self.sought, wares=lambda: self.wares)
        self.day = WorkDay(planner, clock=lambda: self.now)

    def test_who_does_not_care_for_trade_hardly_works(self):
        for economy, least, most in ((0.0, 0.0, 0.0), (0.2, 0.15, 0.3), (1.0, 0.7, 0.95)):
            now, worked = 0.0, 0.0
            day = WorkDay(self.day.planner, economy, lambda: now)  # noqa: B023
            for _ in range(12 * 20):
                began, calls = now, day.calls()
                now, worked = now + 300.0, worked + 300.0 * calls
                day.done("craft" if calls else "hunt", began)
            self.assertTrue(least <= worked / (20 * 3600.0) <= most, (economy, worked))

    def spend(self, step, seconds):
        began, self.now = self.now, self.now + seconds
        self.day.done(step, began)

    def test_it_works_while_the_players_look_for_its_shots(self):
        self.assertTrue(self.day.calls())
        self.sought = False
        self.assertFalse(self.day.calls())

    def test_about_half_of_the_time_in_long_pieces(self):
        worked, changes, last = 0.0, 0, True
        for _ in range(12 * 20):  # twenty hours in pieces of five minutes
            calls = self.day.calls()
            changes, last = changes + (calls != last), calls
            worked += 300.0 * calls
            self.spend("craft" if calls else "hunt", 300.0)
        self.assertTrue(WORKS_FROM - 0.05 < worked / (20 * 3600.0) < WORKS_TO + 0.05, worked)
        self.assertLess(changes, 40)  # not to the town and back all the time

    def test_the_first_minutes_are_no_whole_day(self):
        self.spend("craft", LEAST_S * WORKS_TO - 60.0)
        self.assertTrue(self.day.calls())
        self.now += WINDOW_S * 2
        self.assertEqual(self.day.share(), 0.0)

    def test_a_market_without_work_is_left_alone_for_a_while(self):
        self.day.nothing_to_do()
        self.assertFalse(self.day.calls())
        self.now += NO_WORK_S
        self.assertTrue(self.day.calls())

    def test_the_work_comes_before_the_hunt_but_not_before_its_class(self):
        weigh = self.day.weigh
        self.assertGreater(weigh("craft", 0.7), weigh("hunt", 1.0))
        self.assertGreater(weigh("craft", 0.7), weigh("market_sell", 1.0))
        self.assertEqual(weigh("change", 0.97), 0.97)
        self.wares = 1.0
        self.assertEqual(weigh("market_sell", 1.0), 1.0)  # a full shelf is sold first


class BenchTest(unittest.TestCase):
    """The work while the partner of a deal is on the way."""

    def bench(self, promised, taken=None, ready=True):
        self.done, self.lines = [], []
        order = SimpleNamespace(recipe=SimpleNamespace(product_id=1463), cost=5.0, price=9, own=False)
        bill = SimpleNamespace(taken=taken or {1458: 1}, steps=["step"]) if ready else None
        made = SimpleNamespace(runs=3, pieces=300, stopped="interrupted")
        market = SimpleNamespace(craft=SimpleNamespace(order=lambda: order, ready=lambda _order: bill),
                                 log=SimpleNamespace(write=lambda kind, **line: self.lines.append((kind, line))))
        return Character._work_beside(SimpleNamespace(
            market=market, mind=None, in_fight=False, workshop=SimpleNamespace(work=lambda steps, stop: made),
            workday=SimpleNamespace(done=lambda step, _began: self.done.append(step))), promised)

    def test_it_works_and_that_counts(self):
        self.assertTrue(self.bench({1463: 500})(lambda: False))
        self.assertEqual((self.done, self.lines[0][0], self.lines[0][1]["waiting"]), (["craft"], "craft", True))

    def test_not_with_what_it_promised_nor_without_goods(self):
        self.assertIsNone(self.bench({1458: 20}))
        self.assertIsNone(self.bench({}, ready=False))


class TripTest(unittest.TestCase):
    """From the hunt to the market, to work there."""

    def waits(self, in_town=False, spot=object(), party=False, start=object(), lacks=0, calls=True, knows=True):
        market = SimpleNamespace(market_spot=lambda: spot, saving=SimpleNamespace(
            start=lambda: start, lacks=lambda: lacks, knows=lambda: knows))
        return Character._work_waits(SimpleNamespace(
            workday=SimpleNamespace(calls=lambda: calls), market=market, session=SimpleNamespace(party=party),
            _at_market=lambda: in_town and spot is not None))

    def test_when(self):
        self.assertTrue(self.waits())
        self.assertTrue(self.waits(in_town=True, spot=None))
        self.assertTrue(self.waits(start=None, knows=False))  # it came into the game in the field and knows no prices
        for no in ({"in_town": True}, {"party": True}, {"start": None}, {"lacks": 9000}, {"calls": False}):
            self.assertFalse(self.waits(**no), no)

    def test_no_work_there(self):
        # 2026-12-31 one stood on a market that is none of its level's, set out for it and was there, for 43 minutes
        for order, there, idle in ((None, True, 1), (object(), True, 0), (object(), False, 1)):
            told = []
            player = SimpleNamespace(market=SimpleNamespace(go_to=lambda: True, craft=SimpleNamespace(order=lambda o=order: o)),
                                     _at_market=lambda t=there: t,
                                     workday=SimpleNamespace(nothing_to_do=lambda t=told: t.append(1)))
            self.assertTrue(Character._do_work_trip(player))
            self.assertEqual(len(told), idle)


class NextMarketTest(unittest.TestCase):
    """Where the way to work ends."""

    def test_a_market_of_its_level(self):
        for level, town in ((30, "Gludio"), (45, "Rune")):
            desk = SimpleNamespace(session=SimpleNamespace(position=(43700, -48900, 0), char=SimpleNamespace(level=level)))
            self.assertEqual(MarketDesk._next_market(desk), town)


class ShotsOnTest(unittest.TestCase):
    """The automatic shots after hits without one."""

    def test_not_for_the_last_odd_one(self):
        for left, fighter, on in ((1, 1, 0), (500, 1, 1), (500, 11, 0)):  # a mage's hits never carry one
            told = []
            equipment = SimpleNamespace(_shot_item=lambda: 1463, auto_shots=lambda t=told: t.append(1))
            mind = SimpleNamespace(_shots_listening=True, _unshot_hits=[1000.0] * 50, _shots_on_at=0.0,
                                   session=SimpleNamespace(item_count=lambda _i, n=left: n, char=SimpleNamespace(class_id=fighter)),
                                   character=SimpleNamespace(equipment=equipment), feed=SimpleNamespace(emit=lambda *_, **__: None))
            Mind._watch_shots(mind, 1000.0)
            self.assertEqual(len(told), on, left)


class PartyTest(unittest.TestCase):
    """The others wait for the shots it makes."""

    def test_it_joins_no_party_while_it_is_to_work(self):
        persona = SimpleNamespace(teamplay=1.0, social=1.0)
        for sought in (True, False):
            wish = PartyWish(persona)
            status = {"level": 30, "market": {"work": True, "sought": sought}}
            wish.value(status, "damage", 1000.0)
            self.assertEqual(wish.value(status, "damage", 1000.0 + WORK_S + 1) < SAYS_YES_FROM, sought)


if __name__ == "__main__":
    unittest.main()
