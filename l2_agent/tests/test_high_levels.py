"""
The characters of the run on the levels 40-78 (:mod:`l2_agent.testing.high_levels`): the plan, what everybody wears
against the server's own item data, the crafters' load, and that nobody is left a GM. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_high_levels``.
"""

import json
import unittest
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.craft import RecipeBook
from l2_agent.gear import ARROWS, GRADE_LEVEL, GearRater
from l2_agent.regions import weapon_kind
from l2_agent.roles import role_of
from l2_agent.servitors import CRYSTAL_A, CRYSTAL_C
from l2_agent.testing import crowd
from l2_agent.testing.high_levels import clans, make, people
from l2_agent.testing.high_levels.grants import grants
from l2_agent.testing.high_levels.kit import ADENA, CHEST, CRAFTER_SHOTS, GRADES, NECK, WEAPON, Kit, Load, weapon_of, weights

DATA = Path(__file__).resolve().parents[2] / "L2J_Mobius" / "L2J_Mobius_CT_0_Interlude" / "dist" / "game" / "data"
#: what the crafters of a grade make of the three things a buyer may lack
MADE = {"C": {WEAPON: 71, CHEST: 440, NECK: 917}, "B": {WEAPON: 264, CHEST: 358, NECK: 926},
        "A": {WEAPON: 2504, CHEST: 5320, NECK: 6326}, "S": {WEAPON: 6364, CHEST: 6680, NECK: 6726}}
GRADE_NAMES = {None: ""}


def _items() -> dict[int, dict]:
    """The rows of the knowledge service from the server's XML: what the gear rating asks for."""
    out = {}
    for file in (DATA / "stats" / "items").glob("*.xml"):
        for item in ET.parse(file).getroot().iter("item"):
            sets = {s.get("name"): s.get("val") for s in item.iter("set")}
            stats = {s.get("type"): float(s.text) for s in item.iter("stat")}
            out[int(item.get("id"))] = {
                "item_id": int(item.get("id")), "name": item.get("name"), "type": item.get("type"),
                "bodypart": sets.get("bodypart"), "armor_type": sets.get("armor_type"), "weapon_type": sets.get("weapon_type"),
                "crystal_type": sets.get("crystal_type"), "for_npc": None, "stats": stats,
                "price": float(sets.get("price") or 0), "is_magic_weapon": sets.get("is_magic_weapon") == "true"}
    return out


ITEMS = _items()


def rater(p) -> GearRater:
    seen, items = Counter(), []
    for n, i in enumerate(p.kit.worn(), 1):
        seen[i] += 1
        items.append({"item_id": i, "object_id": n, "equipped": True})
    items += [{"item_id": i, "object_id": 100 + i, "equipped": False} for i in p.kit.supplies()]
    skills = [153] if p.class_id in (5, 6, 20, 33, 90, 91, 99, 106) else []
    return GearRater(SimpleNamespace(knowledge=SimpleNamespace(item=ITEMS.get), char=SimpleNamespace(
        class_id=p.class_id, level=p.level, items=items, skills=[{"id": i} for i in skills])))


class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.people, cls.clans = people.plan(taken={"NightHawk"})
        cls.veterans = [p for p in cls.people if isinstance(p, people.Veteran)]
        cls.buyers = [p for p in cls.veterans if not p.dwarf]

    def test_summoners_have_the_crystals_of_their_servitor(self):
        """At level 76-78 too: the one that lives on crystals A is learned at 79."""
        for class_id, grade in ((13, "C"), (14, "A"), (28, "B"), (96, "S"), (111, "S")):
            supplies = Kit(class_id, grade).supplies()
            self.assertGreaterEqual(supplies[CRYSTAL_C], 3 * 49, (class_id, grade))
            self.assertNotIn(CRYSTAL_A, supplies)
        self.assertNotIn(CRYSTAL_C, Kit(12, "C").supplies(), "a sorcerer calls none")

    def test_who_is_there(self):
        self.assertEqual(len(self.people), 95 + 8 + 12)
        self.assertEqual(len({p.name.lower() for p in self.people}), 115)
        self.assertEqual([p.account for p in self.people], [f"pthl{i:03d}" for i in range(1, 116)])
        self.assertEqual(Counter(p.grade for p in self.buyers), people.BUYERS)
        for p in self.veterans:
            low, high = GRADES[p.grade].levels
            self.assertTrue(low <= p.level <= high, p)
            self.assertEqual(p.class_id >= 88, p.level >= 76, p)
        self.assertEqual({p.level for p in self.buyers}, set(range(40, 79)), "every level is there")
        novices = [p for p in self.people if not isinstance(p, people.Veteran)]
        self.assertTrue(all(20 <= p.level < 40 for p in novices))

    def test_the_experience_of_the_levels_is_the_servers(self):
        rows = ET.parse(DATA / "stats" / "players" / "experience.xml").getroot().iter("experience")
        server = {int(r.get("level")): int(r.get("tolevel")) for r in rows}
        self.assertEqual(crowd.EXP, {level: server[level] for level in range(15, 79)})

    def test_healers_and_what_the_crafters_make_for(self):
        for grade in GRADES:
            of_grade = [p for p in self.buyers if p.grade == grade]
            self.assertGreaterEqual(sum(role_of(p.class_id) == "healer" for p in of_grade), 3)
            self.assertEqual({p.weaker for p in of_grade}, {WEAPON, CHEST, NECK}, grade)
            self.assertEqual(sorted(p.sells for p in of_grade if p.sells), [1, 2])
            self.assertEqual({p.adena for p in of_grade}, {people.PURSE[grade], people.PURSE[grade] // 2})

    def test_the_gear_fits(self):
        """Every piece exists, is of the grade, and the character itself would wear nothing else of it."""
        for p in self.veterans:
            r, worn = rater(p), p.kit.worn()
            self.assertEqual(p.weaker == "" , p.dwarf > 0)
            for item_id in worn:
                row = ITEMS[item_id]
                self.assertTrue(r.suits(row) or row["bodypart"] == "lhand", (p.class_id, row["name"]))
                self.assertGreaterEqual(p.level, GRADE_LEVEL[row["crystal_type"]])
            slots = Counter(ITEMS[i]["bodypart"] for i in worn)
            self.assertEqual((slots["rear;lear"], slots["rfinger;lfinger"], slots["neck"]), (2, 2, 1))
            self.assertEqual(slots["rhand"] + slots["lrhand"], 1)
            self.assertFalse(slots["lrhand"] and slots["lhand"], "no shield beside a weapon of two hands")
            self.assertEqual(slots["onepiece"] + slots["chest"], 1)
            self.assertEqual(slots["onepiece"] + slots["legs"], 1)
            below = {g: x for g, x in zip("CBAS", "DCBA")}[p.grade]
            grades = Counter(ITEMS[i]["crystal_type"] for i in worn)
            self.assertEqual(set(grades), {p.grade, below} if p.weaker else {p.grade}, p)
            weapon = next(ITEMS[i] for i in worn if ITEMS[i]["type"] == "Weapon")
            self.assertEqual(weapon["is_magic_weapon"], p.mage)
            if not p.mage:
                self.assertEqual(weapon_kind(weapon), weapon_of(p.class_id))
            shot = ITEMS[p.kit.shots()[0]]
            self.assertEqual(shot["crystal_type"], weapon["crystal_type"], (weapon["name"], shot["name"]))
            if weapon["weapon_type"] == "BOW":
                self.assertIn(ARROWS[p.grade], p.kit.supplies())

    def test_each_buyer_wants_what_is_made(self):
        for p in self.buyers:
            made = ITEMS[MADE[p.grade][p.weaker]]
            self.assertGreater(rater(p).better(made), 0.0, (p.grade, p.class_id, p.weaker, made["name"]))

    def test_a_weaker_piece_only_of_what_is_made_for_it(self):
        with self.assertRaises(ValueError):
            Kit(16, "C", WEAPON).worn()

    def test_the_clans(self):
        by = {p.account: p for p in self.people}
        inside = [a for s in self.clans for a in (s.leader, *s.members)]
        self.assertEqual(len(inside), len(set(inside)))
        for seed, planned in zip(self.clans, people.CLANS):
            levels = [by[a].level for a in seed.members]
            self.assertTrue(planned.leader[0] <= by[seed.leader].level <= planned.leader[1])
            self.assertTrue(9 <= len(levels) + 1 <= 12)
            count, (low, high) = planned.core
            self.assertGreaterEqual(sum(low <= x <= high for x in levels), count)
            self.assertTrue(any(role_of(by[a].class_id) == "healer" for a in seed.members))
            self.assertFalse(any(getattr(by[a], "dwarf", 0) for a in (seed.leader, *seed.members)))
        self.assertEqual([s.level for s in self.clans], [2, 3, 4, 5])
        self.assertTrue(all(by[a].grade == "A" for a in (self.clans[2].leader, *self.clans[2].members)))

    def test_a_few_to_try_it_with(self):
        few, (clan,) = people.trial(self.people, self.clans)
        self.assertTrue(8 <= len(few) <= 10, len(few))
        self.assertTrue(all(p in self.people for p in few))
        self.assertEqual({p.grade for p in few}, set(GRADES))
        self.assertLessEqual({"healer", "archer", "caster"}, {people._kind(p) for p in few})
        self.assertEqual([(p.grade, p.dwarf) for p in few if p.dwarf], [("B", 1)])
        self.assertEqual((clan.name, clan.level, clan.leader), (self.clans[0].name, 2, self.clans[0].leader))
        self.assertLess(set(clan.members), set(self.clans[0].members))
        self.assertLessEqual({clan.leader, *clan.members}, {p.account for p in few})

    def test_the_file_and_back(self):
        written = json.loads(json.dumps(people.dump(self.people, self.clans)))
        self.assertEqual(people.load(*written), (self.people, self.clans))
        self.assertEqual(people.plan(taken={"NightHawk"}), (self.people, self.clans), "the same plan each time")


class LoadTest(unittest.TestCase):
    LIMIT = 115_230  # a dwarf's

    def test_the_grants(self):
        self.assertEqual({(g, n) for g in GRADES for n in (1, 2)}, set(grants()))
        for g in grants().values():
            self.assertTrue(set(g.recipes) <= set(g.items), "a scroll of each to learn")
            self.assertTrue(g.sold_by_others)
            self.assertFalse(g.materials & set(g.recipes))

    def test_a_crafter_is_under_half_of_its_load(self):
        for p in (p for p in people.plan()[0] if getattr(p, "dwarf", 0)):
            load, bag = Load(self.LIMIT), p.things()
            shot = p.kit.shots()[0]
            for item_id in load.to_store(bag, p.grant.materials, {shot: CRAFTER_SHOTS}):
                del bag[item_id]
            self.assertNotIn(shot, bag, "none to sell from the start")
            shots = load.room(bag, shot, CRAFTER_SHOTS)
            self.assertEqual(shots, CRAFTER_SHOTS, p)
            self.assertLessEqual(load.weight({**bag, shot: bag.get(shot, 0) + shots}), 0.5 * self.LIMIT)
            self.assertIn(ADENA, bag)

    def test_only_what_has_to_go(self):
        coal, ore = 1870, 1869
        one = weights()[coal]
        load = Load(1000 * one, 0.5)
        self.assertEqual(load.to_store({coal: 400}, {coal}), set())
        self.assertEqual(load.to_store({coal: 600, ore: 10}, {coal, ore}), {coal})
        self.assertEqual(load.room({coal: 200}, ore, 10_000), 300 * one // weights()[ore] // 100 * 100)
        self.assertEqual(load.room({coal: 900}, ore, 10_000), 0)

    def test_every_buyer_has_room_for_shots(self):
        """The least limit of a level 40 mystic (CON 24) is about 41 000."""
        for p in people.plan()[0]:
            if isinstance(p, people.Veteran) and p.mage:
                self.assertGreaterEqual(Load(41_000).room(p.things(), *p.kit.shots()), 500, p)


class Game:
    """The server's side of one character in the game: things made by //create_item, put on, recipes learned."""

    def __init__(self, limit=115_230):
        self.char = SimpleNamespace(items=[], max_load=limit, object_id=7)
        self.knowledge, self.recipe_books, self.commands = None, {}, []

    def item_count(self, item_id):
        return sum(i["count"] for i in self.char.items if i["item_id"] == item_id)

    def items_of(self, item_id):
        return [i for i in self.char.items if i["item_id"] == item_id]

    def idle(self, _s):
        pass

    def command(self, _s, text, _wait=0.0):
        self.commands.append(text)
        _, item_id, count = text.split()
        stacks = ITEMS[int(item_id)]["type"] == "EtcItem"
        for _ in range(1 if stacks else int(count)):
            self.char.items.append({"item_id": int(item_id), "count": int(count) if stacks else 1, "equipped": False,
                                    "object_id": len(self.commands) * 100 + len(self.char.items)})

    def send(self, packet):
        item = next(i for i in self.char.items if i["object_id"] == int.from_bytes(packet[3:7], "little"))
        item["equipped"] = True


class Book:
    """The recipe book: learns by taking a scroll away."""

    def __init__(self, game):
        self.game, self.known = game, set()

    def open(self):
        return True

    def by_item(self, item_id):
        return item_id

    def knows(self, item_id):
        return item_id in self.known

    def learn(self, item_id):
        scroll = self.game.items_of(item_id)[0]
        scroll["count"] -= 1
        self.known.add(item_id)
        return True


class MakeTest(unittest.TestCase):
    def equip(self, p, limit=115_230) -> Game:
        game = Game(limit)
        with mock.patch.object(crowd, "command", game.command), \
                mock.patch.object(make, "RecipeBook", lambda _k, _s: Book(game)):
            make.equip(p, game)
        return game

    def test_everything_is_on_and_learned(self):
        everybody = people.plan()[0]
        crafters = [p for p in everybody if getattr(p, "dwarf", 0)]
        for p in (*crafters, everybody[0], everybody[1]):
            game = self.equip(p)
            on = sorted(i["item_id"] for i in game.char.items if i["equipped"])
            self.assertEqual(on, sorted(p.kit.worn()))
            self.assertEqual(game.item_count(ADENA), p.adena)
            shot, _ = p.kit.shots()
            self.assertGreaterEqual(game.item_count(shot), 1000)
            if p.grant is not None:
                for item_id, count in p.grant.left().items():
                    self.assertGreaterEqual(game.item_count(item_id), count)

    def test_the_book_is_the_crafts(self):
        self.assertIs(make.RecipeBook, RecipeBook)
        self.assertTrue(all(hasattr(RecipeBook, name) for name in ("open", "knows", "by_item", "learn", "refusal")))

    def test_a_failure_leaves_no_gm(self):
        p, sql = people.plan()[0][0], []

        def answer(q):
            sql.append(q)
            return f"{p.account}\t1\t0\t0\t0" if q.startswith("SELECT") else ""

        with mock.patch.object(crowd.server, "sql", answer), mock.patch.object(crowd.time, "sleep"), \
                mock.patch.object(crowd.server, "set_access", lambda *a, **k: True), \
                mock.patch("l2_agent.session.Session") as session:
            session.return_value.connect.side_effect = ConnectionError("gone")
            with self.assertRaises(ConnectionError):
                make.create(p, "")
        self.assertIn("accesslevel=0", sql[-1])
        self.assertTrue(all(f"account_name='{p.account}'" in q for q in sql if q.startswith("UPDATE")))

    def test_the_name_of_another_is_not_touched(self):
        p, sql = people.plan()[0][0], []
        with mock.patch.object(crowd.server, "sql", lambda q: sql.append(q) or "ptlr001\t45\t57\t0\t0"), \
                self.assertRaises(crowd.NotOurs):
            make.create(p, "")
        self.assertFalse([q for q in sql if not q.startswith("SELECT")])

    def test_the_check_of_a_plan_without_novices(self):
        with mock.patch.object(make.server, "sql", side_effect=AssertionError("nothing to ask")):
            self.assertEqual(make.crowd.check([]), [])

    def test_what_the_check_finds(self):
        everybody = people.plan()[0][:3]
        good, gm, poor = everybody
        rows = [[p.name, p.account, p.level, p.class_id, 0, 30, len(p.kit.worn()), 0, p.adena] for p in everybody]
        rows[1][4], rows[2][6] = 100, 3
        with mock.patch.object(crowd.server, "sql", lambda _q: "\n".join("\t".join(map(str, r)) for r in rows)):
            wrong = make.check(everybody)
        self.assertEqual(len(wrong), 2, wrong)
        self.assertIn("ACCESS 100", wrong[0])
        self.assertIn(f"3 of {len(poor.kit.worn())} pieces", wrong[1])


class ClansTest(unittest.TestCase):
    def setUp(self):
        self.people, self.seeds = people.plan()
        self.founder = clans.Founder(self.people, "")

    def rows(self, inside: dict[str, str]):
        return lambda _q: "\n".join(f"{p.account}\t{inside.get(p.account, '-')}" for p in self.people)

    def test_who_is_missing(self):
        seed = self.seeds[0]
        with mock.patch.object(clans.server, "sql", self.rows({seed.leader: seed.name, seed.members[0]: seed.name})):
            self.assertEqual(self.founder._outside(seed), seed.members[1:])
        with mock.patch.object(clans.server, "sql", self.rows({seed.members[0]: "Others"})), self.assertRaises(RuntimeError):
            self.founder._outside(seed)
        with mock.patch.object(clans.server, "sql", lambda _q: ""), self.assertRaises(RuntimeError):
            self.founder._outside(seed)  # not made yet

    def test_a_failure_leaves_no_gm(self):
        settled = []
        with mock.patch.object(clans.server, "sql", lambda _q: ""), mock.patch.object(clans.server, "set_access", return_value=True), \
                mock.patch.object(crowd, "settle", settled.append), \
                mock.patch.object(self.founder, "_session", side_effect=ConnectionError("gone")), \
                self.assertRaises(ConnectionError):
            self.founder._found(self.seeds[0], self.founder.people[self.seeds[0].leader])
        self.assertEqual([p.account for p in settled], [self.seeds[0].leader])

    def test_the_invited_one_says_yes(self):
        sent = []

        def side(name, state):
            return SimpleNamespace(char=SimpleNamespace(object_id=5), clan=state, idle=lambda _s: None,
                                   send=lambda p: sent.append((name, p[0])), wait_until=lambda until, _s: until())

        state = SimpleNamespace(invite={"clan": "X"}, in_clan=True)
        self.assertTrue(self.founder._join(side("boss", None), side("member", state)))
        self.assertEqual([name for name, _ in sent], ["boss", "member"])
        state.invite = None
        self.assertFalse(self.founder._join(side("boss", None), side("member", state)))

    def test_the_goods_of_the_fifth_level(self):
        goods = clans.Founder._goods(self.seeds[3])
        self.assertEqual(goods[ADENA], 30_000_000)
        self.assertEqual({goods[i] for i in range(8160, 8177)}, {10})


if __name__ == "__main__":
    unittest.main()
