"""
The game's reference and the model's tools on a tiny world written as Parquet files; and the scheduler's tool loop
with the fake Ollama.

Run from ``l2_agent/``: ``python -m unittest tests.test_kb``.
"""

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from l2_agent.kb import KB, Rates
from l2_agent.kbservice.loot import Loot
from l2_agent.llm.config import LLMConfig
from l2_agent.llm.scheduler import LLMScheduler
from l2_agent.llm.tools import Context, Tools
from tests.test_llm import FakeOllama

STATS = {"hp": 500.0, "mp": 100.0}


def _npc(id_, name, type_, level, aggressive=False, drops=(), spoil=()):
    return {"id": id_, "name": name, "title": None, "type": type_, "level": level, "exp": 100, "sp": 10,
            "stats": STATS, "is_aggressive": aggressive, "aggro_range": 300 if aggressive else 0,
            "drop_list": list(drops), "spoil_list": list(spoil)}


def _drop(item, chance, group, group_chance, item_chance, lo=1, hi=1):
    return {"item_id": item, "min": lo, "max": hi, "chance": chance, "group": group, "group_chance": group_chance,
            "item_chance": item_chance}


def _spawn(npc_id, x, y, count=1):
    return {"npc_id": npc_id, "x": float(x), "y": float(y), "z": -3000.0, "count": count, "territories": [],
            "enabled": True, "spawn_name": "s"}


def world(folder: Path) -> None:
    npcs = [
        _npc(1, "Goblin", "Monster", 5, drops=[_drop(57, 70.0, 0, 70.0, 100.0, 30, 40),
                                               _drop(10, 10.0, 1, 20.0, 50.0), _drop(11, 10.0, 1, 20.0, 50.0)],
             spoil=[{"item_id": 12, "min": 1, "max": 3, "chance": 40.0}]),
        _npc(2, "Goblin Lord", "Monster", 30, aggressive=True, drops=[_drop(10, 50.0, 0, 50.0, 100.0)]),
        _npc(3, "Orc Archer", "Monster", 29),
        _npc(4, "Katerina", "Merchant", 70),
        _npc(5, "Roxxy", "Teleporter", 70),
    ]
    items = [{"id": i, "name": n, "type": t, "crystal_type": g, "weapon_type": None, "armor_type": None,
              "etcitem_type": e, "price": p}
             for i, n, t, g, e, p in ((57, "Adena", "EtcItem", None, None, 1), (10, "Magic Ring", "Armor", None, None, 70),
                                      (11, "Short Sword", "Weapon", None, None, 768),
                                      (12, "Mithril Ore", "EtcItem", None, "MATERIAL", 400),
                                      (1463, "Soulshot: D-grade", "EtcItem", "D", "SHOT", 10))]
    spawns = [_spawn(1, 1000, 1000, 5), _spawn(1, 50000, 50000, 2), _spawn(2, 1200, 900, 3), _spawn(3, 52000, 50000, 4),
              _spawn(4, 0, 0), _spawn(5, 100, 100)]
    teleports = [{"npc_id": 5, "type": "NORMAL", "list_name": "x", "list_index": 0, "name": n, "x": x, "y": y, "z": 0,
                  "fee_item_id": 57, "fee_count": f, "castle_ids": [], "file": "f"}
                 for n, x, y, f in (("The Village of Gludin", 0, 0, 0), ("Ruins of Agony", 50000, 50000, 3000))]
    buylists = [{"list_id": 1, "npc_ids": [4], "item_id": 1463, "price": 12.0, "count": None, "restock_delay": None}]
    skills = [{"class_id": 54.0, "skill_id": 1, "skill_level": lv, "name": "Spoil", "get_level": gl, "sp": sp,
               "auto_get": False, "learned_by_npc": True, "tree": "classSkillTree", "items": [], "file": "f"}
              for lv, gl, sp in ((1, 20, 1000), (2, 24, 2000), (3, 40, 9000))]
    quests = [{"id": 7, "name": "Mithril for the Smith", "min_level": 25.0, "start_npcs": [4], "kill_npcs": [2],
               "repeatable": False}]
    recipes = [{"id": 20, "item_id": 1804, "name": "mk_soulshot_d", "level": 2, "dwarven": True, "success_rate": 100,
                "product_id": 1463, "product_count": 156, "mp": 40, "hp": 0,
                "ingredients": [{"item_id": 1785, "count": 3}, {"item_id": 1458, "count": 1}]}]
    for name, rows in (("npcs", npcs), ("items", items), ("spawns", spawns), ("teleports", teleports),
                       ("buylists", buylists), ("skill_trees", skills), ("quests", quests), ("recipes", recipes)):
        pd.DataFrame(rows).to_parquet(folder / f"t_{name}.parquet", index=False)


class KBTest(unittest.TestCase):
    """Drops with groups and rates, names, places, hunting grounds, merchants."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        world(Path(cls.dir.name))
        cls.kb = KB(cls.dir.name, prefix="t_", rates=Rates(item_amount={57: 5.0}, spoil_chance=2.0))

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_rates_file(self):
        path = Path(self.dir.name) / "Rates.ini"
        path.write_text("RateXp = 5\nSpoilDropChanceMultiplier = 2\nDropAmountMultiplierByItemId = 57,5;100,2\n")
        rates = Rates.load(path)
        self.assertEqual((rates.xp, rates.spoil_chance, rates.item_amount), (5.0, 2.0, {57: 5.0, 100: 2.0}))

    def test_scrolls_lie_more_often_in_chests(self):
        path = Path(self.dir.name) / "Scrolls.ini"
        path.write_text("ChestEnchantScrollDropChanceMultiplier = 3\nSpoilDropChanceMultiplier = 2\n")
        rates = Rates.load(path)
        self.assertEqual([rates.multipliers(*of)[0] for of in (("drop", False, 955, True), ("drop", False, 955), ("drop", True, 6578), ("spoil", False, 956),
                                                               ("drop", False, 1463, True))], [3.0, 1.0, 1.0, 2.0, 1.0])
        self.assertEqual(Rates.load(Path(self.dir.name) / "none.ini").chest_scroll_chance, 1.0)
        line = {"chance": 40.0, "group_chance": 80.0, "item_chance": 50.0}
        self.assertAlmostEqual(Loot._share(line, "drop", 2.0), 0.8)  # one line of a group, not the whole group, is capped
        self.assertEqual(Loot._share(line, "drop", 3.0), 1.0)

    def test_names(self):
        self.assertEqual(self.kb.find_npc("goblin"), [1])
        self.assertEqual(self.kb.find_npc("goblin lord"), [2])
        self.assertEqual(self.kb.find_npc("orc archr"), [3])  # a typo
        self.assertEqual(self.kb.find_item("soulshot d"), [1463])
        self.assertEqual(self.kb.find_npc("Katerina", types=("Monster",)), [])

    def test_drops_with_groups_and_rates(self):
        drops = self.kb.drops_of(1)
        adena = next(d for d in drops if d.get("item_id") == 57)
        self.assertEqual((adena["chance"], adena["amount"]), (70.0, [150, 200]))  # adena amount x5
        ring = next(d for d in drops if d.get("item_id") == 10)
        self.assertEqual((ring["chance"], ring["group"]), (10.0, 1))
        ore = next(d for d in drops if d.get("item_id") == 12)
        self.assertEqual((ore["kind"], ore["chance"]), ("spoil", 80.0))  # spoil chance x2
        who = self.kb.who_drops(10)
        self.assertEqual([w["npc"] for w in who], ["Goblin Lord", "Goblin"])
        self.assertEqual([w["npc"] for w in self.kb.who_drops(10, level_max=10)], ["Goblin"])

    def test_places(self):
        where = self.kb.npc_where(1, near=(0, 0))
        self.assertEqual([w["place"] for w in where], ["The Village of Gludin", "Ruins of Agony"])
        self.assertEqual(where[0]["count"], 5)
        hunt = self.kb.hunting(30, near=(0, 0))
        self.assertEqual(hunt[0]["place"], "The Village of Gludin")
        self.assertIn("Goblin Lord L30 aggr", hunt[0]["mobs"])
        self.assertEqual(self.kb.hunting(30, passive_only=True)[0]["place"], "Ruins of Agony")

    def test_merchants_teleports_quests_skills(self):
        self.assertEqual(self.kb.sellers(1463), [{"npc": "Katerina", "npc_id": 4, "price": 12,
                                                 "place": "The Village of Gludin"}])
        self.assertEqual(self.kb.teleports_from(5)[1], {"to": "Ruins of Agony", "fee": 3000})
        self.assertEqual(self.kb.quests_for(30)[0]["start_npc"], "Katerina")
        self.assertEqual(self.kb.skills_for(54, 30), [{"skill": "Spoil", "level": 2, "from_level": 24, "sp": 2000}])


class ToolsTest(unittest.TestCase):
    """The tools as the model calls them: JSON in, short JSON out, errors as answers."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        world(Path(cls.dir.name))
        cls.tools = Tools(KB(cls.dir.name, prefix="t_", rates=Rates()))
        cls.ctx = Context(0, 0, 30, 54)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def call(self, tool, **args):
        return json.loads(self.tools.call(tool, json.dumps(args), self.ctx))

    def test_every_tool_answers(self):
        self.assertEqual(self.call("find_mob", name="goblin lord")[0]["level"], 30)
        self.assertEqual(self.call("mob_drops", name="Goblin", kind="spoil")["drops"][0]["item"], "Mithril Ore")
        self.assertEqual(self.call("who_drops", item="magic ring")["mobs"][0]["npc"], "Goblin Lord")
        self.assertEqual(self.call("where_to_hunt")[0]["place"], "The Village of Gludin")
        self.assertEqual(self.call("item_info", name="soulshot d")["sold_by"][0]["price"], 12)
        self.assertEqual(self.call("npc_location", function="shop")[0]["npc"], "Katerina")
        self.assertEqual(self.call("teleport_options")["to"][1]["to"], "Ruins of Agony")
        self.assertEqual(self.call("quest_info", name="mithril")[0]["kill"], ["Goblin Lord"])
        self.assertEqual(self.call("skill_info")[0]["skill"], "Spoil")

    def test_errors_are_answers(self):
        self.assertIn("no such item", self.call("who_drops", item="Excalibur")["error"])
        self.assertIn("no tool", self.call("fly")["error"])
        self.assertIn("bad arguments", self.call("find_mob", nam="x")["error"])
        self.assertEqual(len(self.tools.schemas()), 9)


class ToolLoopTest(unittest.TestCase):
    """The scheduler runs the tools the model calls and gives the answers back."""

    def setUp(self):
        self.fake = FakeOllama()
        self.addCleanup(self.fake.close)
        self.calls = []

    def runner(self, name, args):
        self.calls.append((name, args))
        return '{"place":"Gludin"}'

    def test_a_tool_round_then_the_answer(self):
        call = [{"function": {"name": "find_mob", "arguments": {"name": "goblin"}}}]
        self.fake.answer = lambda p: ("гобліни біля глудіна", 0.0) if p["messages"][-1]["role"] == "tool" \
            else ("", 0.0, call)
        s = LLMScheduler(LLMConfig(url=self.fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("chat", [{"role": "user", "content": "де гобліни?"}], tools=[{"type": "function"}],
                     runner=self.runner)
        self.assertTrue(t.wait(5))
        self.assertEqual(t.reply.text, "гобліни біля глудіна")
        self.assertEqual(self.calls, [("find_mob", {"name": "goblin"})])
        self.assertEqual(t.trace[0]["name"], "find_mob")
        self.assertEqual([m["role"] for m in t.messages], ["user", "assistant", "tool"])
        self.assertIn("tools", self.fake.calls[0])
        self.assertNotIn("format", self.fake.calls[0])

    def test_rounds_are_limited_and_the_format_comes_last(self):
        fmt = {"type": "object"}
        level = iter(range(20, 40))
        self.fake.answer = lambda p: ('{"commands": []}', 0.0) if "format" in p else \
            ("", 0.0, [{"function": {"name": "where_to_hunt", "arguments": {"level": next(level)}}}])
        s = LLMScheduler(LLMConfig(url=self.fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("plan", [{"role": "user", "content": "plan"}], fmt=fmt, tools=[{"type": "function"}],
                     runner=self.runner)
        self.assertTrue(t.wait(5))
        self.assertEqual(t.reply.text, '{"commands": []}')
        self.assertEqual(len(self.calls), 3)  # MAX_ROUNDS
        self.assertEqual(self.fake.calls[-1]["format"], fmt)
        self.assertNotIn("tools", self.fake.calls[-1])


    def test_a_repeated_call_gets_its_answer_and_then_the_last_round(self):
        call = [{"function": {"name": "skill_info", "arguments": {"level": 32}}}]
        fmt = {"type": "object"}
        self.fake.answer = lambda p: ('{"commands": []}', 0.0) if "format" in p else ("", 0.0, call)
        s = LLMScheduler(LLMConfig(url=self.fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("plan", [{"role": "user", "content": "plan"}], fmt=fmt, tools=[{"type": "function"}],
                     runner=self.runner)
        self.assertTrue(t.wait(5))
        self.assertEqual(self.calls, [("skill_info", {"level": 32})])  # the runner once
        self.assertEqual(len(self.fake.calls), 3)  # call, the repeat, the answer with the format
        repeat = json.loads(t.messages[-1]["content"])
        self.assertIn("already asked", repeat["note"])
        self.assertEqual(repeat["result"], '{"place":"Gludin"}')
        self.assertEqual(self.fake.calls[-1]["format"], fmt)
        self.assertNotIn("tools", self.fake.calls[-1])

    def test_a_command_called_as_a_tool_is_a_hint_not_an_error(self):
        call = [{"function": {"name": "lead", "arguments": {"healer": "Seliora"}}}]
        fmt = {"type": "object"}
        self.fake.answer = lambda p: ('{"commands": []}', 0.0) if "format" in p else ("", 0.0, call)
        s = LLMScheduler(LLMConfig(url=self.fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("plan", [{"role": "user", "content": "plan"}], fmt=fmt, tools=[{"type": "function"}],
                     runner=self.runner)
        self.assertTrue(t.wait(5))
        self.assertEqual(self.calls, [])
        self.assertIn("game command", json.loads(t.messages[-1]["content"])["note"])
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(self.fake.calls[-1]["format"], fmt)

    def test_an_answer_beside_the_tools_is_asked_again_with_the_format(self):
        fmt = {"type": "object"}
        self.fake.answer = lambda p: ('{"commands": [{"kind": "sit", "args": {}, "why": "мп"}]}', 0.0) \
            if "format" in p else ('{"commands": [{"command": "sit"}]}', 0.0)
        s = LLMScheduler(LLMConfig(url=self.fake.url, in_flight=1))
        self.addCleanup(s.close)
        t = s.submit("plan", [{"role": "user", "content": "plan"}], fmt=fmt, tools=[{"type": "function"}],
                     runner=self.runner)
        self.assertTrue(t.wait(5))
        self.assertIn('"kind": "sit"', t.reply.text)
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(self.fake.calls[1]["format"], fmt)
        self.assertNotIn("tools", self.fake.calls[1])

if __name__ == "__main__":
    unittest.main()
