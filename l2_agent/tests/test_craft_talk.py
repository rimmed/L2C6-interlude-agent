"""
The talk about work (:mod:`l2_agent.society.craft_talk`): the ads, the requests, the fee agreed on in whispers, and what an
agent's market remembers of it. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_craft_talk``.
"""

import random
import time
import unittest
from types import SimpleNamespace

from l2_agent.market.crafters import KnownCrafters
from l2_agent.mind.directives import parse_command
from l2_agent.society.craft_talk import craft_side, fee_of, named_in
from l2_agent.society.market_talk import MarketTalk
from l2_agent.society.router import TRADE, classify
from tests.test_craft_shop import BOOTS_RECIPE, Workshops
from tests.test_crafter import BOOTS, SKIN, CrafterCase

NAME = "Leather Boots"
CRAFT = {"item_id": BOOTS, "name": NAME, "fee": 6200, "rate": 100}


def link(name, economy=0.5, **market):
    return SimpleNamespace(name=name, status={"market": {"town": "Dion", "on_market": True, **market}}, near=(),
                           talker=SimpleNamespace(trait=lambda n: economy if n == "economy" else 0.5))


class WordsTest(unittest.TestCase):
    def test_what_a_line_is(self):
        for text, side in (("хто скрафтить Leather Boots? мати мої, Dion", "asks"), ("шукаю крафтера на Leather Boots", "asks"),
                           ("hto skraftyt Leather Boots?", "asks"), ("WTB craft Leather Boots", "asks"), ("craft Leather Boots?", "asks"),
                           ("крафчу Leather Boots, мати ваші, Dion", "offers"), ("скрафчу Leather Boots за 6.2к", "offers"),
                           ("куплю сталь на крафт", ""), ("WTS Leather Boots", ""), ("йду качатись", "")):
            self.assertEqual(craft_side(text), side, text)
        for text in ("хто скрафтить Leather Boots?", "крафчу Leather Boots, мати ваші", "шукаю крафтера на Leather Boots, мати є"):
            self.assertEqual(classify(text)[0], TRADE, text)

    def test_what_it_names(self):
        names = {1: NAME, 2: "Great Sword"}
        self.assertEqual(named_in("крафчу Leather Boots, Great Sword 60%, мати ваші, Dion", names), [(1, None), (2, 60)])
        self.assertEqual((fee_of("скрафчу Leather Boots за 6.2к, мати твої"), fee_of("крафчу Leather Boots")), (6200, None))


class TalkTest(unittest.TestCase):
    def setUp(self):
        self.talk = MarketTalk(random.Random(3))

    def test_the_ads(self):
        crafter, seeker = link("Ann", crafts=[CRAFT]), link("Bob", seeks={"item_id": BOOTS, "name": NAME, "most": 9000, "ask": True})
        heard = {who.name: [t for i in range(200) if (t := self.talk.crafts.shout(who, 60.0 * i))] for who in (crafter, seeker)}
        self.assertTrue(6 <= len(heard["Ann"]) <= 14)
        self.assertTrue(all(craft_side(t) == "offers" and NAME in t and "Dion" in t for t in heard["Ann"]))
        self.assertTrue(4 <= len(heard["Bob"]) <= 11)
        self.assertTrue(all(craft_side(t) == "asks" and NAME in t for t in heard["Bob"]))
        self.assertFalse(any(self.talk.crafts.shout(link("Cid", crafts=[CRAFT], on_market=False), 60.0 * i) for i in range(99)))

    def test_one_crafter_answers_and_opens_its_store(self):
        ann, eve = link("Ann", crafts=[CRAFT]), link("Eve", crafts=[{**CRAFT, "fee": 9000}])
        (who, line), = self.talk.offers([ann, eve, link("Bob")], "Zed", "хто скрафтить Leather Boots? мати мої", 10.0)
        self.assertEqual((who.name, fee_of(line), craft_side(line)), ("Ann", 6200, "offers"))
        self.assertTrue(self.talk.concerns(ann, "Zed", "ок", 11.0))
        self.assertTrue(self.talk.speaks(ann, "Zed", "5к і роблю", 11.0))
        self.assertIn("6.2к", self.talk.whisper(ann, "Zed", "ок", 12.0))
        command = self.talk.agreed(ann, "Zed", 12.0)
        self.assertEqual((command["kind"], command["args"]["item_id"], command["args"]["fee"]), ("shop_craft", BOOTS, 6200))
        parse_command(command)
        self.assertIsNone(self.talk.agreed(ann, "Zed", 12.0))

    def test_the_fee_is_haggled_over(self):
        ann = link("Ann", crafts=[CRAFT])
        self.talk.whisper(ann, "Zed", "скрафтиш Leather Boots?", 10.0)
        first = self.talk.whisper(ann, "Zed", "а за 2к скрафтиш?", 11.0)
        self.assertIsNone(self.talk.agreed(ann, "Zed", 11.0))
        self.assertIn("к", first)
        self.talk.whisper(ann, "Zed", "дорого, 3к", 12.0)
        self.talk.whisper(ann, "Zed", "ок", 13.0)
        fee = self.talk.agreed(ann, "Zed", 13.0)["args"]["fee"]
        self.assertTrue(0.69 * 6200 <= fee < 6200)

    def test_two_agents_come_to_terms(self):
        for economy, most, agree in ((0.3, 9000, True), (0.9, 9000, True), (0.9, 5000, True), (0.5, 1000, False)):
            talk = MarketTalk(random.Random(5))
            ann = link("Ann", crafts=[CRAFT])
            bob = link("Bob", economy, seeks={"item_id": BOOTS, "name": NAME, "most": most, "ready": True})
            (_, line), = talk.offers([ann], "Bob", "хто скрафтить Leather Boots?", 0.0)
            command = None
            for t in range(1, 8):
                line = talk.whisper(bob, "Ann", line, float(t))
                line = line and talk.whisper(ann, "Bob", line, float(t))
                command = command or talk.agreed(ann, "Bob", float(t))
                if not line:
                    break
            self.assertLess(t, 7, "they talk without end")
            self.assertEqual(command is not None, agree, (economy, most))
            if agree:
                self.assertLessEqual(command["args"]["fee"], most)

    def test_trade_lines_are_no_work(self):
        ann = link("Ann", crafts=[CRAFT])
        self.assertIsNone(self.talk.crafts.offers([ann], "Zed", "куплю Leather Boots", 1.0))
        self.assertIsNone(self.talk.crafts.whisper(ann, "Zed", "привіт", 1.0))


class HearTest(CrafterCase):
    def desk(self, bag):
        world = Workshops()
        world.recipes = lambda ids=None, item_ids=None, products=None: (
            list(world.rows) if ids is None and item_ids is None and products is None else Workshops.recipes(world, ids, item_ids, products))
        desk = self.crafter(bag, world=world)
        desk.order_out()
        return desk

    def says(self, desk, text, name="Ann"):
        desk.session.chat = [{"time": time.time() + 1.0, "name": name, "text": text, "own": False, "channel": "trade"}]
        desk._heard_at = 0.0
        desk.hear()

    def test_a_customer_remembers_who_makes_what(self):
        desk = self.desk({SKIN: 20})
        desk.craft = desk.service = None
        self.says(desk, "крафчу Leather Boots, мати ваші, Dion")
        ann, = desk.crafters.all()
        self.assertEqual((ann.name, ann.town, list(ann.fees)), ("Ann", "Dion", [BOOTS_RECIPE["id"]]))
        self.assertGreater(ann.fees[31], 1000)  # a guess
        self.says(desk, "скрафчу Leather Boots за 4.2к, мати твої, Dion")
        self.assertEqual(desk.crafters.met["Ann"].fees[31], 4200)
        desk.orders.better = lambda i: 0.2 if i == BOOTS else 0.0
        desk.orders.look_again()
        self.assertEqual((desk.seeks()["ready"], desk.seeks()["ask"]), (True, False))

    def test_a_crafter_hears_what_is_wanted(self):
        desk = self.desk({})
        desk.session.recipe_books = {True: {20, 31}}
        self.says(desk, "хто скрафтить Leather Boots? мати мої, Dion", "Zed")
        self.assertTrue(desk.demand.asked(BOOTS))
        self.assertIn(BOOTS, [c["item_id"] for c in desk.crafts()])

    def test_a_promise_goes_onto_the_list(self):
        desk = self.desk({})
        desk.session.recipe_books = {True: {20, 31}}
        desk.service.promise(BOOTS, 1300)
        first = desk.service.offers()[0]
        self.assertEqual((first.recipe.id, first.fee), (31, 1300))
        desk.service.clock = lambda: time.time() + 7200.0
        self.assertNotEqual(next(o for o in desk.service.offers() if o.recipe.id == 31).fee, 1300)

    def test_what_a_store_showed_stays(self):
        known = KnownCrafters()
        known.seen("Ann", "Dion", {31: 5000}, 200)
        known.heard("Ann", "", {31: 7000, 20: 300})
        self.assertEqual((known.met["Ann"].fees, known.met["Ann"].town, known.met["Ann"].max_mp), ({31: 5000, 20: 300}, "Dion", 200))


if __name__ == "__main__":
    unittest.main()
