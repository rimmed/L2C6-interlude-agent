"""
The life with a pet: its name, its falls and its loss, the talk about it, and pets between players (``l2_agent/pets``).

Run from ``l2_agent/``: ``python -m unittest tests.test_pet_life``.
"""

import random
import re
import time
import unittest
from types import SimpleNamespace

from l2_agent.market.desk import MarketDesk
from l2_agent.market.stock import StockPolicy
from l2_agent.persona import Mood
from l2_agent.pets import quests as q
from l2_agent.pets.choice import PetChoice
from l2_agent.pets.control import PetControl
from l2_agent.pets.keeper import PetKeeper
from l2_agent.pets.life import GONE_S, PetLife
from l2_agent.pets.memory import PetMemory
from l2_agent.pets.names import FUNNY, LENGTH, PROUD, pet_name
from l2_agent.pets.taste import PetTaste
from l2_agent.pets.trade import PetTrade
from l2_agent.pets.wish import PetWish
from l2_agent.society.talker import QA, _fill, skeleton
from l2_agent.testing.books import books_for_module
from tests.test_pet_quests import player
from tests.test_pets import WOLF, WOLF_FOOD, Server, item, pet_info

COLLAR, WIND_FLUTE, TWILIGHT_FLUTE = q.WOLF_COLLAR, 3500, 3502
NOW = time.time()


def setUpModule():
    books_for_module()


def session(npc=WOLF, out=True, level=40, **info) -> Server:
    s = Server(npc, out, **info)
    s.char.level, s.char.class_id, s.adena, s.party = level, 1, 5_000_000, None
    s.item_count = lambda i: sum(x["count"] for x in s.items_of(i))
    return s


class LifeTest(unittest.TestCase):
    def life(self, s, memory=None, **traits):
        persona = player(**{"extraversion": 0.9, **traits})
        said, mood = [], Mood(persona)
        life = PetLife(PetControl.of(s), persona, mood, memory, lambda: said.append, random.Random(1))
        return life, mood, said

    def test_names_are_such_as_the_server_takes(self):
        rng = random.Random(3)
        for tries in (0, 1, 2, 3):
            for _ in range(200):
                name = pet_name(rng, 0.5, tries)
                self.assertTrue(0 < len(name) <= LENGTH and name.isalnum(), name)
        self.assertTrue(all(n.isascii() for n in PROUD + FUNNY))

    def test_who_likes_to_talk_names_it(self):
        s = session()
        life, _, _ = self.life(s)
        self.assertFalse(life.tick(NOW, calm=False))
        self.assertTrue(life.tick(NOW, calm=True))
        self.assertTrue(s.char.pet["name"])
        self.assertEqual(s.lines[-1]["kind"], "pet_named")
        self.assertFalse(life.tick(NOW + 1, calm=True))
        life.tick(NOW + 10, calm=True)
        self.assertEqual((life.brief()["name"], life.memory.own["1"]["name"]), (s.char.pet["name"],) * 2)
        quiet, _, _ = self.life(session(), extraversion=0.2)
        self.assertFalse(quiet.tick(NOW, calm=True))

    def test_a_taken_name_is_tried_otherwise_and_later(self):
        s = session()
        s.refuses = 584
        life, _, _ = self.life(s)
        self.assertEqual([life.tick(NOW + i, calm=True) for i in range(6)], [True] * 4 + [False] * 2)
        self.assertEqual(len(set(s.sent)), 4)
        self.assertTrue(life.tick(NOW + 700, calm=True))

    def test_a_fall_hurts_once_and_a_loss_more(self):
        s = session(name="Rex")
        life, mood, _ = self.life(s, stability=0.1)
        life.tick(NOW, True)
        s.world.handle(pet_info(name="Rex", dead=1), NOW)
        life.tick(NOW + 1, True)
        fell = mood.tilt
        self.assertGreater(fell, 0.1)
        life.tick(NOW + 2, True)
        self.assertEqual((mood.tilt, life.memory.own["1"]["fallen"]), (fell, 1))
        again, calm, _ = self.life(s, life.memory)
        again.tick(NOW + 3, True)
        self.assertEqual((calm.tilt, life.memory.own["1"]["fallen"]), (0.0, 1), "a new session")
        s.char.pet, s.char.items = None, s.char.items[1:]
        life.tick(NOW + 10, True)
        life.tick(NOW + 20 + GONE_S, True)
        self.assertGreater(mood.tilt, 2 * fell)
        self.assertEqual((s.lines[-1]["kind"], life.memory.own), ("pet_lost", {}))

    def test_one_that_was_sold_is_no_loss(self):
        s = session()
        life, mood, _ = self.life(s)
        life.tick(NOW, False)
        s.char.pet, s.char.items = None, []
        life.tick(NOW + 200, False)
        self.assertEqual(len(life.memory.own), 1, "the bag has not come yet")
        s.char.items = [{"object_id": 9, "item_id": 57, "count": 1}]
        life.tick(NOW + 300, False)
        life.tick(NOW + 400, False)
        self.assertEqual((life.memory.own, mood.tilt), ({}, 0.0))

    def test_every_fifth_level_is_told(self):
        s = session(name="Rex")
        life, _, said = self.life(s, extraversion=1.0)
        life.rng = SimpleNamespace(random=lambda: 0.0, choice=lambda of: of[0])
        for i, level in enumerate((18, 19, 20, 21)):
            s.char.items[0]["enchant"] = level
            life.tick(NOW + 10 * i, True)
        self.assertEqual(said, ["мій вовк вже 20 лвл"])

    def test_who_asks_gets_an_answer(self):
        s = session(name="Rex", level=17)
        life, _, _ = self.life(s)
        life.tick(NOW, True)
        words = _fill({"pet": life.brief()})
        self.assertEqual(words["pet"], "вовк, 15 лвл, звати Rex")
        self.assertIn("нема", _fill({})["pet"])

        def answers(line):
            return [lines for pattern, lines in QA if re.search(pattern, skeleton(line))]
        for line in ("як звати твого вовка?", "який у тебе пет?", "гарний дракончик", "в тебе є страйдер?"):
            self.assertIn(("{pet}",), answers(line), line)
        self.assertNotIn(("{pet}",), answers("де тут вовки?"))

    def test_the_memory_goes_through_its_data(self):
        data = {}
        memory = PetMemory(data)
        memory.ask(3)
        memory.ask(1)
        memory.seen, memory.fed = True, {27185}
        again = PetMemory(data)
        self.assertEqual((again.asked, again.seen, again.fed), ({1, 3}, True, {27185}))
        memory.seen, memory.fed = False, set()
        memory.ask_again()
        self.assertEqual(data, {})


class PartyTest(unittest.TestCase):
    def test_when_it_stays_in(self):
        s = session(level=40)
        polite, rude = PetKeeper(s, polite=0.8), PetKeeper(s, polite=0.3)
        self.assertTrue(polite.welcome(), "alone")
        s.party = SimpleNamespace(members={1: {}})
        self.assertFalse(polite.welcome())
        self.assertTrue(rude.welcome())
        s.char.level = 25
        self.assertTrue(polite.welcome())
        rude.outing = SimpleNamespace(on=True)
        self.assertFalse(rude.welcome())
        rude.outing.on = False
        self.assertTrue(rude.welcome())


class TradeTest(unittest.TestCase):
    def trade(self, s, **traits) -> PetTrade:
        persona = player(**{"agreeableness": 0.9, "conscientiousness": 0.9, "status": 0.9, "risk": 0.9, "pvp": 0.8, "progress": 0.2, **traits})
        choice = PetChoice(s, PetTaste(persona), price=lambda i: 100.0)
        return PetTrade(PetControl.of(s), choice, PetWish(s, choice.taste, Mood(persona), choice))

    def own(self, s, *things):
        s.char.items = [{"object_id": 10 + i, "item_id": item_id, "count": 1, "enchant": level} for i, (item_id, level) in enumerate(things)]

    def test_the_worth_grows_with_the_level(self):
        trade = self.trade(session())
        worth = [trade.worth(COLLAR, level) for level in (0, 15, 20, 30, 40)]
        self.assertGreater(trade.worth(4422, 55), trade.worth(WIND_FLUTE, 55), "a strider was one of those")
        self.assertEqual(worth[0], worth[1])
        self.assertEqual(worth, sorted(worth))
        self.assertEqual((trade.worth(57), trade.pluses(COLLAR, 30)), (0.0, worth[3] - worth[0]))

    def test_what_it_parts_with(self):
        s = session(out=False, level=45)
        trade = self.trade(s)
        for things, spare in ((((COLLAR, 30),), set()), (((COLLAR, 30), (WIND_FLUTE, 36)), {10}),
                              (((COLLAR, 30), (TWILIGHT_FLUTE, 36)), {11}), (((TWILIGHT_FLUTE, 45),), set()),
                              (((WIND_FLUTE, 50), (4422, 55)), {10})):
            self.own(s, *things)
            self.assertEqual(trade.spare(), spare, things)

    def test_the_market_sells_only_those(self):
        s = session(out=False, level=45)
        self.own(s, (COLLAR, 30), (WIND_FLUTE, 36))
        stock = StockPolicy({COLLAR: {"name": "Wolf Collar", "price": 0, "type": "EtcItem"},
                             WIND_FLUTE: {"name": "Flute", "price": 1000, "type": "EtcItem"}}.get)
        stock.keep = {COLLAR, WIND_FLUTE}
        stock.pets = self.trade(s).spare
        self.assertEqual([(b.object_id, b.kind, b.plus, b.part) for b in stock.batches(s.char.items)], [(10, "pet", 30, True)])

    def test_who_wants_one_pays_for_it(self):
        s = session(out=False, level=45)
        s.char.items = []
        trade = self.trade(s)
        self.assertEqual(trade.limit(TWILIGHT_FLUTE, 40), 0)
        self.assertEqual(trade.limit(COLLAR, 20), 0)
        self.assertGreater(trade.limit(WIND_FLUTE, 40), trade.limit(WIND_FLUTE))
        self.assertGreater(trade.limit(WIND_FLUTE), 0)
        self.assertEqual(trade.limit(WIND_FLUTE, 70), 0, "it would not obey")
        self.own(s, (WIND_FLUTE, 35))
        self.assertEqual(trade.limit(WIND_FLUTE), 0, "one is enough")
        self.own(s, (WIND_FLUTE, 56))
        self.assertEqual(trade.limit(WIND_FLUTE), 0, "nor another one when it wants to ride")

    def test_the_bag_is_emptied_before_one_goes(self):
        s = session(out=False, left=400)
        s.bag = (item(5, WOLF_FOOD, 7), item(6, 2505, 1, 1))
        take, sent = s.send, []

        def send(data):  # the bag stays empty once it is
            take(data)
            s.bag = tuple(item(i["object_id"], i["item_id"], i["count"], i["equipped"]) for i in s.char.pet_items or ())
            sent.append(data[2])
        s.send = s.transact = send
        self.assertTrue(self.trade(s).ready())
        self.assertIsNone(s.char.pet)
        self.assertEqual(s.bag, ())
        self.assertFalse(self.trade(session(kind=1)).ready(), "a servitor has its place")

    def test_the_store(self):
        opened = []
        desk = MarketDesk.__new__(MarketDesk)
        desk.shop = SimpleNamespace(open_sell=lambda order, title: opened.append(order) or True)
        desk.pets = SimpleNamespace(collars=lambda: {1}, ready=lambda: False)
        self.assertTrue(desk._put_up([(1, 1, 500), (2, 3, 10)], ""))
        self.assertFalse(desk._put_up([(1, 1, 500)], ""))
        desk.pets.ready = lambda: True
        self.assertTrue(desk._put_up([(1, 1, 500)], ""))
        self.assertEqual(opened, [[(2, 3, 10)], [(1, 1, 500)]])


if __name__ == "__main__":
    unittest.main()
