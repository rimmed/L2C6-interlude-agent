"""
What a player wants of the game: the aims drawn from its persona, the goals and ways, how they change, the watcher that
tells them of the real game, and that they move the agent's wishes only a little.

    python -m unittest tests.test_aims
"""

import json
import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from l2_agent.aims import PlayerPlan, PlayerView
from l2_agent.aims.aim import AIMS, Aims
from l2_agent.aims.exp import STARTS, level_of, share
from l2_agent.aims.goal import GOALS, Goal
from l2_agent.aims.plan import LIFT
from l2_agent.aims.watch import FRIEND_AT, LOGIN_S, PlanWatch
from l2_agent.aims.way import WAYS
from l2_agent.clan.leaning import ClanLeaning
from l2_agent.llm.prompts import plan_system
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.society.clan_talk import ClanTalk
from l2_agent.society.party_wish import PartyWish
from l2_agent.store import file_record

USUAL = {"trade": 0.3, "craft": 0.3, "talk": 0.3, "team": 0.3, "fight": 0.3}


def persona(**values) -> Persona:
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


def plan_of(seed: int = 1, path: Path | None = None, **values) -> PlayerPlan:
    return PlayerPlan.new(persona(**values), f"p{seed}", path and file_record(path), random.Random(seed))


class AimTest(unittest.TestCase):
    """What a persona wants."""

    def test_the_character_says_what_it_wants(self):
        for values, aim in (({"economy": 0.9, "risk": 0.8, "conscientiousness": 0.3}, "trade"),
                            ({"economy": 0.8, "conscientiousness": 0.9, "exploration": 0.2}, "craft"),
                            ({"teamplay": 0.9, "agreeableness": 0.8}, "together"),
                            ({"social": 0.9, "extraversion": 0.9}, "people"), ({"social": 0.8, "extraversion": 0.1}, "talking"),
                            ({"exploration": 0.9, "openness": 0.8}, "world"), ({"progress": 0.95}, "growth"),
                            ({"status": 0.95, "extraversion": 0.7}, "renown"),
                            ({"progress": 0.1, "conscientiousness": 0.2, "status": 0.3}, "fun")):
            self.assertEqual(Aims.of(persona(**values), USUAL).names[0], aim, values)

    def test_every_aim_is_somebodys_and_none_is_everybodys(self):
        first = Counter(Aims.of(Persona.draw(f"a{i}"), USUAL).names[0] for i in range(600))
        for aim in AIMS.values():
            self.assertTrue(0.04 < first[aim.name] / 600 < 0.25 if aim.open else not first[aim.name], (aim.name, first))

    def test_one_to_three_that_add_up(self):
        for i in range(100):
            aims = Aims.of(Persona.draw(f"b{i}"), USUAL)
            self.assertIn(len(aims.wanted), (1, 2, 3))
            self.assertAlmostEqual(sum(w.weight for w in aims.wanted), 1.0, delta=0.01)

    def test_the_tables_fit_together(self):
        for way in WAYS.values():
            self.assertTrue(set(way.serves) <= set(AIMS), way.name)
        for aim in AIMS.values():
            if aim.open:
                self.assertTrue([w for w in WAYS.values() if aim.name in w.serves and w.able(PlayerView(level=15))], aim.name)
                self.assertTrue([g for g in GOALS if g.aim == aim.name and g.much(PlayerView(level=15, adena=10**6))], aim.name)
                self.assertTrue(set(aim.feeds) & {g.event for g in GOALS if g.aim == aim.name} or aim.name == "trade", aim.name)

    def test_the_levels(self):
        self.assertEqual([level_of(STARTS[i]) for i in (0, 19, 39)], [1, 20, 40])
        self.assertAlmostEqual(share(20, STARTS[20] - STARTS[19]), 1.0)


class PlanTest(unittest.TestCase):
    """The goal, the ways and the aims through the hours of play."""

    def test_a_lift_is_small(self):
        for i in range(200):
            plan = PlayerPlan.new(Persona.draw(f"c{i}"), f"c{i}", rng=random.Random(i))
            plan.begin(PlayerView(level=25, adena=300_000, crafter=i % 3 == 0, clan=i % 2 == 0, friends=i % 4))
            self.assertTrue(plan.ways)
            for step in ("hunt", "party", "quest", "market_sell", "craft", "clan"):
                self.assertLessEqual(abs(plan.lift(step)), LIFT)

    def test_a_dwarf_is_one_way_of_many(self):
        ways = Counter()
        for i in range(60):
            plan = plan_of(i, economy=0.9, risk=0.7)
            plan.begin(PlayerView(level=25, adena=400_000))
            ways[plan.ways[0]] += 1
        self.assertTrue({"resell", "sell_loot", "gather"} <= set(ways), ways)
        self.assertNotIn("craft_sale", ways)

    def test_the_way_is_kept_for_some_hours_and_left_when_nothing_comes_of_it(self):
        view = PlayerView(level=25, adena=300_000)
        plan = plan_of(3, progress=0.95)
        plan.begin(view)
        first = plan.ways[0]
        for _ in range(6):
            plan.played(0.25, view)
        self.assertEqual(plan.ways[0], first)
        for _ in range(60):
            plan.played(0.25, view)
        self.assertGreater(plan.tally.ways, 0)

    def test_a_goal_reached_is_a_joy_and_another_follows(self):
        view = PlayerView(level=25)
        plan = plan_of(4, progress=0.95)
        plan.tonight, plan.goal = "growth", Goal("levels", 2.0, 0.0, 10.0)
        before = plan.content.of("growth")
        plan.note("level_up", 2.0)
        plan.played(0.25, view)
        self.assertEqual(plan.tally.reached, 1)
        self.assertGreater(plan.content.of("growth"), before)
        self.assertEqual(plan.goal.kind, "gear")

    def test_goals_missed_again_and_again_change_what_it_wants(self):
        view = PlayerView(level=25)
        plan = plan_of(5, progress=0.75, teamplay=0.7, agreeableness=0.6)
        plan.begin(view)
        for _ in range(400):
            plan.played(0.5, view)
        self.assertGreater(plan.tally.missed, 1)
        self.assertGreater(plan.tally.aims, 0)

    def test_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "aims" / "a.json"
            plan = plan_of(6, path, social=0.9)
            plan.begin(PlayerView(level=20))
            plan.note("talked", 5)
            plan.met["Ann"] = 2
            plan.played(1.0, PlayerView(level=20))
            plan.save()
            again = PlayerPlan.load(file_record(path), plan.persona, "p6")
            self.assertEqual((again.aims, again.ways, again.goal, again.met, again.content),
                             (plan.aims, plan.ways, plan.goal, plan.met, plan.content))
            kept = json.loads(path.read_text(encoding="utf-8"))
            path.write_text(json.dumps({**kept, "aims": [{"aim": "gone", "weight": 1.0}]}), encoding="utf-8")
            self.assertTrue(PlayerPlan.load(file_record(path), plan.persona, "p6").aims.wanted)
            path.write_text("{", encoding="utf-8")
            self.assertTrue(PlayerPlan.load(file_record(path), plan.persona, "p6").aims.wanted)


class WishTest(unittest.TestCase):
    """What the aims move elsewhere."""

    def test_the_party_wish(self):
        wish = PartyWish(persona(), random.Random(1))
        status = {"level": 25, "class_id": 1}
        usual = wish.value(status, "", 0.0)
        self.assertAlmostEqual(wish.value({**status, "aims": {"party": 0.2}}, "", 0.0), usual + 0.2)
        self.assertAlmostEqual(wish.value({**status, "aims": {"party": -0.1}}, "", 0.0), usual - 0.1)

    def test_the_clan_leaning(self):
        usual = ClanLeaning.of(persona())
        self.assertEqual(usual.lifted(), usual)
        self.assertEqual((usual.kind, usual.lifted(0.2).kind), ("open", "seeker"))
        talk = ClanTalk(persona(), random.Random(1))
        talk.told({"name": "A", "aims": {"clan": 0.25, "lead": 0.2}})
        self.assertTrue(talk.leaning.founder and talk.choice.leaning is talk.leaning and talk.leader.leaning is talk.leaning)
        talk.told({"name": "A"})
        self.assertEqual(talk.leaning, usual)

    def test_the_language_model_is_told(self):
        status = {"name": "A", "level": 20, "class_id": 1}
        self.assertNotIn("What you want", plan_system(status, {}))
        self.assertIn("хоче рости", plan_system({**status, "aims": {"brief": "хоче рости"}}, {}))


class Clan(SimpleNamespace):
    """A clan as the session shows it."""

    def __init__(self):
        super().__init__(in_clan=False, name="", leader="", members={}, listed_at=0.0)

    def is_leader(self, name):
        return self.in_clan and self.leader == name

    def settling(self, _now):
        return False

    def online(self):
        return list(self.members)


class WatchTest(unittest.TestCase):
    """The events of a session as the plan hears of them."""

    def setUp(self):
        self.now = 1000.0
        self.session = SimpleNamespace(
            char=SimpleNamespace(level=20, exp=float(STARTS[19]), class_id=1, object_id=1), adena=1000, party=None, chat=[],
            own_windows=set(), clan=Clan(), tickers=[], world=SimpleNamespace(dead=False, ready=True),
            conn=SimpleNamespace(character_name="Me"))
        self.log = SimpleNamespace(listener=None)
        self.character = SimpleNamespace(
            session=self.session, state=SimpleNamespace(done_quests=[]), market=SimpleNamespace(log=self.log), _step=("hunt",),
            mood=SimpleNamespace(boredom=0.0), traveller=SimpleNamespace(here=SimpleNamespace(name="Gludio")))
        self.plan = plan_of(1)
        self.heard = Counter()
        note = self.plan.note
        self.plan.note = lambda event, amount=1.0: (self.heard.update({event: amount}), note(event, amount))
        self.watch = PlanWatch(self.plan, self.character, lambda: self.now)

    def go(self, seconds: float = 10.0) -> None:
        for _ in range(int(seconds / 10)):
            self.now += 10.0
            for tick in self.session.tickers:
                tick(self.now)

    def test_growth(self):
        self.go()
        self.assertFalse(set(self.heard) - {"calm_hour", "hunt_hour"}, self.heard)
        self.session.char.exp += (STARTS[20] - STARTS[19]) / 2
        self.go()
        self.assertAlmostEqual(self.heard["xp_share"], 0.5, 3)
        self.session.char.level, self.session.char.exp = 21, float(STARTS[20])
        self.character.state.done_quests.append(5)
        self.character.traveller.here.name = "Dion"
        self.session.world.dead = True
        self.go(30)
        self.assertEqual([self.heard[e] for e in ("level_up", "quest_done", "new_place", "died")], [1, 1, 1, 1])

    def test_companions(self):
        party = SimpleNamespace(leader_id=1, members={2: {"name": "Ann"}, 3: {"name": "MyBuffer"}})
        self.session.own_windows = {"mybuffer"}
        for _ in range(FRIEND_AT):
            self.session.party = party
            self.go(3600)
            self.session.party = None
            self.go()
        self.assertEqual((self.heard["met_again"], self.heard["friend"]), (FRIEND_AT - 1, 1))
        self.assertEqual(self.plan.met, {"Ann": FRIEND_AT})
        self.assertAlmostEqual(self.heard["party_hour"], FRIEND_AT, 1)
        self.assertAlmostEqual(self.heard["led_hour"], FRIEND_AT, 1)
        self.assertEqual(self.watch.view().friends, 1)

    def test_the_clan_it_was_in_at_the_login_is_no_news(self):
        clan = self.session.clan
        self.go()
        clan.__dict__.update(in_clan=True, name="Wolves", leader="Boss", members=dict.fromkeys("abcd"), listed_at=1.0)
        self.go(LOGIN_S * 2)
        self.assertFalse(self.heard["clan_joined"] + self.heard["clan_founded"])
        self.assertGreater(self.heard["clan_hour"], 0)

    def test_a_clan_joined_and_one_founded(self):
        clan = self.session.clan
        self.go(LOGIN_S * 2)
        clan.__dict__.update(in_clan=True, name="Wolves", leader="Boss", members=dict.fromkeys("abcd"), listed_at=1.0)
        self.go()
        self.assertEqual(self.heard["clan_joined"], 1)
        clan.__dict__.update(in_clan=False)
        self.go()
        clan.__dict__.update(in_clan=True, name="Mine", leader="Me", members={"me": 1})
        self.go()
        clan.members["ann"] = 1
        self.go()
        self.assertEqual((self.heard["clan_founded"], self.heard["clan_grew"], self.heard["clan_joined"]), (1, 1, 1))

    def test_talk(self):
        def line(own, channel="say"):
            self.session.chat.append({"time": self.now + 1.0, "channel": channel, "own": own, "name": "x", "text": "привіт"})
            self.go()
        line(False)
        line(True, "trade")
        self.assertFalse(self.heard["talked"] + self.heard["spoke_first"])
        line(True)
        line(False)
        line(True)
        self.assertEqual((self.heard["spoke_first"], self.heard["talked"]), (1, 1))

    def test_the_market(self):
        tell = self.log.listener
        tell({"kind": "craft", "item_id": 1463, "runs": 3})
        tell({"kind": "deal", "side": "bought", "item_id": 99, "count": 1, "price": 500})
        tell({"kind": "store_deal", "store": "sell", "item_id": 1463, "count": 100, "price": 11})
        tell({"kind": "offline_back", "store": "sell", "deals": [{"item_id": 99, "count": 1, "price": 800}]})
        tell({"kind": "store_close", "store": "sell", "deals": []})
        tell({"kind": "store_close", "store": "buy", "deals": []})
        tell({"kind": "deal", "player": "Ann", "status": "done", "give": {"7": 1}, "take": {"57": 900}})
        tell({"kind": "deal", "player": "Ann", "status": "cancelled", "give": {"7": 1}, "take": {"57": 900}})
        self.assertEqual({e: self.heard[e] for e in ("crafted", "work_sold", "resold", "sold", "unsold", "haggled", "trade_adena")},
                         {"crafted": 3, "work_sold": 1, "resold": 1, "sold": 3, "unsold": 1, "haggled": 1, "trade_adena": 2800.0})

    def test_steps_and_the_hours_of_play(self):
        for step in ("hunt", "quest", "hunt", "gear"):
            self.watch.step_done((step, 1), True)
        self.watch.step_done(("craft",), False)
        self.assertEqual((self.heard["change"], self.heard["gear"]), (3, 1))
        self.go(3600)
        self.now += 7200.0  # out of the game
        self.go(10)
        self.watch.close()
        self.assertAlmostEqual(self.plan.hours, 1.0, 1)
        self.assertFalse(self.session.tickers)

    def test_what_the_society_reads(self):
        status = self.watch.status()
        self.assertEqual(status["party"], round(self.plan.lift("party"), 3))
        self.assertTrue(status["brief"].startswith("хоче "))


if __name__ == "__main__":
    unittest.main()
