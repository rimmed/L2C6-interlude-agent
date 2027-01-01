"""
The trade talk without a server: reading WTS / WTB lines, the haggling, the society's answers and deal command, the
deal window to window (a cheat of the partner, the agent's own trick) and the attitude after it.

Run from ``l2_agent/``: ``python -m unittest tests.test_haggle``.
"""

import json
import math
import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.knowledge import Point
from l2_agent.market.deal import OFF, DirectDeal, missing, window
from l2_agent.market.places import landmark_in
from l2_agent.mind.directives import parse_command
from l2_agent.mind.port import append_line
from l2_agent.society.haggle import Haggle, adena_text, item_of, numbers, parse_offer
from l2_agent.society.market_talk import UA_NAMES, MarketTalk
from l2_agent.society.society import Society
from l2_agent.society.style import ukrainian

VALUES = {1463: 10, 1868: 100, 1870: 200, 1872: 150}
TRAITS = {"agreeableness": 0.5, "economy": 0.5, "conscientiousness": 0.5, "stability": 0.5}


def offer(text):
    return [(o.side, o.item_id, o.count, o.price) for o in parse_offer(text, {}, VALUES.get)]


class ParseTest(unittest.TestCase):
    """The players' trade lines."""

    def test_lines(self):
        self.assertEqual(offer("WTB SS D 2к"), [("wtb", 1463, 2000, None)])  # 2000 at 10 a piece: a count
        self.assertEqual(offer("продам нитки по 100"), [("wts", 1868, None, 100)])
        self.assertEqual(offer("WTS Coal x20 3.5k"), [("wts", 1870, 20, 175)])  # a price for all
        self.assertEqual(offer("куплю вугілля 180"), [("wtb", 1870, None, 180)])
        self.assertEqual(offer("WTS Animal Bone 30шт по 160"), [("wts", 1872, 30, 160)])
        self.assertEqual([o[1] for o in offer("WTS coal, нитки, кістки")], [1870, 1868, 1872])
        self.assertEqual(offer("wtb bsps d")[0][1], 3948)
        self.assertEqual(offer("kuplu nitki po 90"), [("wtb", 1868, None, 90)])
        self.assertEqual(offer("привіт усім"), [])

    def test_a_resource_word_in_the_name_of_gear(self):
        """2026-12-26: "Bone Helmet" was heard as bones, and agreed on at 142 adena."""
        for text in ("скільки хочеш за Bone Helmet? візьму 1 шт", "WTS Piece Bone Gaiters", "wtb bone helm", "Leather Boots",
                     "WTB Hard Leather Shirt", "продам Mithril Dagger", "WTS Silver Arrow", "Crystal Dagger",
                     "Recipe: Steel", "Puma Skin Shirt", "Spinebone Sword", "Claymore"):
            self.assertIsNone(item_of(text, {}), text)
        for text, item in (("wtb bone", 1872), ("WTS Animal Bone 30шт", 1872), ("bones x20 по 150", 1872),
                           ("продам кістки", 1872), ("wts leather Gludio", 1882), ("wtb haste potion", 734),
                           ("Coarse Bone Powder", 1881), ("silver nugget", 1873), ("wts crystal d", 1458),
                           ("Crystal: D-Grade", 1458), ("wtb iron ore", 1869), ("WTS Mithril Ore", 1876)):
            self.assertEqual(item_of(text, {}), item, text)

    def test_crystals_of_every_grade(self):
        for item, texts in {1458: ("кріс д", "WTS crystal d 700", "кристали D"), 1459: ("кристали с", "Crystal: C-Grade", "кристали C"),
                            1460: ("куплю кристали в 5к", "WTB crystals b", "B-grade crystals", "кристали б"),
                            1461: ("продам кристали А по 8к", "crystal: a-grade"),
                            1462: ("Crystal: S Grade", "WTS S кристали, пм", "кристали s x20")}.items():
            for text in texts:
                self.assertEqual(item_of(text, {}), item, text)
        for text in ("кристали в Діоні", "куплю кристали", "Crystal Dagger", "куплю B-речі на кристали, пм"):
            self.assertIsNone(item_of(text, {}), text)

    def test_the_goods_by_their_whole_name(self):
        goods = {45: "Bone Helmet", 33: "Hard Leather Shirt", 22: "Leather Shirt", 1882: "Leather", 1872: "Animal Bone"}
        for text, item in (("WTB Bone Helmet", 45), ("wtb hard leather shirt", 33), ("wtb leather shirt", 22),
                           ("wtb leather", 1882), ("wtb leather boots", None), ("wtb bone", 1872)):
            self.assertEqual(item_of(text, goods), item, text)
        self.assertIsNone(item_of("wtb Hard Leather Shirt", {22: "Leather Shirt"}))

    def test_an_item_is_heard_by_the_name_an_agent_says(self):
        for item_id, name in UA_NAMES.items():
            self.assertEqual(item_of(name, {}), item_id, name)

    def test_adena_text(self):
        self.assertEqual([adena_text(p) for p in (90, 1000, 2500, 1250, 1_200_000)], ["90", "1к", "2.5к", "1250", "1.2кк"])


class HaggleTest(unittest.TestCase):
    """Concessions, the limit, the agreement."""

    def haggle(self, sells=True, seed=1, **traits):
        return Haggle(sells, 1868, "нитки", 20, 130, 95, {**TRAITS, **traits}, random.Random(seed), 100)

    def test_meets_in_the_middle_never_below_the_limit(self):
        h = self.haggle()
        prices = []
        for line in ("дорого", "скинеш до 90?", "100?"):
            self.assertTrue(h.hear(line))
            prices.append(h.price)
        self.assertEqual(prices, sorted(prices, reverse=True))
        self.assertGreaterEqual(min(prices), 95)
        self.assertIn(h.status, ("open", "agreed"))
        h.hear("ок")
        self.assertEqual(h.status, "agreed")

    def test_takes_a_price_over_its_own(self):
        h = self.haggle()
        h.hear("140")
        self.assertEqual((h.status, h.price), ("agreed", 140))

    def test_far_below_the_limit_ends(self):
        h = self.haggle(conscientiousness=0.0, stability=0.0)  # impatient: 2 rounds
        h.hear("50")
        h.hear("50")
        h.hear("50")
        self.assertEqual(h.status, "failed")
        self.assertGreaterEqual(h.price, 95)

    def test_buyer_side(self):
        h = Haggle(False, 1463, "сс д", 2000, 8, 11, TRAITS, random.Random(3), 10)
        h.hear("14")
        self.assertLessEqual(h.price, 11)
        h.hear("11")
        h.hear("11")
        self.assertEqual((h.status, h.price), ("agreed", 11))

    def test_a_refusal_with_a_price_is_no_agreement(self):
        """2026-12-26: "50 шт по 150" was agreed on with a seller who had one piece and wanted 273."""
        self.assertEqual(numbers("150? ні, 273 за шт. або іді в інше місце.", 250.0)[:2], (None, 273))
        self.assertEqual(numbers("150? 40 шт", 150.0)[:2], (40, 150))
        h = Haggle(False, 1866, "замша", 50, 150, 160, {}, random.Random(1), value=250.0)
        h.hear("замша, 1 шт, по 273 за штуку")
        self.assertEqual(h.count, 1)
        h.hear("150? ні, 273 за шт. або іді в інше місце.")
        self.assertNotEqual(h.status, "agreed")
        h.hear("ок, 60 шт по 150")
        self.assertEqual((h.status, h.count), ("agreed", 1), "it has one")

    def test_ukrainian(self):
        for seed in range(20):
            h = self.haggle(seed=seed)
            for line in (h.opening(), h.hear("дорого"), h.hear("100"), h.hear("ок")):
                self.assertTrue(line is None or ukrainian(line), line)


class FakeSocial:
    """Social over a fake session: the trade window."""

    def __init__(self, s):
        self.s = s
        self.trade_asked_by = None
        self.finished = []

    trade_refused = 0

    def open_trade(self, oid):
        self.s.opened = None
        self.s.trade = SimpleNamespace(partner_id=oid, own=[], other=[], own_ok=False, other_ok=False)
        return True

    def answer_trade(self, accept):
        return self.open_trade(1)

    def put_in_trade(self, object_id, count):
        item = next(i for i in self.s.char.items if i["object_id"] == object_id)
        self.s.trade.own.append({"object_id": object_id, "item_id": item["item_id"], "count": count})
        return True

    def finish_trade(self, confirm=True, timeout=60.0):
        self.finished.append(confirm)
        self.s.trade, self.s.trade_result = None, (int(confirm), time.time())
        return True


class FakeSession:
    """A partner who puts in what ``partner`` says and presses OK when ``partner_ok``."""

    def __init__(self, partner, partner_ok=True, look_s=0.0):
        self.char = SimpleNamespace(items=[{"object_id": 11, "item_id": 1868, "count": 20},
                                           {"object_id": 12, "item_id": 57, "count": 50000}])
        self.player_info = {7: {"name": "Seliora"}}
        self.players = {7: (0.0, 0.0)}
        self.position = (10.0, 0.0, 0.0)
        self.trade, self.trade_result = None, None
        self.partner, self.partner_ok, self.look_s = partner, partner_ok, look_s
        self.sent = []
        self.opened = None

    def player_at(self, oid):
        return self.players[oid][:2] if oid in self.players else None

    def height_of(self, _oid):
        return 0

    def settle_bag(self):
        pass

    def items_of(self, item_id):
        return [i for i in self.char.items if i["item_id"] == item_id]

    def pump(self, timeout=0.05):
        t = self.trade
        if t is None:
            return
        if self.opened is None:
            self.opened = time.time()
            t.other.extend(self.partner)
        own = window(t.own)
        # the partner looks at its window after look_s: a short one it does not OK
        if self.partner_ok and time.time() - self.opened >= self.look_s:
            if self.look_s == 0.0 or own.get(1868, 0) >= 20 or own.get(57, 0) >= 2000:
                t.other_ok = True
        if t.own_ok and t.other_ok:
            self.trade, self.trade_result = None, (1, time.time())

    def wait_until(self, predicate, timeout, step=0.1):
        end = time.time() + timeout
        while not predicate() and time.time() < end:
            self.pump()
            time.sleep(0.01)
        return predicate()

    def transact(self, packet):
        self.sent.append(packet)
        if self.trade is not None:
            self.trade.own_ok = True
            self.pump()


class DealTest(unittest.TestCase):
    """Window to window: looked into before OK."""

    def deal(self, session, honesty=0.8, seed=1):
        said = []
        dd = DirectDeal(session, FakeSocial(session), honesty, random.Random(seed), lambda to, t: said.append(t))
        return dd, said

    def test_window_helpers(self):
        self.assertEqual(window([{"item_id": 57, "count": 5}, {"item_id": 57, "count": 7}]), {57: 12})
        self.assertEqual(missing({57: 10}, {57: 12, 1868: 1}), {57: 2, 1868: 1})

    def test_honest_deal(self):
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}])
        dd, _ = self.deal(s)
        result = dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5)
        self.assertEqual(result.status, "done")
        self.assertFalse(result.trick)

    def test_the_window_closes_while_it_goes_after_the_partner(self):
        """2026-12-27: the partner walked off and closed the window: an error instead of a cancelled deal."""
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 1500}])
        dd, said = self.deal(s)
        looks = []

        def beside(_oid, reach):
            if s.trade is not None and reach == deal_module.OK_RANGE:
                looks.append(reach)
                return False
            return True

        def walk(*_):
            s.trade, s.trade_result = None, (0, time.time())
            return True

        import l2_agent.market.deal as deal_module
        dd._beside, dd.walk = beside, walk
        result = dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=2)
        self.assertTrue(looks)
        self.assertEqual(result.status, "cancelled")
        self.assertFalse([t for t in said if "не вистачає" in t])

    def test_a_partner_who_closes_the_window_may_open_it_again(self):
        """2026-12-28: a buyer cancelled to put in all it owed, the seller took it for the end of 30 000 adena."""
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}], partner_ok=False)
        dd, _ = self.deal(s)
        once, tries = dd._once, []

        def first_closed(*args):
            tries.append(args)
            if len(tries) == 1:
                return deal_module.DealResult("cancelled", note=deal_module.PARTNER_CANCELLED)
            s.partner_ok = True
            return once(*args)

        import l2_agent.market.deal as deal_module
        dd._once = first_closed
        self.assertEqual(dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5).status, "done")
        self.assertEqual(len(tries), 2)

    def test_partner_short_is_not_ok(self):
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 1500}])
        dd, said = self.deal(s)
        import l2_agent.market.deal as deal_module
        old, deal_module.FIX_S = deal_module.FIX_S, 0.3
        try:
            result = dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5)
        finally:
            deal_module.FIX_S = old
        self.assertEqual(result.status, "cheated")
        self.assertTrue(any("не вистачає" in t for t in said))
        self.assertFalse(s.trade is not None and s.trade.own_ok)

    def test_both_ask_at_once(self):
        """2026-12-25 19:17: two agents asked each other for the trade, and neither looked at the other's request."""
        from l2_agent.journal import Journal
        from l2_agent.social import Social
        from l2_client import packets

        s = FakeSession([{"object_id": 99, "item_id": 1464, "count": 250}])
        s.trade_request, s.answers_in, began = None, lambda: 0.2, time.time()
        s.journal, s.world = Journal(), None

        def transact(packet):
            s.sent.append(packet)
            if packet == packets.build_trade_request(7):
                s.trade_request = (7, time.time())  # theirs crossed ours on the way
            elif packet == packets.build_answer_trade_request(True):
                s.opened, s.trade = None, SimpleNamespace(partner_id=7, own=[], other=[], own_ok=False, other_ok=False)
            elif s.trade is not None:
                s.trade.own_ok = True
                s.pump()

        s.transact = transact
        social = Social.__new__(Social)
        social.session = s
        result = DirectDeal(s, social, 0.8, random.Random(1)).run("Seliora", {}, {1464: 250}, wait_s=5.0)
        self.assertEqual(result.status, "done")
        self.assertLess(time.time() - began, 3.0)

    def test_a_partner_who_leaves_on_the_way_is_waited_for(self):
        s = FakeSession([])
        s.players[7] = (900.0, 0.0)
        dd, _ = self.deal(s)
        dd.walk = lambda *_: s.players.clear()
        result = dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=0.2)
        self.assertEqual((result.status, result.note), ("no_partner", "not in sight"))

    def test_ok_only_beside_the_partner_after_whom_it_goes(self):
        """The server cancels the trade when OK is pressed farther than 150 away."""
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}])
        dd, _ = self.deal(s)
        at_ok, transact = [], s.transact
        put = dd.social.put_in_trade

        def put_and_part(*a):
            s.players[7] = (400.0, 0.0)  # the partner fights on
            return put(*a)

        def walk(x, *_):
            s.position = (x - 50.0, 0.0, 0.0)

        dd.social.put_in_trade, dd.walk = put_and_part, walk
        s.transact = lambda p: (at_ok.append(dd._distance(7)), transact(p))
        self.assertEqual(dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5).status, "done")
        self.assertEqual(at_ok, [50.0])

    def test_nobody_asks_an_empty_spot_or_one_who_never_answers(self):
        import l2_agent.market.deal as deal_module

        class Clock:
            now = 1000.0

            def time(self):
                return self.now

        for gone, note in ((True, "the partner is gone"), (False, "the partner does not answer")):
            s, clock, asked = FakeSession([]), Clock(), []
            s.pump = lambda timeout=0.05: setattr(clock, "now", clock.now + timeout)
            dd, _ = self.deal(s)

            def open_trade(oid):
                asked.append(oid)
                clock.now += 16.0
                if gone:
                    s.players.clear()
                return False

            dd.social.open_trade, old, deal_module.time = open_trade, deal_module.time, clock
            try:
                result = dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=600.0)
            finally:
                deal_module.time = old
            self.assertEqual((result.status, result.note, len(asked)), ("no_partner", note, 1 if gone else deal_module.ASKS))
            self.assertLess(clock.now, 1130.0)

    def test_the_own_store_is_closed_for_a_deal(self):
        """The server lets nobody trade who sits in a store."""
        from l2_agent.market.desk import MarketDesk

        s, closed = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}]), []
        s.knowledge = SimpleNamespace(item_name=str)
        prices = SimpleNamespace(honesty=0.8, see=lambda *a: None, save=lambda: None)
        desk = SimpleNamespace(session=s, prices=prices, rng=random.Random(1), log=None, wear=None, _walk_to=None,
                               _sold_out=lambda *_: False, commissions=SimpleNamespace(done=lambda *a: None), close_stores=lambda: closed.append(s.trade),
                               demand=SimpleNamespace(note=lambda *a: None, save=lambda: None))
        result = MarketDesk.deal(desk, FakeSocial(s), "Seliora", {1868: 20}, {57: 2000}, wait_s=5)
        self.assertEqual((result.status, closed), ("done", [None]))

    def test_a_deal_called_off_is_not_waited_for(self):
        s = FakeSession({57: 2000})
        s.players.clear()
        t0 = time.time()
        result = DirectDeal(s, FakeSocial(s), honesty=1.0).run("Seliora", {1868: 20}, {57: 2000}, wait_s=20.0, off=lambda: True)
        self.assertEqual(result.status, "called_off")
        self.assertLess(time.time() - t0, 2.0)

    def test_nothing_goes_into_a_window_left_open_with_another(self):
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}])
        dd, _ = self.deal(s)
        old = s.trade = SimpleNamespace(partner_id=8, own=[], other=[], own_ok=False, other_ok=False)
        self.assertEqual(dd.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5).status, "done")
        self.assertEqual((old.own, dd.social.finished), ([], [False]))

    def test_sly_trick_caught_then_honest(self):
        s = FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}], look_s=0.2)
        dd, said = self.deal(s, honesty=0.0, seed=4)
        dd.trick_chance  # noqa: B018 - 0.5 at honesty 0
        import l2_agent.market.deal as deal_module
        old, deal_module.TRICK_PATIENCE_S = deal_module.TRICK_PATIENCE_S, (0.3, 0.4)
        try:
            results = [DirectDeal(FakeSession([{"object_id": 99, "item_id": 57, "count": 2000}], look_s=0.2),
                                  None, 0.0, random.Random(seed), lambda to, t: said.append(t)) for seed in range(8)]
            for d in results:
                d.social = FakeSocial(d.session)
            outcomes = [d.run("Seliora", {1868: 20}, {57: 2000}, wait_s=5) for d in results]
        finally:
            deal_module.TRICK_PATIENCE_S = old
        tricked = [r for r in outcomes if r.trick]
        self.assertTrue(tricked)
        for r in tricked:  # the partner looked: caught, then done honestly
            self.assertEqual((r.status, r.caught), ("done", True))
        self.assertTrue(any("сорі" in t or "перекину" in t for t in said))


class TownWorld:
    """Two who made a deal in one town: each walks as it is told, and sees the other from ``SIGHT`` on."""

    SIGHT = 1500.0

    def __init__(self, at, partner_at, partner_to=None):
        self.trade = None
        self.now, self.position, self.partner, self.partner_to = 0.0, at, partner_at, partner_to
        self.player_info = {7: {"name": "Kodane"}}
        self.went = []

    def player_at(self, oid):
        return self.players.get(oid)

    def height_of(self, _oid):
        return 0

    @property
    def players(self):
        near = math.hypot(self.position[0] - self.partner[0], self.position[1] - self.partner[1]) <= self.SIGHT
        return {7: self.partner} if near else {}

    def pump(self, seconds):
        self.now += seconds
        if self.partner_to is not None and self.now > 60.0:
            self.partner = self.partner_to

    def go(self, spot, stop):
        self.went.append(spot)
        for _ in range(100):
            if stop():
                return False
            d = math.hypot(spot.x - self.position[0], spot.y - self.position[1])
            if d <= 150:
                return True
            step = min(150.0, d) / d
            self.position = (self.position[0] + (spot.x - self.position[0]) * step,
                             self.position[1] + (spot.y - self.position[1]) * step, 0)
            self.pump(1.0)
        return False


class NoDealTest(unittest.TestCase):
    """2027-01-01: three of five buyers believed they had a deal with who had sent them away."""

    def test_busy_or_taking_leave(self):
        for text in ("сорі, вже з іншим домовився, пиши за 10 хв", "зараз трейджусь з іншим, напиши трохи пізніше", "давай, бувай",
                     "добре, мушу бігти, бувай", "ок, потім ще поговоримо"):
            h = Haggle(False, 1463, "сс д", 1000, 10, 16, {}, random.Random(1), 13.0, 1000)
            self.assertEqual((h.hear(text), h.status), ("", "failed"), text)

    def test_minutes_are_no_price(self):
        self.assertEqual(numbers("пиши за 10 хв", 13.0), (None, None, None))
        self.assertEqual(numbers("1000 шт по 12", 13.0)[:2], (1000, 12))

    def test_nothing_for_nothing(self):
        h = Haggle(False, 1463, "сс д", 1000, 10, 16, {}, random.Random(1), 13.0, 1000)
        h.hear("1000 шт по 0")
        self.assertNotEqual(h.status, "agreed")


class MeetTest(unittest.TestCase):
    """2026-12-26: a deal "in Dion": one at the gatekeeper, one on the market, 4,100 apart, until both had enough."""

    GATE, SQUARE = (16200, 142456, 0), (18712, 145704, 0)

    def meet(self, w, sells, place=None, heard=None, off=lambda: False, town="Dion", worth=300):
        said = []
        dd = DirectDeal(w, None, 0.8, random.Random(1), lambda to, text: said.append(text),
                        lambda x, y, _z: w.go(Point(int(x), int(y), 0), lambda: False), go=w.go)
        with mock.patch("l2_agent.market.deal.time", SimpleNamespace(time=lambda: w.now)):
            return dd._meet("Kodane", 600.0, off, place, town, heard, sells, worth), said, dd

    def test_the_buyer_goes_where_the_seller_says(self):
        aldo = landmark_in("біля складу", "Dion")
        w = TownWorld(self.GATE, (aldo.spot.x, aldo.spot.y))
        met, said, _ = self.meet(w, False, aldo)
        self.assertEqual((met, w.went[0], said), (7, aldo.spot, []))
        # named only after the buyer has set out
        w = TownWorld(self.GATE, (aldo.spot.x, aldo.spot.y))
        self.assertEqual(self.meet(w, False, None, lambda: aldo if w.now > 10 else None)[0], 7)

    def test_the_seller_stays_where_it_said_and_asks(self):
        gate = landmark_in("біля гк", "Dion")
        w = TownWorld(self.GATE, self.SQUARE)
        met, said, _ = self.meet(w, True, gate, lambda: landmark_in("я біля Lara") if w.now > 40 else None)
        self.assertEqual(met, 7, "a partner who stays elsewhere is gone to in the end")
        self.assertEqual(w.went[:2], [gate.spot, landmark_in("Lara").spot])
        self.assertGreater(w.now, 90.0)
        self.assertIn("біля гк", said[0])
        w = TownWorld(self.GATE, self.SQUARE)
        self.assertIsNone(self.meet(w, True, gate)[0])
        self.assertEqual(w.went, [gate.spot], "no walking to and fro")
        self.assertLess(w.now, 800.0)

    def test_no_way_to_the_partner(self):
        """2026-12-31: 3899 walks in four minutes, each to the partner's place at the walker's own height."""
        w, walks = TownWorld(self.GATE, (self.GATE[0] + 800, self.GATE[1])), []
        w.height_of, plain = lambda oid: -300, w.pump
        w.pump = lambda seconds: plain(min(seconds, 0.05))  # packets come all the time
        dd = DirectDeal(w, None, 0.8, random.Random(1), None, lambda *to: walks.append(to), go=w.go)
        with mock.patch("l2_agent.market.deal.time", SimpleNamespace(time=lambda: w.now)):
            self.assertIsNone(dd._meet("Kodane", 60.0, lambda: False))
        self.assertEqual(set(walks), {(self.GATE[0] + 800, self.GATE[1], -300)})
        self.assertLessEqual(len(walks), 31)

    def test_too_far_is_the_servers_message(self):
        """The module's own words for "too far" hid it: after such a refusal it waited as after any other."""
        from l2_agent.market import deal
        from l2_agent.social import TOO_FAR
        self.assertEqual(deal.TOO_FAR, TOO_FAR)

    def test_the_store_is_open_while_the_seller_waits(self):
        """2026-12-27: two kept their stores shut for 7 and 8 minutes for one who did not come."""
        gate, kept = landmark_in("біля гк", "Dion"), []
        w = TownWorld(self.GATE, self.SQUARE)
        dd = DirectDeal(w, None, 0.8, random.Random(1), None, lambda x, y, _z: w.go(Point(int(x), int(y), 0), lambda: False),
                        go=w.go, store=lambda open_: kept.append((open_, w.now)))
        with mock.patch("l2_agent.market.deal.time", SimpleNamespace(time=lambda: w.now)):
            self.assertIsNone(dd._meet("Kodane", 600.0, lambda: False, gate, "Dion", None, True, 300))
            self.assertEqual([open_ for open_, _ in kept], [True, False])
            self.assertGreater(kept[1][1] - kept[0][1], 500.0)
            kept.clear()
            dd._meet("Kodane", 600.0, lambda: False, gate, "Dion", None, False, 300)
            self.assertEqual(kept, [], "a buyer keeps none")

    def test_a_crafter_works_while_it_waits(self):
        """2026-12-31: one stood ten minutes for each of eight buyers who never came."""
        gate, spans, kept, said = landmark_in("біля гк", "Dion"), [], [], []

        def meet(lasts=True):
            w = TownWorld(self.GATE, self.SQUARE)

            def work(stop):
                began = w.now
                while not stop() and lasts:
                    w.pump(1.0)
                spans.append(w.now - began)
                return w.now > began

            dd = DirectDeal(w, None, 0.8, random.Random(1), lambda to, text: said.append(text), go=w.go,
                            walk=lambda x, y, _z: w.go(Point(int(x), int(y), 0), lambda: False),
                            store=lambda open_: kept.append(open_), bench=lambda: work)
            with mock.patch("l2_agent.market.deal.time", SimpleNamespace(time=lambda: w.now)):
                return dd._meet("Kodane", 600.0, lambda: False, gate, "Dion", None, True, 300), w.now

        self.assertIsNone(meet()[0])
        self.assertGreater(sum(spans), 500.0)
        self.assertEqual(kept, [], "no store beside the bench")
        self.assertEqual(len(spans), 1, "it asks without a pause of the work")
        self.assertEqual(len(said), 3, "it still asks where the partner is")
        spans.clear()
        self.assertIsNone(meet(lasts=False)[0])
        self.assertTrue(4 < len(spans) < 14, len(spans))  # nothing to work with: it looks now and then

    def test_nothing_named_the_town_has_a_place(self):
        w = TownWorld(self.SQUARE, (15631, 142885))
        with mock.patch("l2_agent.market.deal.landmark_for", lambda *_: landmark_in("гк", "Dion")):
            self.assertEqual(self.meet(w, False)[0], 7)

    def test_not_to_another_town_for_little(self):
        w = TownWorld(self.SQUARE, (82405, 149905))
        met, said, dd = self.meet(w, False, None, lambda: landmark_in("Randolf"), town="")
        self.assertEqual((met, w.went, dd._why), (None, [], "too far"))
        self.assertTrue(OFF.search(said[0]))


class PlaceTalkTest(unittest.TestCase):
    """The seller names the landmark, the buyer's deal goes there, "ти де?" is answered from where it stands."""

    def link(self, name, position, near=(), **market):
        return SimpleNamespace(name=name, talker=None, near=set(near), status={
            "adena": 10**6, "position": list(position), "market": {"town": "Dion", **market}})

    def agreed(self, near=(), at=(18712, 145704, 0)):
        good = {"item_id": 1870, "name": "Coal", "count": 3, "ask": 105, "least": 90, "value": 100}
        want = {"item_id": 1870, "name": "Coal", "count": 50, "bid": 110, "most": 120, "value": 100}
        seller, buyer = self.link("Kodane", at, near, goods=[good]), self.link("Arzusai", (16200, 142456, 0), wants=[want])
        market = MarketTalk(random.Random(1))
        market.start(seller, "Arzusai", "wtb", 1870, 3, None, 0.0, "Dion")
        market.start(buyer, "Kodane", "wts", 1870, None, None, 0.0, "Dion")
        said = market.names_place(seller, "Arzusai", market.whisper(seller, "Arzusai", "ок, 3 шт по 105", 1.0))
        return market, seller, buyer, said, market.agreed(seller, "Arzusai", 1.0)

    def test_both_deals_have_the_place(self):
        market, seller, buyer, said, sells = self.agreed()
        self.assertIn("біля торговця Lara, Dion", said)
        market.whisper(buyer, "Kodane", said, 2.0)
        buys = market.agreed(buyer, "Kodane", 2.0)
        for deal in (sells, buys):
            self.assertEqual((deal["args"]["town"], deal["args"]["place"]), ("Dion", "біля торговця Lara"))
            parse_command(deal)

    def test_the_buyer_hears_that_it_is_another_thing(self):
        want = {"item_id": 45, "name": "Bone Helmet", "count": 1, "bid": 20_000, "most": 25_000, "value": 22_000}
        buyer, market = self.link("BlackSmith", (18712, 145704, 0), wants=[want]), MarketTalk(random.Random(1))
        market.start(buyer, "WildRaven7", "wts", 45, None, None, 0.0, "Dion")
        self.assertIn("Bone Helmet", market.whisper(buyer, "WildRaven7", "є 1 шт кістки, по 142", 1.0))
        self.assertNotIn(("BlackSmith", "WildRaven7"), market.talks)
        market.start(buyer, "WildRaven7", "wts", 45, None, None, 2.0, "Dion")
        market.whisper(buyer, "WildRaven7", "Bone Helmet є, 1 шт, по 21000", 3.0)
        self.assertIn(("BlackSmith", "WildRaven7"), market.talks)

    def test_the_seller_without_the_thing_offers_no_other(self):
        bones = {"item_id": 1872, "name": "Animal Bone", "count": 1, "ask": 142, "least": 100, "value": 140}
        seller, market = self.link("WildRaven7", (18712, 145704, 0), goods=[bones]), MarketTalk(random.Random(1))
        self.assertIsNone(market.whisper(seller, "BlackSmith", "куплю Bone Helmet, візьму 1 шт", 1.0))

    def test_where_are_you(self):
        market, seller, buyer, said, _ = self.agreed()
        market.whisper(buyer, "Kodane", said, 2.0)
        market.agreed(buyer, "Kodane", 2.0)
        self.assertIn("Lara", market.whisper(seller, "Arzusai", "я біля гк, а ти де?", 5.0))
        self.assertIn("Lara", market.whisper(buyer, "Kodane", "ти де? не бачу тебе", 5.0), "on the way there")
        self.assertEqual(market.whisper(buyer, "Kodane", "стою біля торговця Lara", 6.0), "", "no answer to an answer")

    def test_who_sees_the_other_names_nothing(self):
        self.assertNotIn("біля", self.agreed(near=["Arzusai"])[3])

    def test_scrap_deals_name_the_place_too(self):
        piece = {"item_id": 100, "name": "Sword", "grade": "D", "count": 1, "ask": 9000, "least": 8000, "value": 9000}
        link, market = self.link("Kodane", (18712, 145704, 0), goods=[piece]), MarketTalk(random.Random(1))
        (_, line), = market.offers([link], "Crafter", "куплю D-речі на кристали, пм, Dion", 0.0)
        self.assertTrue(line)
        self.assertIn("біля торговця Lara", market.names_place(link, "Crafter", market.whisper(link, "Crafter", "ок", 1.0)))


class UsedUpTest(unittest.TestCase):
    """The seller of shots hunts on while it talks: 1887 were offered, 21 fewer were in the bag at the next word."""

    def talk(self, left):
        good = {"item_id": 1463, "name": "Soulshot: D-grade", "count": 1887, "ask": 11, "least": 10, "value": 11}
        link = SimpleNamespace(name="Smith", talker=None, near=set(), status={
            "market": {"goods": [good], "wants": []}, "position": (0, 0, 0), "players": []})
        market = MarketTalk(random.Random(1))
        market.start(link, "Player", "wtb", 1463, None, None, 0.0)
        good["count"] = left
        market.whisper(link, "Player", "11, беру", 1.0)
        return market.talks[(link.name, "Player")].haggle if (link.name, "Player") in market.talks else None

    def test_a_few_fewer_change_the_count(self):
        haggle = self.talk(1866)
        self.assertNotEqual(haggle.status, "failed")
        self.assertLessEqual(haggle.count, 1866)

    def test_nearly_all_gone_ends_it(self):
        self.assertEqual(self.talk(200).status, "failed")


class SocietyTradeTest(unittest.TestCase):
    """A player's WTB, the haggling in whispers, the deal command, the attitude after."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind = root / "mind"
        folder = self.mind / "sp"
        folder.mkdir(parents=True)
        goods = [{"item_id": 1868, "name": "Thread", "count": 20, "ask": 130, "least": 95, "value": 100}]
        (folder / "status.json").write_text(json.dumps(
            {"name": "Borvik", "class_id": 54, "level": 30, "area": "Gludin", "step": ["mind", "hold"], "party": [],
             "players": [{"name": "Seliora"}], "market": {"goods": goods, "wants": []}, "time": time.time()}))
        (folder / "events.jsonl").write_text("")
        self.society = Society(["sp"], rng=random.Random(2), root=self.mind, social_dir=root / "social",
                               persona_dir=root / "persona")
        self.now = time.time()
        self.society.step(self.now)

    def tearDown(self):
        self.dir.cleanup()

    def event(self, **e):
        append_line(self.mind / "sp" / "events.jsonl", {"id": 1, "time": self.now, **e})

    def commands(self):
        path = self.mind / "sp" / "commands.jsonl"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def step(self, dt):
        self.now += dt
        self.society.step(self.now)

    def test_wtb_haggle_deal(self):
        self.event(kind="chat", channel="trade", name="Seliora", text="WTB нитки", own=False)
        self.step(0.1)
        self.step(10)
        says = [c for c in self.commands() if c["kind"] == "say"]
        self.assertEqual(says[-1]["args"]["channel"], "whisper")
        self.assertEqual(says[-1]["args"]["to"], "Seliora")
        for text in ("дорого", "100?", "ок"):
            self.event(kind="chat", channel="whisper", name="Seliora", text=text, own=False)
            self.step(0.1)
            self.step(10)
            if any(c["kind"] == "deal" for c in self.commands()):
                break
        deal = next(c for c in self.commands() if c["kind"] == "deal")
        self.assertEqual(deal["args"]["player"], "Seliora")
        self.assertEqual(deal["args"]["give"][0]["item_id"], 1868)
        price = deal["args"]["take"][0]["count"] / deal["args"]["give"][0]["count"]
        self.assertGreaterEqual(price, 95)
        self.event(kind="deal_done", player="Seliora", status="done")
        self.step(0.1)
        link = self.society.links[0]
        self.assertGreater(link.state.relations.attitude("Seliora"), 0)

    def whispers(self, *texts):
        for text in texts:
            self.event(kind="chat", channel="whisper", name="Seliora", text=text, own=False)
            self.step(0.1)
            self.step(10)
        return [c["args"]["text"] for c in self.commands() if c["kind"] == "say" and c["args"].get("to") == "Seliora"]

    def test_after_no_deal_only_a_price_it_can_take(self):
        """2026-12-26: the model agreed for a seller to a price its haggling had just refused."""
        self.event(kind="chat", channel="trade", name="Seliora", text="WTB нитки", own=False)
        self.step(0.1)
        self.step(10)
        link, market = self.society.links[0], self.society.market
        for _ in range(8):
            said = self.whispers("30 максимум")
            if (link.name, "Seliora") in market.ended:
                break
        self.assertIn((link.name, "Seliora"), market.ended)
        self.assertEqual(self.whispers("30, останнє слово"), said, "nothing more to say to that")
        self.society._planned(link, [{"kind": "say", "args": {"channel": "whisper", "to": "Seliora", "text": "30, але не більше"}}],
                              self.now)
        self.step(10)
        self.assertEqual(self.whispers("30!"), said, "nor does the model say it")
        self.assertFalse([c for c in self.commands() if c["kind"] == "deal"])
        self.whispers("ну добре, 120")
        self.assertTrue([c for c in self.commands() if c["kind"] == "deal"])

    def test_nobody_travels_for_a_handful(self):
        """The way pays by what the player has, not by what the agent would take."""
        want = {"item_id": 1870, "name": "Coal", "count": 50, "bid": 150, "most": 210, "value": 200}
        for count, town, comes in ((2, "", False), (40, "", True), (2, "Dion", True)):
            link = SimpleNamespace(name="Trader", talker=None, status={"adena": 10**6, "market": {"wants": [want], "town": town}})
            market = MarketTalk(random.Random(1))
            (_, line), = market.offers([link], "Seliora", "продам вугілля, Dion", 0.0)
            self.assertIn("50 шт", line)
            answer = market.whisper(link, "Seliora", f"маю {count} шт вугілля, по 200", 5.0)
            self.assertEqual("відбій" not in answer, comes, (count, town, answer))
            self.assertEqual(market.active("Trader", "Seliora", 6.0) is not None or market.deals != {}, comes)

    def test_a_cheat_spoils_the_attitude(self):
        self.event(kind="deal_done", player="Shady", status="cheated")
        self.step(0.1)
        link = self.society.links[0]
        self.assertLess(link.state.relations.attitude("Shady"), -0.3)
        self.assertTrue(any(c["kind"] == "say" and "кидала" in c["args"]["text"] for c in self.commands()))


if __name__ == "__main__":
    unittest.main()
