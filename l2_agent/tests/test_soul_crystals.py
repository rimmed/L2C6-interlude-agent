"""
Soul crystals and special abilities (:mod:`l2_agent.soulcrystal`): what an ability does against monsters and against players, who wants
which, the growing (with the server's own quest pages), the bag, the market, the swap in the chat and the smith. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_soul_crystals``.
"""

import random
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.character import Character
from l2_agent.gear import GearRater
from l2_agent.kbservice.bestiary import Bestiary
from l2_agent.market.desk import MarketDesk
from l2_agent.market.gather_wish import GatherWish
from l2_agent.persona import Persona
from l2_agent.session import Dialog, parse_links
from l2_agent.society.haggle import parse_offer
from l2_agent.society.market_talk import MarketTalk
from l2_agent.society.router import TRADE, classify
from l2_agent.society.soul_talk import Swap, parse
from l2_agent.soulcrystal import names
from l2_agent.soulcrystal.bag import CrystalBag
from l2_agent.soulcrystal.catcher import SoulCatcher
from l2_agent.soulcrystal.choice import SaChoice, SaPlan
from l2_agent.soulcrystal.desk import SoulDesk
from l2_agent.soulcrystal.fight import Fighter, SaFight
from l2_agent.soulcrystal.growth import CrystalGrowth
from l2_agent.soulcrystal.price import CrystalPrice
from l2_agent.soulcrystal.rules import QUEST, SoulRules, ability
from l2_agent.soulcrystal.smith import LINK, SaSmith
from l2_agent.soulcrystal.worth import SaWorth

DATA = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data"
BOOK = Bestiary()
RULES = SoulRules({**BOOK.soul_book(), "hours": [200_000 + 40_000 * n for n in range(10)]})
RED, GREEN, BLUE = (RULES._ids[c] for c in ("red", "green", "blue"))
#: a blunt weapon of C (Big Hammer): its abilities take crystals of stage 5
SWORD = 89


def variants(item_id):
    return tuple(ability(v) for v in BOOK.soul_variants(item_id))


SA = {a.name: a for a in variants(SWORD)}
GEM = SA["Haste"].gem


def row(item_id, name, kind="Weapon", grade="C", weapon="BLUNT", price=2_290_000.0, p_atk=107.0):
    return {"item_id": item_id, "name": name, "type": kind, "crystal_type": grade, "weapon_type": weapon, "bodypart": "rhand", "armor_type": None,
            "price": price, "etcitem_type": None, "is_questitem": None, "is_tradable": None, "for_npc": None, "is_magic_weapon": None,
            "stats": {"pAtk": p_atk, "mAtk": 83.0, "pDef": 0.0, "mDef": 0.0}}


ROWS = {SWORD: row(SWORD, "Big Hammer"), **{a.product: row(a.product, f"Big Hammer - {n}") for n, a in SA.items()},
        GEM: {**row(GEM, "Gemstone", "EtcItem", "C", None, 3000.0), "stats": None},
        **{i: {**row(i, f"{c} Soul Crystal - Stage {n}", "EtcItem", None, None, 0.0), "stats": None, "etcitem_type": "SCROLL"}
           for c, ids in (("Red", RED), ("Green", GREEN), ("Blue", BLUE)) for n, i in enumerate(ids)},
        **{i: {**row(i, f"Crystal: {g}-Grade", "EtcItem", None, None, p), "stats": None} for i, g, p in ((1458, "D", 600.0), (1459, "C", 3000.0), (1460, "B", 9600.0))}}


class World:
    """One character with the bag ``items`` (item ids, the first weapon worn), everything the modules ask of a session."""

    def __init__(self, *items, level=45, adena=20_000_000, who=None, kept=None, class_id=5, **traits):
        entries = [{"object_id": n, "item_id": i, "count": 1, "equipped": int(i in ROWS and ROWS[i]["type"] == "Weapon")} for n, i in enumerate(items, 1)]
        self.items, self.now = entries, 10_000.0
        self.persona = who or persona_of(**traits)
        knowledge = SimpleNamespace(
            item=ROWS.get, item_name=lambda i: ROWS[i]["name"] if i in ROWS else f"item {i}", item_price=lambda i: (ROWS.get(i) or {}).get("price") or 0,
            sellers_of=lambda *_a: [], npcs_in=lambda *_a: [], soul_book=lambda make: RULES, soul_variants=lambda i, make: tuple(make(v) for v in BOOK.soul_variants(i)), npc_name=str)
        char = SimpleNamespace(items=entries, level=level, class_id=class_id, skills=[], radar=SimpleNamespace(entries={}), cur_mp=100, max_mp=100,
                               cur_hp=900, max_hp=1000)
        self.session = SimpleNamespace(
            char=char, knowledge=knowledge, adena=adena, quests={}, quests_at=0.0, world=SimpleNamespace(char=char, target_id=0),
            item_count=lambda i: sum(e["count"] for e in entries if e["item_id"] == i), items_of=lambda i: [e for e in entries if e["item_id"] == i],
            distance=lambda x, y: x, executor=SimpleNamespace(busy=lambda _n: False), wait_until=lambda f, _t=0: f(), send=lambda _p: self.list_quests(),
            idle=lambda _s: None, clan=None, party=None, position=(81000, 148000, -3400), chat=[], player_info={})
        self.kept, self.stored = kept if kept is not None else {}, []
        value = lambda i: knowledge.item_price(i) * 0.8  # noqa: E731
        rules = lambda: RULES  # noqa: E731
        self.rater = GearRater(self.session)
        self.worth = SaWorth(self.session, self.rater, self.persona, value, "x")
        self.price = CrystalPrice(rules, value)
        self.choice = SaChoice(self.session, self.rater, self.worth, self.price, rules)
        self.bag = CrystalBag(self.session, rules, self.kept, self.deposit, self.withdraw, lambda: self.now)
        self.growth = CrystalGrowth(self.session, rules, self.bag, self.choice, self.price, self.persona, clock=lambda: self.now)
        self.desk = SoulDesk(self.session, self.persona, rules, self.bag, self.choice, self.growth, self.price,
                             SaSmith(SimpleNamespace(session=self.session, trader=None), None, rules), rng=random.Random(1))

    def wants(self, name="Haste"):
        """It is after this ability of its weapon, whatever that is worth."""
        plan = SaPlan(SA[name], ROWS[SWORD], 5e6, 700_000, 1e5)
        self.choice.plan = lambda: plan
        return plan.ability.crystal

    def list_quests(self):
        self.session.quests_at = time.time() + 1.0

    def deposit(self, ids):
        gone = [e for e in self.items if e["item_id"] in ids]
        self.items[:] = [e for e in self.items if e["item_id"] not in ids]
        self.stored += gone
        return [e["item_id"] for e in gone]

    def withdraw(self, ids):
        back = [e for e in self.stored if e["item_id"] in ids]
        self.stored = [e for e in self.stored if e["item_id"] not in ids]
        self.items += back
        return [e["item_id"] for e in back]

    def give(self, *ids):
        self.items += [{"object_id": 100 + len(self.items) + n, "item_id": i, "count": 1, "equipped": 0} for n, i in enumerate(ids)]


def persona_of(**traits):
    p = Persona({t: 0.5 for t in ("extraversion", "agreeableness", "conscientiousness", "stability", "openness", "honesty", "risk")},
                {m: 0.5 for m in ("progress", "economy", "pvp", "status", "social", "teamplay", "exploration")})
    for name, value in traits.items():
        (p.traits if name in p.traits else p.motives)[name] = value
    return p


def stat_ability(*stats, procs=()):
    return ability({"weapon": 1, "product": 2, "crystal": RED[8], "gems": [GEM, 1], "adena": 1, "name": "X", "stats": stats, "procs": procs})


class FightTest(unittest.TestCase):
    """Monsters and players ask for different abilities."""

    def test_accuracy_counts_by_how_much_is_missed(self):
        guidance = stat_ability(["accCombat", "add", 4.0, ""])
        at_even = SaFight(Fighter()).gain(guidance)
        self.assertGreater(at_even.pvp, at_even.pve)  # players dodge better than monsters
        sure = SaFight(Fighter(over_monster=20.0, over_player=20.0)).gain(guidance)
        self.assertAlmostEqual(sure.pve, 0.0, places=6)  # nobody hits more than 98 %

    def test_holding_and_silence_are_for_players(self):
        stun = stat_ability(procs=[{"when": "crit", "kind": "stun", "chance": 0.3, "lands": 0.5, "seconds": 9}])
        silence = stat_ability(procs=[{"when": "magic", "kind": "silence", "chance": 0.3, "lands": 0.5, "seconds": 9}])
        for a, me in ((stun, Fighter()), (silence, Fighter(mage=True))):
            gain = SaFight(me).gain(a)
            self.assertGreater(gain.pvp, 1.3 * gain.pve)

    def test_critical_blows_are_worth_more_to_who_has_them(self):
        stun = stat_ability(procs=[{"when": "crit", "kind": "stun", "chance": 0.3, "lands": 0.5, "seconds": 9}])
        self.assertGreater(SaFight(Fighter(crit=0.2)).gain(stun).pvp, 1.5 * SaFight(Fighter(crit=0.05)).gain(stun).pvp)
        harder = stat_ability(["critDmgAdd", "add", 175.0, ""])
        self.assertGreater(SaFight(Fighter(dagger=True)).gain(harder).pve, 2 * SaFight(Fighter()).gain(harder).pve)

    def test_speed_and_what_does_nothing(self):
        haste = SaFight(Fighter()).gain(stat_ability(["pAtkSpd", "mul", 1.07, ""]))
        self.assertAlmostEqual(haste.pve, 0.07, places=3)
        self.assertEqual(SaFight(Fighter(mage=True)).gain(stat_ability(["accCombat", "add", 4.0, ""])).pve, 0.0)

    def test_every_ability_of_the_server_can_be_reckoned(self):
        for v in BOOK._souls["variants"]:
            for me in (Fighter(), Fighter(dagger=True), Fighter(pole=True), Fighter(mage=True)):
                gain = SaFight(me).gain(ability(v))
                self.assertTrue(-0.2 < gain.pve < 0.6 and -0.2 < gain.pvp < 0.8, (v["name"], me, gain))


class ChoiceTest(unittest.TestCase):
    def test_the_fights_with_players_change_what_is_wanted(self):
        calm, wild = World(SWORD, pvp=0.0, risk=0.1, agreeableness=0.9), World(SWORD, pvp=1.0, risk=0.9, agreeableness=0.1)
        self.assertLess(calm.worth.pvp_share(), 0.2)
        self.assertGreater(wild.worth.pvp_share(), 0.6)
        wild.worth.war = lambda: True
        self.assertGreater(wild.worth.pvp_share(), 0.75)
        stun = stat_ability(procs=[{"when": "crit", "kind": "stun", "chance": 0.3, "lands": 0.5, "seconds": 9}])
        self.assertGreater(wild.worth.gain(stun, ROWS[SWORD]), 1.3 * calm.worth.gain(stun, ROWS[SWORD]))

    def test_it_wants_one_ability_and_keeps_to_it(self):
        w = World(SWORD, progress=0.9)
        plan = w.choice.plan()
        self.assertIsNotNone(plan)
        self.assertTrue(plan.now and plan.net > 0)
        self.assertEqual(w.choice.aim, plan.ability.product)
        self.assertIs(w.choice.plan(), plan)

    def test_a_weapon_with_an_ability_needs_none_and_is_stronger(self):
        w = World(SA["Haste"].product)
        self.assertIsNone(w.choice.plan())
        self.assertGreater(w.choice.strengthens(ROWS[SA["Haste"].product]), 1.03)
        self.assertEqual(w.choice.strengthens(ROWS[SWORD]), 1.0)
        plain, better = w.rater.strength(ROWS[SWORD]), w.rater.strength(ROWS[SA["Haste"].product])
        self.assertEqual(plain, better)
        w.rater.ability = w.choice.strengthens
        self.assertGreater(w.rater.strength(ROWS[SA["Haste"].product]), better)
        self.assertGreater(w.rater.lasting().strength(ROWS[SA["Haste"].product]), better)

    def test_no_one_under_the_level_or_just_before_the_next_grade(self):
        self.assertIsNone(World(SWORD, level=30).choice.plan())
        early, late = World(SWORD, level=41), World(SWORD, level=51)
        a = SA["Haste"]
        self.assertGreater(early.worth.worth(a, ROWS[SWORD]), 2 * late.worth.worth(a, ROWS[SWORD]))


class PriceTest(unittest.TestCase):
    def test_a_crystal_costs_its_time_up_to_the_traders(self):
        w = World(SWORD)
        worth = [w.price.worth(i) for i in BLUE]
        self.assertEqual(worth[0], 0.0)
        self.assertEqual(sorted(worth), worth)
        self.assertEqual(w.price.worth(SWORD), 0.0)
        self.assertLessEqual(worth[7], w.price.exchange(BLUE[7]) or 1e12)

    def test_the_book_of_prices(self):
        w = World(SWORD)
        reckon = w.desk.reckons(lambda _i: 7.0)
        self.assertEqual(reckon(BLUE[5]), w.price.worth(BLUE[5]))
        self.assertEqual(reckon(SWORD), 7.0)
        self.assertGreater(reckon(SA["Haste"].product), ROWS[SWORD]["price"] * 0.8)


class BagTest(unittest.TestCase):
    def test_one_crystal_grows_the_others_wait_in_the_warehouse(self):
        w = World(SWORD, BLUE[1], RED[3], level=50)
        self.assertIsNone(w.bag.one)
        w.desk.before_hunt()
        self.assertEqual(len(w.bag.carried()), 1)
        self.assertIsNotNone(w.growth.growing())
        self.assertEqual(sum(w.bag.stored().values()), 1)
        self.assertEqual(w.kept["stored"], {str(i): n for i, n in w.bag.stored().items()})  # JSON keeps it
        self.assertTrue(w.bag.to_fetch())
        self.assertTrue(w.bag.fetch())
        self.assertEqual(len(w.bag.carried()), 2)
        self.assertFalse(w.bag.to_fetch())


class Pages:
    """The NPC of quest 350 with the datapack's own pages, as ``EnhanceYourWeapon.onTalk`` and ``onEvent`` show them."""

    def __init__(self, world, npc=30115):
        self.world, self.npc, self.seen = world, npc, []

    def page(self, name):
        self.seen.append(name)
        html = (DATA / "scripts/quests/Q00350_EnhanceYourWeapon" / name).read_text(encoding="utf-8")
        return Dialog(1, html, 0.0, parse_links(html))

    def nearest_anywhere(self, npcs):
        return self.npc if self.npc in npcs else None

    def visit(self, _npc):
        html = '<a action="bypass -h npc_1_Link common/x.htm">x</a><a action="bypass Script">Quest</a>'
        return Dialog(1, html, 0.0, parse_links(html))

    def follow(self, link):
        event = link.command.removeprefix("Script").strip().removeprefix("Q00350_EnhanceYourWeapon").strip()
        quests, npc = self.world.session.quests, self.npc
        if not event:
            has = any(i in RULES.crystals for i in (e["item_id"] for e in self.world.items))
            return self.page(f"{npc}-{'01' if QUEST not in quests else '03' if has else '21'}.htm")
        if event.endswith("-04.htm"):
            quests[QUEST] = 1
        for end, item_id in (("-09.htm", RED[0]), ("-10.htm", GREEN[0]), ("-11.htm", BLUE[0])):
            if event.endswith(end):
                self.world.give(item_id)
        if event == "exit.htm":
            quests.pop(QUEST, None)
        return self.page(event)


class GrowthTest(unittest.TestCase):
    def take(self, w, npc=30115):
        pages = Pages(w, npc)
        w.growth.traveller = w.growth.talker = pages
        return w.growth.take(), pages

    def test_the_quest_gives_the_colour_its_weapon_needs(self):
        for npc in (30115, 30194, 30856):
            w = World(SWORD, level=50)
            color = RULES.crystals[w.wants("Haste" if npc != 30194 else "Health")].color
            self.assertGreater(w.growth.due(), 0.3)
            done, pages = self.take(w, npc)
            self.assertTrue(done, pages.seen)
            self.assertEqual(list(w.bag.carried()), [RULES.id_of(color, 0)])
            self.assertIn(QUEST, w.session.quests)
            self.assertEqual(w.growth.due(), 0.0)  # it grows now

    def test_the_second_crystal_and_the_quest_for_one_bought(self):
        w = World(SWORD, level=50)
        w.wants()
        self.take(w)
        w.items[:] = [e for e in w.items if e["item_id"] not in RULES.crystals]
        self.assertTrue(self.take(w)[0])  # the quest runs on: another page
        self.assertEqual(sum(w.bag.carried().values()), 1)
        bought = World(SWORD, GREEN[3], level=58)
        self.assertGreater(bought.growth.due(), 0.3)
        self.assertTrue(self.take(bought)[0])
        self.assertEqual(bought.bag.carried(), {GREEN[3]: 1})  # no second one: with two none grows

    def test_no_way_there_is_not_tried_again_at_once(self):
        w = World(SWORD, level=58)
        w.growth.traveller = SimpleNamespace(nearest_anywhere=lambda _n: None)
        self.assertFalse(w.growth.take())
        self.assertEqual(w.growth.due(), 0.0)
        w.now += 4000.0
        self.assertGreater(w.growth.due(), 0.0)

    def test_monsters_that_raise_it_are_dearer(self):
        w = World(SWORD, BLUE[2], level=45)
        raises = next(i for i, (most, _) in RULES.monsters.items() if most >= 2)
        self.assertGreater(w.growth.brings(raises), 1000.0)
        self.assertEqual(w.growth.brings(1), 0.0)
        gather = GatherWish(w.session.knowledge, None, lambda: False, lambda: 45)
        self.assertEqual(gather.liking(raises), 1.0)
        gather.besides = w.growth.brings
        self.assertGreater(gather.liking(raises), 1.5)
        w.give(BLUE[2])
        self.assertEqual(w.growth.brings(raises), 0.0)  # two in the bag: none grows

    def test_as_far_as_the_level_lets_it_then_it_is_for_sale(self):
        w = World(level=52)
        self.assertEqual(w.growth.reachable(), 6)
        self.assertFalse(w.growth.for_sale(RED[3]))
        self.assertTrue(w.growth.for_sale(RED[6]))
        self.assertFalse(w.growth.for_sale(RED[5]))
        w.growth.asked_for(RED[5])
        self.assertTrue(w.growth.for_sale(RED[5]))  # somebody buys it as it is

    def test_who_grows_to_sell_takes_what_is_asked_for(self):
        w = World(level=58, economy=0.9)
        self.assertIsNone(w.choice.plan())
        for color in ("red", "green", "blue"):
            w.growth._asked.clear()
            for _ in range(8):
                w.growth.asked_for(RULES.id_of(color, w.growth.reachable()))
            self.assertEqual(w.growth.color(), color)


class CatcherTest(unittest.TestCase):
    def setUp(self):
        self.w = World(SWORD, BLUE[2], level=45)
        self.w.session.quests[QUEST] = 1
        self.raises = next(i for i, (most, _) in RULES.monsters.items() if most >= 2)
        self.mob = self.w.session.char.radar.entries[7] = {"npc_id": self.raises, "cur_hp": 900, "max_hp": 1000, "x": 50, "y": 0}
        self.w.session.world.target_id = 7
        self.used = []
        self.catch = SoulCatcher(self.w.session, self.w.growth, self.used.append)

    def test_at_half_of_its_hp_and_no_blow_meanwhile(self):
        self.assertFalse(self.catch(100.0))
        self.mob["cur_hp"] = 480
        self.assertTrue(self.catch(101.0))
        self.assertEqual(len(self.used), 1)
        self.assertTrue(self.catch(101.5))
        self.assertFalse(self.catch(102.5))  # then it kills it
        self.assertEqual(len(self.used), 1)

    def test_not_without_the_quest_far_off_or_on_others(self):
        self.mob["cur_hp"] = 480
        for change in (lambda: self.w.session.quests.clear(), lambda: self.mob.update(x=900), lambda: self.mob.update(npc_id=1),
                       lambda: setattr(self.w.session.char, "cur_mp", 5), lambda: setattr(self.w.session.char, "cur_hp", 100)):
            self.setUp()
            self.mob["cur_hp"] = 480
            change()
            self.assertFalse(self.catch(100.0))
            self.assertEqual(self.used, [])

    def test_it_notes_the_growth(self):
        self.mob["cur_hp"] = 480
        self.catch(100.0)
        self.w.items[1]["item_id"] = BLUE[3]
        self.catch(103.0)
        self.assertEqual((self.catch.grown, self.w.kept["grown"]), (1, 1))

    def test_in_the_fighter(self):
        """A round of the fight ends with the catcher, before the model decides."""
        source = (Path(__file__).resolve().parents[1] / "l2_agent/combat.py").read_text()
        ready = source[source.index("    def ready("):]
        self.assertLess(ready.index("self.leave_raid(now)"), ready.index("self.catcher(now)"))
        self.assertLess(ready.index("self.catcher(now)"), ready.index("self.support.update()"))


class MarketTest(unittest.TestCase):
    def desk(self, w):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        desk = MarketDesk(w.session, "Test", {"conscientiousness": 0.5, "stability": 0.5, "honesty": 1.0, "risk": 0.5}, {"economy": 0.5}, root=Path(folder.name))
        desk.prices.memory = 1.0
        desk.take_crystals(w.desk.wish, w.desk.reckons)
        w.price.known = desk.prices.value
        return desk

    def test_it_buys_the_one_for_its_weapon_and_sells_the_others(self):
        w = World(SWORD, level=52)
        own = w.wants()
        desk = self.desk(w)
        want = next(x for x in desk.wants() if x["item_id"] == own)
        self.assertTrue(want["soul"] and 0 < want["bid"] <= want["most"])
        other = next(i for i in (RED[6], GREEN[6], BLUE[6]) if RULES.crystals[i].color != RULES.crystals[own].color)
        w.give(other, other)
        good = next(g for g in desk.goods() if g["item_id"] == other)
        self.assertGreater(good["least"], 10_000)
        self.assertIn(other, desk.held())  # never to a merchant
        w.give(own)
        self.assertEqual(w.desk.wish.keeps()[own], 1)
        self.assertFalse([x for x in desk.wants() if x["item_id"] == own])

    def test_one_that_still_grows_is_kept(self):
        w = World(SWORD, RED[2], level=45)
        self.assertEqual(w.desk.wish.keeps(), {RED[2]: 1})
        self.assertEqual(self.desk(w).goods(), [])

    def test_a_swap(self):
        w = World(SWORD, level=50)
        own = RULES.crystals[w.wants()]
        other = next(c for c in ("red", "green", "blue") if c != own.color)
        w.give(RULES.id_of(other, own.stage))
        swap, = self.desk(w).swaps()
        self.assertEqual((swap["give"], swap["take"], swap["adena"]), (RULES.id_of(other, own.stage), own.item_id, 0))

    def test_without_crystals_nothing_changes(self):
        w = World(SWORD)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        desk = MarketDesk(w.session, "Test", {"conscientiousness": 0.5, "stability": 0.5, "honesty": 1.0, "risk": 0.5}, {"economy": 0.5}, root=Path(folder.name))
        self.assertEqual((desk.swaps(), desk.stock.tokens(), [x for x in desk.wants() if x.get("soul")]), ([], {}, []))


class NamesTest(unittest.TestCase):
    def test_how_players_write(self):
        for text, item in (("куплю синій SA кристал 5 за 120к, Giran", BLUE[5]), ("red sc 7", RED[7]), ("WTB blue soul crystal stage 10 800k", BLUE[10]),
                           ("продам зелений са 6", GREEN[6]), ("Blue Soul Crystal - Stage 5", BLUE[5]), ("червоний соул 12", RED[12]),
                           ("кристали с 100 шт по 2к", None), ("синій 5к", None), ("куплю сс д", None), ("синій 15", None)):
            self.assertEqual((names.find(text) or (None,))[0], item, text)
        for i in names.STAGE_OF:
            self.assertEqual(names.find(names.called(i))[0], i)

    def test_the_stage_is_no_price(self):
        for text, price in (("куплю синій SA кристал 5 за 120к, Giran", 120_000), ("продам синій са 5 по 90к", 90_000)):
            offer = parse_offer(text, {}, lambda _i: 110_000)[0]
            self.assertEqual((offer.item_id, offer.price), (BLUE[5], price), text)

    def test_the_ids_are_the_servers(self):
        for color, ids in names.IDS.items():
            self.assertEqual(tuple(ids), tuple(RULES._ids[color]))


def link(name, adena=500_000, **market):
    return SimpleNamespace(name=name, status={"adena": adena, "position": (0, 0, 0), "market": {"town": "Giran", "on_market": True, **market}},
                           near=(), talker=SimpleNamespace(trait=lambda _n: 0.5))


def good(item_id, value=100_000):
    return {"item_id": item_id, "name": "x", "count": 1, "ask": value, "least": int(0.9 * value), "value": value}


def want(item_id, value=100_000):
    return {"item_id": item_id, "name": "x", "count": 1, "bid": int(0.9 * value), "most": value, "value": value, "soul": True}


class SwapTalkTest(unittest.TestCase):
    def test_the_lines_are_understood(self):
        self.assertEqual(parse("міняю червоний SA кристал 5 на синій SA кристал 5 + 80к від мене, Giran"), Swap(RED[5], BLUE[5], 80_000))
        self.assertEqual(parse("є синій SA кристал 5, міняю на твій червоний SA кристал 6 + 30к від тебе"), Swap(BLUE[5], RED[6], -30_000))
        self.assertEqual(parse("WTT red sa 5 - blue sa 5"), Swap(RED[5], BLUE[5]))
        for text in ("міняю зброю на броню", "куплю синій са 5", "міняю червоний са 5"):
            self.assertIsNone(parse(text))

    def test_two_agents_swap(self):
        talk = MarketTalk(random.Random(3))
        ann = link("Ann", goods=[good(RED[5], 100_000)], swaps=[{"give": RED[5], "take": BLUE[5], "adena": -20_000, "value": 120_000}])
        bob = link("Bob", goods=[good(BLUE[5], 120_000)], wants=[want(RED[5])])
        line = now = None
        for i in range(200):
            if line := talk.souls.shout(ann, "Giran", 60.0 * i):
                now = 60.0 * i
                break
        self.assertEqual(classify(line)[0], TRADE, line)
        (who, answer), = talk.offers([bob], "Ann", line, now + 5)
        self.assertIs(who, bob)
        yes = talk.whisper(ann, "Bob", answer, now + 10)
        self.assertTrue(yes)
        hers = talk.agreed(ann, "Bob", now + 10)["args"]
        self.assertTrue(talk.whisper(bob, "Ann", yes, now + 15))
        his = talk.agreed(bob, "Ann", now + 15)["args"]
        self.assertEqual((hers["give"], hers["take"]), (his["take"], his["give"]))
        self.assertEqual(hers["give"], [{"item_id": RED[5], "count": 1}, {"item_id": 57, "count": 20_000}])
        self.assertEqual((hers["player"], his["player"], hers["town"], his["town"]), ("Bob", "Ann", "Giran", "Giran"))
        self.assertEqual(talk.partner(ann, now + 20), "Bob")

    def test_a_player_swaps_with_an_agent(self):
        talk = MarketTalk(random.Random(1))
        bob = link("Bob", goods=[good(BLUE[5])], wants=[want(RED[5])])
        (_, answer), = talk.offers([bob], "Slava", "міняю червоний са 5 на синій са 5, Гіран", 10.0)
        self.assertEqual(parse(answer), Swap(BLUE[5], RED[5]))
        self.assertIn("йду", talk.whisper(bob, "Slava", "ок, йду", 20.0) + "йду")
        self.assertEqual(talk.agreed(bob, "Slava", 20.0)["args"]["take"], [{"item_id": RED[5], "count": 1}])

    def test_no_bad_bargain_and_no_answer_without_the_crystal(self):
        talk = MarketTalk(random.Random(1))
        bob = link("Bob", goods=[good(BLUE[7], 400_000)], wants=[want(RED[5])])
        self.assertEqual(talk.offers([bob], "Slava", "міняю червоний са 5 на синій са 7", 10.0), [])
        self.assertEqual(talk.offers([bob], "Slava", "міняю червоний са 5 на зелений са 5", 10.0), [])
        self.assertTrue(talk.offers([bob], "Slava", "міняю червоний са 5 на синій са 7 + 300к від мене", 10.0))

    def test_an_ad_to_buy_is_haggled_over(self):
        talk = MarketTalk(random.Random(2))
        ann, bob = link("Ann", wants=[want(BLUE[5])]), link("Bob", goods=[good(BLUE[5], 95_000)])
        line, now = None, 0.0
        while line is None:
            now += 60.0
            line = talk.souls.shout(ann, "Giran", now)
        offer = parse_offer(line, {}, lambda _i: 100_000)[0]
        self.assertEqual((offer.side, offer.item_id, offer.price), ("wtb", BLUE[5], 90_000), line)
        (_, answer), = talk.offers([bob], "Ann", line, now)
        self.assertIn("SA кристал 5", answer)


class SmithTest(unittest.TestCase):
    def smith(self, w, plan):
        said = []
        entry_of = lambda i: next(e for e in w.items if e["item_id"] == i)  # noqa: E731

        def exchange(npc, product, pattern):
            said.append((npc, product, entry_of(SWORD)["equipped"]))
            w.items[:] = [e for e in w.items if e["item_id"] not in (SWORD, plan.ability.crystal)]
            w.give(product)
            return True

        def stock(order):
            said.append(order)
            w.items.extend({"object_id": 500, "item_id": i, "count": n, "equipped": 0} for i, n in order.items())
            return order

        def take_off(item):
            item["equipped"] = 0
            return True

        equipment = SimpleNamespace(session=w.session, trader=SimpleNamespace(exchange=exchange), stock=stock, _take_off=take_off,
                                    wear_best=lambda: said.append("dressed"))
        traveller = SimpleNamespace(nearest_anywhere=lambda ids: ids[0], visit=lambda _n: object())
        return SaSmith(equipment, traveller, lambda: RULES), said

    def test_gemstones_then_the_smith_with_the_weapon_off(self):
        w = World(SWORD)
        plan = w.choice.plan()
        smith, said = self.smith(w, plan)
        self.assertFalse(smith.ready(plan))  # no crystal
        w.give(plan.ability.crystal)
        self.assertTrue(smith.insert(w.choice.plan()))
        self.assertEqual(said[0], {plan.ability.gem: plan.ability.gems})
        self.assertEqual(said[1], (min(RULES.smiths), plan.ability.product, 0))
        self.assertEqual(said[-1], "dressed")

    def test_two_swords_with_another_plus_are_left_alone(self):
        w = World(SWORD)
        w.give(w.choice.plan().ability.crystal, SWORD)
        w.items[-1]["enchant"] = 3
        smith, said = self.smith(w, w.choice.plan())
        self.assertFalse(smith.insert(w.choice.plan()))
        self.assertNotIn("dressed", said)

    def test_the_links_of_the_servers_pages(self):
        for npc in sorted(RULES.smiths):
            page = next(iter(sorted((DATA / "html").rglob(f"{npc}.htm"))))
            self.assertRegex(page.read_text(encoding="utf-8"), r"weapon_sa_01", npc)
        page = parse_links((DATA / "html/common/weapon_sa_01.htm").read_text(encoding="utf-8"))
        self.assertTrue(any(re.search(LINK, lk.command) for lk in page))


class DeskTest(unittest.TestCase):
    def test_what_it_offers(self):
        w = World(SWORD, level=50)
        own = w.wants()
        steps = [s for s, _ in w.desk.options(True)]
        self.assertEqual(steps, [("soul", "crystal")])
        self.assertEqual(w.desk.options(False), [])
        w.give(own)
        self.assertIn(("soul", "insert"), [s for s, _ in w.desk.options(True)])
        w.session.adena = 1000
        self.assertNotIn(("soul", "insert"), [s for s, _ in w.desk.options(True)])

    def test_the_stored_ones_come_out_on_the_market(self):
        w = World(SWORD, kept={"stored": {str(RED[6]): 1}}, level=52)
        self.assertIn(("soul", "fetch"), [s for s, _ in w.desk.options(True, on_market=True)])
        self.assertNotIn(("soul", "fetch"), [s for s, _ in w.desk.options(True)])


class CharacterTest(unittest.TestCase):
    """How :meth:`~l2_agent.character.CharacterAgent._soul_crystals` puts it together."""

    def test_the_wiring(self):
        w = World(SWORD, BLUE[2], RED[3], level=45)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        market = MarketDesk(w.session, "Test", {"conscientiousness": 0.5, "stability": 0.5, "honesty": 1.0, "risk": 0.5}, {"economy": 0.5}, root=Path(folder.name))
        gear = GearRater(w.session)
        market.dress(gear.lasting(), lambda: None)
        trader = SimpleNamespace(no_warehouse={1}, deposit=lambda npc, ids: w.deposit(ids) if npc == 2 else [], withdraw=lambda npc, ids: w.withdraw(ids))
        traveller = SimpleNamespace(nearest_type=lambda _kind, exclude: next(n for n in (1, 2) if n not in exclude))
        me = SimpleNamespace(session=w.session, market=market, equipment=SimpleNamespace(own=gear.lasting(), gear=gear, trader=trader, session=w.session),
                             state=SimpleNamespace(soul={}), persona=w.persona, agent="Test", trader=trader, traveller=traveller, talker=None, mind=None,
                             fighter=SimpleNamespace(catcher=None), rng=random.Random(1), in_town=True)
        me.soul = Character._soul_crystals(me)
        self.assertGreater(gear.strength(ROWS[SA["Haste"].product]), gear.strength(ROWS[SWORD]))
        self.assertIs(type(me.fighter.catcher), SoulCatcher)
        self.assertGreater(market.prices.value(BLUE[5]), 10_000)
        raises = next(i for i, (most, _) in RULES.monsters.items() if most >= 3)
        self.assertEqual(market.gather.worth(raises), 0.0)
        Character.stow_crystals(me)
        self.assertEqual(me.state.soul["stored"], {str(RED[3]): 1})  # as far as its level raises it: the other one grows on
        self.assertGreater(market.gather.worth(raises), 0.0)


if __name__ == "__main__":
    unittest.main()
