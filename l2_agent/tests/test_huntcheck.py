"""
The look into the bag before a hunt (``l2_agent.huntcheck``) on fakes: how much is enough, what is bought with the
adena there is, what keeps the character in town and what does not, and what its windows get.

Run from ``l2_agent/``: ``python -m unittest tests.test_huntcheck``.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent import escort, huntcheck
from l2_agent.character import Character
from l2_agent.equipment import BLESSED_SPIRITSHOTS, SOULSHOTS, SPIRITSHOTS, Equipment, shots_left
from l2_agent.huntcheck import ARROW, ESCAPE, HEALING, MANA, RAISE, SHOTS, HuntCheck
from l2_agent.knowledge import GRADED_SHOTS, Knowledge
from l2_agent.mind.mind import Mind

SOE, RAISER, LESSER, POTION, SHOT = 736, 737, 1060, 1061, 1463
PRICES = {SOE: 400, RAISER: 2000, LESSER: 90, POTION: 330, SHOT: 10}
KNIGHT, CLERIC, SORCERER = 4, 15, 12


class Bag:
    """A session of nothing but a bag, a purse and a character."""

    def __init__(self, class_id=KNIGHT, level=30, adena=1_000_000):
        self.items = {}
        self.adena = adena
        self.char = SimpleNamespace(class_id=class_id, level=level, skills=[], items=[], cur_load=0, max_load=100_000)
        self.knowledge = SimpleNamespace(item_price=lambda i: PRICES.get(i, 0), item_name=str)

    def item_count(self, item_id):
        return self.items.get(item_id, 0)


class Shop:
    """The equipment's part: what is bought goes into the bag; ``sells``: what the town's merchants have."""

    fetch_arms = staticmethod(lambda: None)

    def __init__(self, bag, sells=tuple(PRICES), shot=SHOT):
        self.bag, self.sells, self.shot = bag, set(sells), shot
        self.cfg, self.kept = SimpleNamespace(reserve=0), 0
        self.orders, self.sold = [], 0

    def _shot_item(self):
        return self.shot

    def has_merchant(self, item_id):
        return item_id in self.sells

    def stock(self, wanted):
        self.orders.append(dict(wanted))
        for item, count in wanted.items():
            if item in self.sells:
                self.bag.items[item] = self.bag.item_count(item) + count
                self.bag.adena -= PRICES[item] * count
        return {}

    def supply(self, care, gear=True, hold=None, stash=None):
        self.sold += 1
        self.bag.char.cur_load = 0
        return True


def check(bag, care=0.5, **shop):
    return HuntCheck(bag, Shop(bag, **shop), care)


class ArrowsTest(unittest.TestCase):
    """An archer runs out of arrows and stands there: nobody else sees to them."""

    BOW, ARROWS = 286, 1342

    def archer(self, **shop):
        bag = Bag(class_id=9, level=45)
        bag.char.items = [{"item_id": self.BOW, "equipped": True}]
        bag.knowledge.item = lambda i: {"type": "Weapon", "weapon_type": "BOW", "bodypart": "lrhand", "crystal_type": "C"}
        return bag, check(bag, **shop)

    def test_they_are_bought(self):
        with mock.patch.dict(PRICES, {self.ARROWS: 5}):
            bag, look = self.archer(sells=(*PRICES, self.ARROWS))
            self.assertIn(ARROW, [x.what for x in look.lacks()])
            self.assertTrue(look.prepare(0.0))
        self.assertGreaterEqual(bag.item_count(self.ARROWS), 900)
        self.assertGreater(bag.item_count(SHOT), 3000, "a bow takes several shots at once")

    def test_no_reason_to_stay_where_nobody_sells_them(self):
        bag, look = self.archer(sells=(SOE, LESSER, POTION, SHOT))
        self.assertTrue(look.prepare(0.0))
        self.assertEqual([(x.what, x.stops) for x in look.lacks()], [(ARROW, False)])

    def test_nobody_else_wants_any(self):
        self.assertNotIn(ARROW, check(Bag()).norms())


class ShotsTest(unittest.TestCase):
    """The beginner's shots fit only a weapon without a grade."""

    BEGINNER, NO_GRADE = 5789, 1835

    def equipment(self, shot):
        bag = Bag()
        bag.items = {self.BEGINNER: 3902, LESSER: 20}
        bag.storage = {}
        bag.char.death_penalty_buff_level = 0
        e = Equipment(bag, None, None, SimpleNamespace(potions_min=5, reserve=300))
        e._shot_item = lambda: shot
        return e

    def test_who_has_them_needs_no_shop(self):
        # Rabo stood at the grocer for seven minutes: a shop was needed for shots, and nothing was bought there
        self.assertEqual(self.equipment(self.NO_GRADE).need_of_shop(0.55), 0.0)

    def test_a_weapon_with_a_grade_needs_its_own(self):
        self.assertGreater(self.equipment(SHOT).need_of_shop(0.55), 0.5)
        self.assertEqual(shots_left(self.equipment(SHOT).session, SHOT), 0)


    def test_strong_potions_count_as_well_as_weak_ones(self):
        e = self.equipment(self.NO_GRADE)
        e.session.items = {self.BEGINNER: 3902, 1539: 50}
        self.assertEqual(e.need_of_shop(0.55), 0.0, "2026-12-27: with 50 greater ones a character of level 76 went for 20 lesser ones")
        e.session.items = {self.BEGINNER: 3902}
        self.assertGreater(e.need_of_shop(0.55), 0.5)

    def test_which_potion_is_bought(self):
        e = self.equipment(self.NO_GRADE)
        e.cfg.potions_buy = 20
        e.traveller = SimpleNamespace(merchant=lambda item: 7)
        e.session.char.level = 76
        self.assertEqual(e._potion(7), POTION)
        self.assertEqual(e._potion(8), LESSER, "this grocer has no better ones")
        e.session.adena = 5000
        self.assertEqual(e._potion(7), LESSER)
        e.session.adena, e.session.char.level = 1_000_000, 20
        self.assertEqual(e._potion(7), LESSER)


class PlayersShotsTest(unittest.TestCase):
    """Shots no merchant has, and shots of players before a merchant's."""

    def bag(self):
        bag = Bag()
        bag.items = {SOE: 3, POTION: 100}
        return bag

    def test_what_nobody_sells_keeps_nobody(self):
        c = check(self.bag(), sells=(SOE, RAISER, LESSER, POTION))
        self.assertTrue(c.unshot and c.only_players_have_shots())
        self.assertTrue(c.ready() and c.ready(in_town=False))
        self.assertTrue(c.prepare(1000.0))
        self.assertFalse(any(SHOT in order for order in c.equipment.orders))
        self.assertGreater(c.from_players()[SHOT], 1000)

    def test_a_merchant_has_them(self):
        c = check(self.bag())
        self.assertFalse(c.only_players_have_shots())
        self.assertNotIn(SHOT, c.from_players())

    def test_a_summoner_asks_for_its_crystals(self):
        bag = Bag(class_id=14, level=61)
        bag.items = {SOE: 3, POTION: 100, SHOT: 5000}
        bag.char.skills = [{"id": 1331, "level": 4}]
        self.assertEqual(check(bag).from_players()[1459], 51)
        bag.items[1459] = 60
        self.assertNotIn(1459, check(bag).from_players())

    def test_in_a_party_it_looks_at_the_stores_too(self):
        """The mind has another mode than ``free`` in a party, which stops the steps of the character itself."""
        stops, trips = [], []
        where = SimpleNamespace(in_vain=lambda *_: self.fail("it got some"), found=lambda _kind: None)
        market = SimpleNamespace(buy_shots=lambda shot, count, stop: stops.append(stop()) or 300, where=where,
                                 go_to=lambda town: trips.append(town) or len(trips) > 1)
        bag = self.bag()
        me = SimpleNamespace(session=bag, market=market, in_fight=False, mind=SimpleNamespace(interrupt=lambda: True, deal_waits=lambda: False), _shots_trip_at=0.0,
                             equipment=SimpleNamespace(auto_shots=lambda: None, _shot_item=lambda: SHOT),
                             hunt_check=check(bag))
        me._shots_town = lambda: "Dion"
        me._shots_for_the_party = lambda: Character._shots_for_the_party(me)
        me._deal_waits = lambda: Character._deal_waits(me)
        me._shots_of_players = lambda shot, count: Character._shots_of_players(me, shot, count)
        self.assertEqual(me._shots_of_players(SHOT, 300), 300)
        self.assertEqual(stops, [False])
        self.assertFalse(Character._do_shots(me))  # no way to the market from there
        self.assertEqual(me._shots_trip_at, 0.0)  # that was no trip: from the next place
        self.assertTrue(Character._do_shots(me))
        self.assertGreater(me._shots_trip_at, 0.0)

    def test_out_of_shots_in_the_field_it_looks_at_the_stores_first(self):
        """``resupply`` (a party's member without shots) and ``shop`` bought of the merchant before they looked.

        2027-01-02: and ``resupply`` gave the merchant what waited for players, keys to chests for 160 adena.
        """
        for kind in ("resupply", "shop"):
            done, kept = [], []
            me = SimpleNamespace(
                shots_sold_in=lambda: "", shots_looked_for_in=lambda: "", supply_market=lambda: {"hold": {6667}}, has_shopping=lambda party: True, traveller=SimpleNamespace(reach=lambda *_a, **_k: True),
                hunt_check=SimpleNamespace(shots_of_players=lambda _now, party: done.append(("players", party)),
                                           order=lambda **_: {SHOT: 10}),
                equipment=SimpleNamespace(supply=lambda *_a, **k: kept.append(k.get("hold")) or done.append("merchant") or True, stock=lambda _order: None))
            mind = SimpleNamespace(character=me, social=None, _to_town=lambda: (True, ""), _stock_shots=lambda: 0, play=None,
                                   session=SimpleNamespace(world=SimpleNamespace(dead=False), party={1: {}},
                                                           position=(0, 0, 0), adena=0))
            me.fighter = SimpleNamespace(rooms=SimpleNamespace(asked_rest=0.0))
            self.assertTrue(Mind._act(mind, SimpleNamespace(kind=kind, args={}))[0])
            self.assertEqual(done, [("players", True), "merchant"], kind)
            self.assertEqual(kept, [{6667}], kind)

    def test_a_mage_takes_the_plain_ones_when_nobody_has_blessed(self):
        """2026-12-27: a mage looked for blessed ones in three towns while plain ones were for sale."""
        plain, blessed = 2510, 3948
        asked = []
        me = SimpleNamespace(in_fight=False, _deal_waits=lambda: False, equipment=SimpleNamespace(auto_shots=lambda: None),
                             market=SimpleNamespace(buy_shots=lambda i, n, stop: asked.append((i, n)) or (600 if i == plain else 100)))
        self.assertEqual(Character._shots_of_players(me, blessed, 700), 700)
        self.assertEqual(asked, [(blessed, 700), (plain, 600)])

    def test_no_merchant_has_shots_it_goes_to_the_players_and_back(self):
        """2026-12-27: five of the seven without shots were in a party, and none of them ever went for any."""
        done = []
        me = SimpleNamespace(
            shots_sold_in=lambda: "Dion", _do_shots=lambda: done.append("players") or True, in_town=True, supply_market=dict,
            traveller=SimpleNamespace(reach=lambda spot, arrive: done.append((spot.x, spot.y, spot.z)) or True),
            hunt_check=SimpleNamespace(order=lambda **_: {}),
            equipment=SimpleNamespace(supply=lambda *_a, **_k: done.append("merchant") or True, stock=lambda _order: None))
        session = SimpleNamespace(world=SimpleNamespace(dead=False), party={1: {}}, position=(1, 2, 3), adena=0,
                                  char=SimpleNamespace(skills=[], items=[]), knowledge=None)
        mind = SimpleNamespace(character=me, social=None, play=None, session=session)
        me.fighter = SimpleNamespace(rooms=SimpleNamespace(asked_rest=0.0))
        with mock.patch("l2_agent.mind.mind.shots_in_bag", lambda _s: 900):
            ok, note = Mind._act(mind, SimpleNamespace(kind="resupply", args={}))
        self.assertTrue(ok)
        self.assertIn("Dion", note)
        self.assertEqual(done, ["players", "merchant", (1, 2, 3)])

    def test_players_come_before_the_merchant(self):
        bag, asked = self.bag(), []
        c = check(bag)

        def players(shot, count):
            asked.append((shot, count))
            bag.items[shot] = bag.item_count(shot) + 1000
            return 1000

        c.players = players
        full = c.norms()[SHOTS].full
        self.assertTrue(c.prepare(1000.0))
        self.assertEqual(asked, [(SHOT, full)])
        self.assertEqual(sum(o.get(SHOT, 0) for o in c.equipment.orders), 0 if 1000 >= c.norms()[SHOTS].leave else full - 1000)
        bag.items[SHOT] = 0
        c.prepare(1001.0)
        self.assertEqual(len(asked), 1)  # not again at once
        self.assertGreater(bag.items[SHOT], 0)  # the merchant's then

    def test_the_equipment_wants_no_shop_for_them(self):
        e = ShotsTest().equipment(SHOT)
        e.traveller = SimpleNamespace(sold_here=lambda _: False)
        self.assertEqual(e.need_of_shop(0.55), 0.0)


class UnsoldTest(unittest.TestCase):
    """``L2_UNSOLD``: the agent plays as in shops without the graded shots."""

    def test_the_lists_are_without_them(self):
        k = Knowledge.__new__(Knowledge)
        k.kb = SimpleNamespace(call=lambda method, **_: [1] if method == "sellers_of" else [{"item_id": SHOT}, {"item_id": SOE}])
        k._unavailable = ()
        with mock.patch.dict("os.environ", {"L2_UNSOLD": "shots"}):
            self.assertEqual(k.sellers_of(SHOT), [])
            self.assertEqual(k.sellers_of(SOE), [1])
            self.assertEqual(k.buylist_rows(npc_ids=[1]), [{"item_id": SOE}])
            self.assertEqual(k.buylists_of(1), [{"item_id": SOE}])
        self.assertEqual(k.sellers_of(SHOT), [1])
        self.assertEqual(GRADED_SHOTS, {i for t in (SOULSHOTS, SPIRITSHOTS, BLESSED_SPIRITSHOTS) for g, i in t.items() if g})


class NormTest(unittest.TestCase):
    """How much is enough."""

    def test_a_dungeon_a_long_hunt_and_care_ask_for_more(self):
        c = check(Bag())
        plain = c.norms()
        self.assertGreater(c.norms(dungeon=True)[SHOTS].full, plain[SHOTS].full)
        self.assertGreater(c.norms(minutes=180)[HEALING].full, plain[HEALING].full)
        self.assertGreater(check(Bag(), care=1.0).norms()[SHOTS].full, check(Bag(), care=0.0).norms()[SHOTS].full)

    def test_even_a_careless_one_has_the_least(self):
        norms = check(Bag(class_id=CLERIC), care=0.0).norms(minutes=5)
        self.assertGreaterEqual(norms[HEALING].leave, 5)
        self.assertGreaterEqual(norms[SHOTS].leave, 100)

    def test_the_role_and_the_party_decide_what_is_looked_at(self):
        self.assertNotIn(RAISE, check(Bag()).norms())
        self.assertIn(RAISE, check(Bag()).norms(party=True))
        self.assertNotIn(MANA, check(Bag()).norms(dungeon=True))
        self.assertIn(MANA, check(Bag(class_id=CLERIC)).norms(dungeon=True))

    def test_a_beginner_needs_potions_only(self):
        self.assertEqual(set(check(Bag(level=5)).norms(party=True)), {HEALING})

    def test_its_own_rate_of_shots_counts_but_not_a_burst(self):
        c = check(Bag())
        c.rate = 60.0
        self.assertEqual(c.norms()[SHOTS].full, 3600)
        c.rate = 900.0
        self.assertEqual(c.norms()[SHOTS].full, 6000)


class LeaveTest(unittest.TestCase):
    """What keeps the character in town."""

    def test_an_empty_bag_is_filled_and_then_it_leaves(self):
        bag = Bag()
        c = check(bag)
        self.assertFalse(c.ready(dungeon=True, party=True))
        self.assertTrue(c.prepare(1000.0, dungeon=True, party=True))
        self.assertEqual(c.lacks(dungeon=True, party=True), [])
        self.assertEqual(bag.item_count(SOE), 3)
        orders = len(c.equipment.orders)
        self.assertTrue(c.prepare(1001.0, dungeon=True, party=True))
        self.assertEqual(len(c.equipment.orders), orders, "nothing more to buy")

    def test_its_own_heavy_things_do_not_keep_it_in_town(self):
        """2026-12-27: a warlock with the gear and the shots of its lost level in the bag found no way out of Giran."""
        for load, leaves in ((55_000, True), (70_000, False)):
            bag = Bag()
            c = check(bag)
            bag.char.cur_load = load
            c.equipment.supply = lambda *a, **k: True  # nothing of it is for sale
            self.assertEqual(c.prepare(1000.0), leaves, load)
        bag = Bag()
        c = check(bag)
        bag.char.cur_load = 55_000
        c.equipment.supply = lambda *a, **k: True
        c.prepare(1000.0)
        bag.char.cur_load = 62_000
        self.assertTrue(c.burdened(), "loot on top of it")

    def test_the_least_of_everything_comes_before_the_full_stock(self):
        bag = Bag(adena=16_000)
        c = check(bag)
        self.assertTrue(c.prepare(1000.0))
        self.assertGreaterEqual(bag.adena, 0)
        norms = c.norms()
        self.assertGreaterEqual(bag.item_count(POTION), norms[HEALING].leave)
        self.assertGreaterEqual(bag.item_count(SHOT), norms[SHOTS].leave)
        self.assertGreaterEqual(bag.item_count(SOE), 1)

    def test_who_has_no_adena_leaves_as_it_is(self):
        c = check(Bag(adena=50))
        self.assertTrue(c.ready())
        self.assertTrue(all(not lack.affordable for lack in c.lacks()))

    def test_what_no_merchant_has_keeps_nobody(self):
        bag = Bag(class_id=CLERIC)
        c = check(bag)
        self.assertTrue(c.prepare(1000.0, dungeon=True))
        self.assertEqual([lack.what for lack in c.lacks(dungeon=True)], [MANA])

    def test_a_town_without_the_goods_does_not_keep_it_for_ever(self):
        c = check(Bag(), sells=(SHOT, SOE))
        self.assertFalse(c.prepare(1000.0))
        self.assertFalse(c.prepare(1010.0))
        self.assertTrue(c.prepare(1020.0), "after two tries it goes with what it has")
        self.assertEqual(len(c.equipment.orders), 2)
        self.assertFalse(c.prepare(1020.0 + huntcheck.AGAIN_S), "and tries again later")

    def test_a_heavy_bag_is_emptied_first(self):
        bag = Bag()
        bag.char.cur_load = 62_000
        c = check(bag)
        self.assertTrue(c.prepare(1000.0))
        self.assertEqual(c.equipment.sold, 1)

    def test_it_buys_no_more_than_it_can_carry(self):
        bag = Bag()
        bag.char.max_load = 4_000
        c = check(bag)
        weight = sum(huntcheck._weight(i) * n for i, n in c.order(minutes=600).items())
        self.assertLessEqual(weight, huntcheck.LOAD_MOST * 4_000)

    def test_out_on_the_ground_only_being_out_of_it_sends_it_home(self):
        bag = Bag()
        c = check(bag)
        norms = c.norms()
        bag.items.update({POTION: norms[HEALING].back, SHOT: norms[SHOTS].back})
        bag.char.cur_load = 62_000
        self.assertTrue(c.ready(in_town=False))
        self.assertFalse(c.ready())
        bag.items[SHOT] = 0
        self.assertFalse(c.ready(in_town=False))
        self.assertNotIn(ESCAPE, [lack.what for lack in c.lacks(in_town=False)])

    def test_the_brief_names_what_is_short(self):
        brief = check(Bag()).brief()
        self.assertFalse(brief["ready"])
        self.assertEqual({lack["what"] for lack in brief["lacks"]}, {HEALING, SHOTS, ESCAPE})


class WindowsTest(unittest.TestCase):
    """The windows beside it get their potions by trade."""

    def setUp(self):
        self.bag = Bag()
        self.window = SimpleNamespace(account="buf", session=Bag())
        pilot = SimpleNamespace(buffers=lambda: [self.window], trading=None)
        self.escort = escort.Escort.__new__(escort.Escort)
        self.escort.session, self.escort.pilot = self.bag, pilot

    def test_a_window_gets_what_can_be_spared(self):
        self.bag.items[POTION] = 18
        self.assertEqual(self.escort.potions_needed(self.window), {POTION: 8})
        self.assertEqual(self.escort.potions_wanted(), 7)
        self.window.session.items[LESSER] = 6
        self.assertEqual(self.escort.potions_needed(self.window), {})
        self.assertEqual(self.escort.potions_wanted(), 0)

    def test_the_main_character_buys_them_with_its_own(self):
        c = check(self.bag)
        given = []

        def supply():
            for item, n in self.escort.potions_needed(self.window).items():
                self.bag.items[item] -= n
                self.window.session.items[item] = n
                given.append(n)

        self.escort.supply = supply
        c.escort = self.escort
        self.assertTrue(c.prepare(1000.0))
        self.assertEqual(sum(given), escort.POTIONS_TOP)
        self.assertGreaterEqual(self.bag.item_count(POTION), c.norms()[HEALING].leave)


if __name__ == "__main__":
    unittest.main()
