"""
A healer in a second window gives a crafter its mana (:mod:`l2_agent.craft.mana`). No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_mana``.
"""

import json
import random
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent import agent as agent_module
from l2_agent import buffer
from l2_agent.agent import Agent
from l2_agent.config import CharacterConfig, State
from l2_agent.craft import Recipe, Step
from l2_agent.craft.mana import AGAIN_S, AMOUNT, COST, FAILED_S, MADE_FOR, RECHARGE, ManaNeed, RechargePlay, gives
from l2_agent.pilot import Pilot
from l2_agent.session import SessionConfig
from l2_client import packets
from tests.recipe_bench import DATA
from tests.test_buffer import FakeGeo, FakeSession
from tests.test_craft import CRYSTAL, ORE, ROW, Server, hands

CAST, SIT = packets.build_use_skill(RECHARGE), packets.build_request_action_use(0)


class NumbersTest(unittest.TestCase):
    def test_as_in_the_game(self):
        skill = next(s for s in ET.parse(DATA / "stats/skills/01000-01099.xml").getroot().iter("skill")
                     if s.get("id") == str(RECHARGE))
        table = {t.get("name"): [int(v) for v in t.text.split()] for t in skill.iter("table")}
        self.assertEqual(list(AMOUNT), table["#amount"])
        self.assertEqual(list(MADE_FOR), table["#magicLevel"])
        self.assertEqual(list(COST), [a + b for a, b in zip(table["#mpConsume"], table["#mpInitialConsume"])])

    def test_less_for_a_crafter_far_over_it(self):
        self.assertEqual([round(gives(1, level), 1) for level in (30, 33, 34, 38, 43, 60)], [49, 49, 44.1, 24.5, 0, 0])

    def test_what_is_lacking(self):
        char = SimpleNamespace(cur_mp=100.0, max_mp=300)
        self.assertEqual([ManaNeed(mp).lacks(char) for mp in (50, 160, 900)], [0.0, 60.0, 200.0])


class RechargeCase(unittest.TestCase):
    """A crafter with an empty bar and its healer 100 away."""

    def setUp(self):
        self.main, self.me = FakeSession(10000, 10000), FakeSession(10100, 10000)
        self.main.char.object_id, self.main.char.level, self.main.char.cur_mp = 5, 30, 20.0
        self.me.char.skills = [{"id": RECHARGE, "level": 1}]
        window = SimpleNamespace(account="smithh", session=self.me)
        self.pilot = Pilot([window], geo=FakeGeo())
        self.pilot.pool.shutdown()
        self.pilot.pool = None
        self.pilot.attach(self.main)
        self.play = RechargePlay(window, self.pilot, rng=random.Random(3))
        self.pilot.mana = ManaNeed(400.0)
        self.now = time.time()

    def step(self, after=0.0):
        self.now += after
        self.me.sent.clear()
        self.play.step(self.now)
        return list(self.me.sent)


class RechargePlayTest(RechargeCase):
    def test_it_casts_once_a_reuse(self):
        self.assertEqual(self.step(), [packets.build_action(5, 10100, 10000, 0)])
        self.assertEqual(self.step(0.2), [CAST])
        self.me.world.cast_until = self.now + 6.0
        self.assertEqual(self.step(0.2), [])
        self.assertEqual(self.step(8.0), [])  # the reuse
        self.assertEqual(self.step(AGAIN_S - 8.0), [CAST])
        self.assertEqual(self.play.recharges, 1)

    def test_a_cast_that_does_not_begin(self):
        self.step()
        self.step(0.2)
        self.step(buffer.CAST_START_S + 0.1)
        self.assertEqual((self.play.failed_casts, self.step(1.0)), (1, []))
        self.assertEqual(self.step(FAILED_S), [packets.build_action(5, 10100, 10000, 0)])

    def test_not_more_than_the_work_takes(self):
        self.pilot.mana = ManaNeed(60.0)
        self.assertEqual(self.step() + self.step(0.2), [])
        self.pilot.mana = ManaNeed(70.0)
        self.assertTrue(self.step(0.2))

    def test_out_of_mana_it_sits_until_half_of_the_bar(self):
        self.me.char.cur_mp = 40.0
        self.step()
        self.assertEqual(self.play.state, RechargePlay.RESTING)
        self.assertEqual(self.step(20.0), [SIT])
        self.me.world.sitting = True
        self.me.char.cur_mp = 200.0
        self.assertEqual(self.step(5.0), [])
        self.me.char.cur_mp = 260.0
        self.assertEqual(self.step(5.0), [SIT])  # up again
        self.me.world.sitting = False
        self.assertEqual(self.step(1.0), [])
        self.assertTrue(self.step(buffer.STAND_UP_S))
        self.assertEqual(self.step(0.2), [CAST])

    def test_it_comes_close_first(self):
        self.me.at(12000, 10000)
        self.step()
        self.assertTrue(self.play.walker.busy)
        self.assertNotIn(CAST, self.me.sent)

    def test_a_buffer_while_nothing_is_crafted(self):
        for mana, skills, level in ((None, 1, 30), (ManaNeed(400.0), 0, 30), (ManaNeed(400.0), 1, 60)):
            self.pilot.mana, self.main.char.level = mana, level
            self.me.char.skills = [{"id": RECHARGE, "level": 1}] * skills
            self.step()
            self.assertEqual(self.play.state, buffer.FOLLOW)

    def test_attacked_it_defends_itself(self):
        self.me.entries[7] = {"name": "Wolf", "x": 10150, "y": 10000, "z": 0, "attacking_me_until": self.now + 60}
        self.step()
        self.assertEqual(self.play.state, buffer.DEFEND)


class WorkshopTest(unittest.TestCase):
    def test_it_tells_what_the_work_still_takes(self):
        s, told = Server({ORE: 9, CRYSTAL: 3}, known={20}), []
        _, shop, recipe = hands(s)
        shop.tell_mana = told.append
        shop.craft(recipe, 3)
        self.assertEqual(told, [120, 80, 40, 0])

    def test_the_steps_to_come_count(self):
        s, told = Server({ORE: 9, CRYSTAL: 3}, known={20}), []
        _, shop, recipe = hands(s)
        shop.tell_mana = told.append
        shop.work([Step(recipe, 1), Step(Recipe.of(ROW), 2)])
        self.assertEqual(told, [120, 0, 80, 40, 0])

    def test_a_refused_work_asks_nobody(self):
        told = []
        _, shop, recipe = hands(Server({ORE: 9, CRYSTAL: 3}))
        shop.tell_mana = told.append
        shop.craft(recipe)
        self.assertEqual(told, [0.0])


class AgentTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.enterContext(mock.patch.object(agent_module, "GeoMap", lambda: None))

    def agent(self):
        a = Agent("smith", [SessionConfig(account="smith", password="x")], CharacterConfig(state_dir=self.dir), self.dir,
                  healer=True)
        if a.pilot is not None:
            self.addCleanup(a.pilot.pool.shutdown)
        return a

    def test_the_raised_healer_is_a_window(self):
        State(raised=30).save(self.dir / "state_smithh.json")
        a = self.agent()
        self.assertEqual([w.account for w in a.pilot.windows], ["smithh"])
        self.assertEqual([c.account for c in a.characters], ["smith"])
        a._mana_wanted(80.0)
        self.assertEqual(a.pilot.mana, ManaNeed(80.0))
        a._mana_wanted(0.0)
        self.assertIsNone(a.pilot.mana)

    def test_none_before(self):
        self.assertIsNone(self.agent().pilot)

    def test_it_goes_to_the_crafter_when_raised(self):
        (self.dir / "status").mkdir()
        (self.dir / "status" / "smith.json").write_text(json.dumps({"level": 30, "position": [1, 2, 3]}))
        a, went = self.agent(), []
        a.playing = SimpleNamespace(account="smithh", traveller=SimpleNamespace(reach=lambda p: went.append(p) or True))
        a._to_the_crafter()
        a.playing.account = "smith"
        a._to_the_crafter()
        self.assertEqual([(p.x, p.y, p.z) for p in went], [(1, 2, 3)])


if __name__ == "__main__":
    unittest.main()
