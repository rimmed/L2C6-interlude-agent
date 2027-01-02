"""
Two dwarves of one player: what each of them makes, what they make and bring one another
(:mod:`l2_agent.craft.circle`, :mod:`l2_agent.roster.supply`). No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_two_dwarves``.
"""

import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.craft.circle import ANY, COMMON, FRESH_S, TOP, TOP_FROM, CraftCircle, CraftRole, Smith
from l2_agent.craft.recipes import Recipe
from l2_agent.pilot import Pilot
from l2_agent.roster.supply import AGAIN_S, Supply, TakePlay
from l2_agent.session import SessionConfig
from l2_agent.store import file_record
from tests.recipe_bench import Bench
from tests.test_gear_craft import CHAIN, COKES, DEVOTION, ENCHANTED, HEMP, MOLD, PARTS, RECIPES, SILVER, GearCase
from tests.test_recipe_shelf import Shop

NOW = 1_000_000.0


class Folder(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.now = NOW

    def circle(self, account, path="one.json"):
        return CraftCircle(account, file_record(self.dir / "circle" / path), lambda ids: [Recipe.of(RECIPES[i]) for i in ids],
                           lambda: self.now)


class RoleTest(unittest.TestCase):
    def test_alone_or_young_they_make_anything(self):
        self.assertIs(CraftRole.of(70, []), ANY)
        self.assertIs(CraftRole.of(40, [30]), ANY)
        self.assertIs(CraftRole.of(70, [70]), ANY)

    def test_the_older_makes_the_top_gear(self):
        self.assertIs(CraftRole.of(60, [30]), TOP)
        self.assertIs(CraftRole.of(30, [60]), COMMON)
        self.assertGreater(TOP.weight("S"), TOP.weight("D"))
        self.assertGreater(COMMON.weight(""), COMMON.weight("A"))


class CircleTest(Folder):
    def test_what_the_other_one_told(self):
        a, b = self.circle("a"), self.circle("b")
        self.assertEqual((a.others(), a.maker(MOLD), a.needs()), ([], None, {}))
        b.tell(Smith("b", level=60, craft=7, recipes=[34], needs={HEMP: 15}, at=self.now))
        self.assertEqual([s.account for s in a.others()], ["b"])
        self.assertEqual((a.maker(MOLD).id, a.maker(HEMP), a.needs()), (34, None, {HEMP: 15}))
        self.assertEqual((b.others(), b.maker(MOLD), b.needs()), ([], None, {}))
        self.assertIs(a.role(30), COMMON)

    def test_what_was_handed_is_needed_no_more(self):
        a, b = self.circle("a"), self.circle("b")
        b.tell(Smith("b", adena=10, needs={HEMP: 15, MOLD: 1}, at=self.now))
        a.handed("b", {HEMP: 5, MOLD: 1}, 100)
        self.assertEqual((b.record == a.record, a.needs(), a.others()[0].adena), (True, {HEMP: 10}, 110))

    def test_one_not_played_for_long_is_not_counted_on(self):
        a, b = self.circle("a"), self.circle("b")
        b.tell(Smith("b", recipes=[34], at=self.now))
        self.now += FRESH_S + 1
        self.assertEqual(a.others(), [])

    def test_a_damaged_file(self):
        a = self.circle("a")
        file = self.dir / "circle" / "one.json"
        file.parent.mkdir()
        file.write_text("[{")
        self.assertEqual(a.others(), [])
        file.write_text('[{"account": "b", "needs": {}, "unknown": 1}]')
        self.assertEqual(a.others(), [])


class Pair(GearCase):
    """A dwarf at its desk whose other one told ``smith``."""

    def dwarf(self, bag, book):
        desk = self.smith(bag, book=book, level=3, world=Shop())
        desk.session.conn = SimpleNamespace(character_name="Mine")
        return desk

    def pair(self, bag, book, room=2, **smith):
        desk = self.dwarf(bag, book)
        CraftCircle("other", desk.files.circle).tell(Smith("other", name="Other", craft=3, room=room, position=[1, 2, 3],
                                              at=desk.craft.circle.clock(), **smith))
        return desk


class PartsTest(Pair):
    def test_the_parts_the_other_one_makes_need_no_place(self):
        alone = self.dwarf({9034: 1, 9028: 1, 9029: 1}, {44})
        self.assertEqual([r.id for r in alone.craft.recipe_choice().learn], [28, 29, 34])
        books = alone.craft.places.value.of([Recipe.of(RECIPES[i]) for i in (44, *PARTS)])
        saved = books.total({44, *PARTS}) - books.total({44})
        self.assertGreater(saved, 0.0)
        two = self.pair({}, {44}, recipes=[34, 28, 29])
        books = two.craft.places.value.of([Recipe.of(RECIPES[i]) for i in (44, *PARTS)])
        self.assertLess(books.total({44, *PARTS}) - books.total({44}), saved / 2)

    def test_it_asks_the_other_one_and_not_the_players(self):
        alone, two = self.dwarf({}, {44}), self.pair({}, {44}, recipes=[34])
        self.assertIn(MOLD, alone.craft.gear_goods())
        self.assertNotIn(MOLD, two.craft.gear_goods())
        two.craft.tell()
        told = two.craft.circle.record.load()
        mine = next(r for r in told if r["account"] != "other")
        self.assertEqual((mine["recipes"], mine["needs"]), ([44], {str(MOLD): 1, str(HEMP): 15}))

    def test_it_makes_what_the_other_one_lacks(self):
        bag = {HEMP: 5, COKES: 5, SILVER: 10}
        self.assertIsNone(self.dwarf(bag, (34, 44)).craft.order())
        order = self.pair(bag, (34, 44), needs={MOLD: 1}).craft.order()
        self.assertEqual((order.recipe.product_id, order.runs, order.own), (MOLD, 1, True))

    def test_gear_the_other_one_wants_is_made_though_nobody_buys_it(self):
        alone, two = self.dwarf({}, (44, *PARTS)), self.pair({}, (44, *PARTS), needs={DEVOTION: 1})
        for desk in (alone, two):
            desk.craft.demand.chance = lambda *_: 0.0
        self.assertIsNone(alone.craft.next_gear())
        self.assertEqual(two.craft.next_gear()[0].product_id, DEVOTION)
        self.assertIn(CHAIN, two.craft.wants())

    def test_it_looks_for_the_recipe_of_what_the_other_one_wants(self):
        alone, two = self.dwarf({}, PARTS), self.pair({}, PARTS, needs={DEVOTION: 1})
        self.assertNotIn(9044, alone.craft.lacking())
        self.assertGreater(two.craft.lacking()[9044], 1)

    def test_what_it_made_for_the_other_one_is_not_sold(self):
        self.assertEqual(self.pair({MOLD: 1}, (34,), needs={MOLD: 1}).craft.keeps().get(MOLD), 1)

    def test_what_both_need_stays(self):
        desk = self.pair({MOLD: 1, CHAIN: 4}, (44, *PARTS), needs={MOLD: 1})
        self.assertNotIn(MOLD, desk.craft.goods_for(desk.craft.circle.others()[0]))
        desk = self.pair({MOLD: 2, CHAIN: 4}, (44, *PARTS), needs={MOLD: 1})
        self.assertEqual(desk.craft.goods_for(desk.craft.circle.others()[0]).get(MOLD), 1)

    def test_a_recipe_without_a_place_goes_to_the_other_one(self):
        for room, brought in ((2, True), (0, False)):
            desk = self.pair({9044: 1, 9045: 1}, PARTS, room=room)
            desk.session.storage = {"dwarf_recipes": len(PARTS) + 3}  # one place
            crowded = desk.craft.recipe_choice().crowded
            self.assertEqual(len(crowded), 1)
            self.assertGreater(desk.craft.recipe_choice().passed, 0)
            goods = desk.craft.goods_for(desk.craft.circle.others()[0])
            self.assertEqual(crowded[0].item_id in goods, brought)
            self.assertEqual(crowded[0].item_id in desk.craft.spare_recipes(), not brought)


class BooksTest(unittest.TestCase):
    def test_two_earn_more_than_one_and_share_the_recipes(self):
        bench = Bench()
        self.addCleanup(bench.doCleanups)
        for levels, server, least in (((36, 28), 25, 1.5), ((60, 36), 40, 1.3), ((70, 40), 55, 1.0), ((70, 40), 70, 1.0)):
            (alone, both), books = bench.pair(levels, server)
            self.assertGreater(both, least * alone, (levels, server))
            if max(levels) >= TOP_FROM:
                self.assertLess(len(books[0] & books[1]), 5)


class HandoverTest(Pair):
    def handover(self, bag, reach=True, given=True, up=True, **smith):
        desk = self.pair(bag, (34,), **smith)
        s = desk.session
        s.cfg = SimpleNamespace(account="mine")
        s.wait_until = lambda cond, _s: cond()
        c = SimpleNamespace(session=s, market=desk, rng=random.Random(1), cfg=SimpleNamespace(state_dir=desk.files.store.root),
                            traveller=SimpleNamespace(reach=mock.Mock(return_value=reach)))
        self.pilot = Pilot([])
        self.windows = []

        def window(login, **_):
            w = SimpleNamespace(account=login.account, up=up, error="", state="down")
            self.windows.append(w)
            return w

        self.give = mock.Mock(return_value=given)
        for name, by in (("Window", window), ("Escort", lambda *_: SimpleNamespace(give=self.give))):
            p = mock.patch(f"l2_agent.roster.supply.{name}", by)
            p.start()
            self.addCleanup(p.stop)
        self.now = NOW
        return Supply(c, desk.craft.circle, self.pilot, {"other": SessionConfig(account="other")}, lambda: self.now)

    def test_brings_what_is_needed(self):
        h = self.handover({MOLD: 1}, needs={MOLD: 1, HEMP: 15}, adena=500_000)
        self.assertTrue(h.go())
        self.give.assert_called_once_with(self.windows[0], 0, 0, {MOLD: 1})
        self.assertIsInstance(self.windows[0].make_role(SimpleNamespace(account="x", session=None)), TakePlay)
        self.assertEqual((self.pilot.windows, h.circle.needs()), ([], {HEMP: 15}))

    def test_shares_its_adena_with_a_poor_one(self):
        self.assertEqual(self.handover({}, adena=10_000).load()[2], 150_000)
        self.assertIsNone(self.handover({}, adena=400_000).load())

    def test_nothing_to_bring(self):
        self.assertIsNone(self.handover({MOLD: 1}, adena=500_000).load())

    def test_a_trifle_is_not_worth_the_way(self):
        self.assertIsNone(self.handover({HEMP: 1}, needs={HEMP: 1}, adena=500_000).load())

    def test_the_main_one_names_what_its_crafter_makes_and_could_make(self):
        h = self.handover({}, recipes=[34])
        h.character.session.knowledge.recipes = lambda ids=(), products=(): [RECIPES[i] for i in ids] or [
            {"product_id": DEVOTION, "level": 3}, {"product_id": ENCHANTED, "level": 4}]
        self.assertEqual(h._gear_wanted([ENCHANTED, DEVOTION, MOLD, HEMP]), [MOLD, DEVOTION])
        h.logins = {}  # no crafter of its own
        self.assertEqual(h._gear_wanted([DEVOTION]), [])

    def test_after_one_handover_the_next_waits(self):
        h = self.handover({MOLD: 2}, needs={MOLD: 2}, adena=500_000)
        self.assertTrue(h.go())
        h.circle.others()[0].needs[MOLD] = 1
        self.assertIsNone(h.load())

    def test_after_a_failure_it_waits(self):
        for how in ({"reach": False}, {"up": False}, {"given": False}):
            h = self.handover({MOLD: 1}, needs={MOLD: 1}, adena=500_000, **how)
            self.assertFalse(h.go())
            self.assertEqual((self.pilot.windows, h.circle.needs(), h.load()), ([], {MOLD: 1}, None))
            self.now += AGAIN_S
            self.assertIsNotNone(h.load())


class TakePlayTest(unittest.TestCase):
    def test_only_answers_trades(self):
        play = TakePlay.__new__(TakePlay)
        play.session = SimpleNamespace(world=SimpleNamespace(dead=False))
        with mock.patch.object(TakePlay, "_answer_trade") as answer:
            play.step(1.0)
            play.session.world.dead = True
            play.step(2.0)
        answer.assert_called_once_with(1.0)


if __name__ == "__main__":
    unittest.main()
