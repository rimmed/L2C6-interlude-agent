"""
What a player lacks, what it does about it and the characters it raises for it (:mod:`l2_agent.roster`). No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_roster``.
"""

import json
import random
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent import agent as agent_module
from l2_agent.agent import Agent
from l2_agent.character import Character
from l2_agent.config import CharacterConfig, State
from l2_agent.craft.mana import RECHARGE, ManaNeed
from l2_agent.mind.directives import DirectiveBook, parse_command
from l2_agent.mind.mind import Mind
from l2_agent.persona import Mood, Persona
from l2_agent.pilot import Pilot
from l2_agent.playsim.needs import EMPTY, LIVE, NeedWorld
from l2_agent.roster import MEMBERS, NeedBook, RemedyChoice, Roster, SessionChoice, Situation
from l2_agent.roster.book import Tries
from l2_agent.roster.helper import BATTLE_HEAL, HEAL, HelperPlay
from l2_agent.roster.need import BUFFS, GEAR, HEALING, MANA, MATERIALS, NOVELTY, SHOTS
from l2_agent.roster.remedy import HEALER_CLASSES, SMITH, Wanted, professions_of
from l2_agent.roster.roster import GIVEN_UP, MOST
from l2_agent.roster.sense import BuffsSense, HealingSense, ManaSense, MaterialsSense, NeedWatch, ShotsSense
from l2_agent.session import SessionConfig
from l2_agent.store import FileStore, file_record
from l2_agent.window import Window
from l2_client import packets
from tests.test_buffer import FakeGeo, FakeSession


def persona(**values) -> Persona:
    p = Persona.draw("roster")
    for group in (p.traits, p.motives):
        group.update(dict.fromkeys(group, 0.5))
        group.update({k: v for k, v in values.items() if k in group})
    return p


PATIENT, HASTY = {"conscientiousness": 0.9, "economy": 0.9}, {"conscientiousness": 0.1, "economy": 0.1}


def book(losses: dict[str, float], sessions: int = 5, path: Path | None = None) -> NeedBook:
    """Who has lost so many hours of ten in each of its sessions."""
    b = NeedBook(path and file_record(path))
    for _ in range(sessions):
        b.played(5.0, {k: v / 2.0 for k, v in losses.items()})
        b.end_session()
    return b


def vain(b: NeedBook, kind: str, *remedies: str) -> NeedBook:
    """All of these were tried and did not help."""
    for remedy in remedies:
        for _ in range(4):
            b.take(kind, remedy)
            b.played(5.0, {kind: 1.5})
            b.end_session()
    return b


class Folder(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def status(self, account, **values):
        (self.dir / "status").mkdir(exist_ok=True)
        (self.dir / "status" / f"{account}.json").write_text(json.dumps(values))

    def roster(self, **traits) -> Roster:
        return Roster("a", persona(**traits), SessionConfig(account="one", password="x"), FileStore(self.dir))


class BookTest(Folder):
    def test_hours_of_ten_and_what_is_felt(self):
        b = book({GEAR: 3.0, BUFFS: 0.1})
        self.assertAlmostEqual(b.loss(GEAR), 3.0, delta=0.3)
        self.assertEqual([(n.kind, n.sessions) for n in b.needs()], [(GEAR, 5)])

    def test_the_first_minutes_say_little(self):
        b = NeedBook()
        b.played(0.1, {GEAR: 0.1})
        self.assertLess(b.loss(GEAR), 0.5)

    def test_a_short_session_goes_on(self):
        b = book({GEAR: 3.0}, 2)
        b.played(0.1, {GEAR: 0.03})
        self.assertFalse(b.end_session())
        self.assertEqual(b.troubles[GEAR].sessions, 2)

    def test_what_did_not_help_is_trusted_less_and_tried_again_later(self):
        b = book({GEAR: 3.0})
        vain(b, GEAR, "buy")
        tried = b.chance(GEAR, "buy", 0.6)
        self.assertLess(tried, 0.3)
        b.take(GEAR, "")
        for _ in range(60):
            b.played(5.0, {GEAR: 1.5})
            b.end_session()
        self.assertGreater(b.chance(GEAR, "buy", 0.6), 0.5)

    def test_what_helped_is_trusted_more(self):
        b = book({GEAR: 3.0})
        b.take(GEAR, "buy")
        b.played(5.0, {GEAR: 0.1})
        b.end_session()
        self.assertGreater(b.chance(GEAR, "buy", 0.6), 0.6)

    def test_a_remedy_answers_only_for_the_time_after_it_was_taken_up(self):
        b = book({GEAR: 3.0})
        b.played(4.0, {GEAR: 2.0})  # the session before a crash; the player starts again and decides now
        b.take(GEAR, "buy")
        b.played(2.0, {GEAR: 0.0})
        b.end_session()
        self.assertEqual((b.known["gear/buy"].tries, b.known["gear/buy"].helped), (1.0, 1))

    def test_a_few_minutes_judge_no_remedy(self):
        b = book({GEAR: 3.0})
        b.played(4.0, {GEAR: 2.0})
        b.take(GEAR, "buy")
        b.played(0.1, {GEAR: 0.05})
        self.assertTrue(b.end_session())
        self.assertEqual(b.known, {})

    def test_what_was_judged_by_the_old_measure_is_forgotten(self):
        path = self.dir / "needs" / "a.json"
        b = vain(book({GEAR: 3.0}, path=path), GEAR, "buy")
        b.save()
        kept = json.loads(path.read_text())
        del kept["judged"]
        path.write_text(json.dumps(kept))
        old = NeedBook.load(file_record(path))
        self.assertEqual((old.known, old.loss(GEAR)), ({}, b.loss(GEAR)))

    def test_of_the_measure_before_only_the_goods_are_forgotten(self):
        path = self.dir / "needs" / "a.json"
        b = vain(vain(book({GEAR: 3.0, MATERIALS: 1.5}, path=path), GEAR, "buy"), MATERIALS, "buy")
        b.save()
        path.write_text(json.dumps({**json.loads(path.read_text()), "judged": 2}))
        old = NeedBook.load(file_record(path))
        self.assertEqual((list(old.known), old.loss(GEAR), old.loss(MATERIALS)), (["gear/buy"], b.loss(GEAR), 0.0))

    def test_the_file(self):
        path = self.dir / "needs" / "a.json"
        b = book({GEAR: 3.0}, path=path)
        b.take(GEAR, "buy")
        b.save()
        self.assertEqual(NeedBook.load(file_record(path)), b)
        path.write_text("{")
        self.assertEqual(NeedBook.load(file_record(path)).needs(), [])


class ChoiceTest(unittest.TestCase):
    NOW = Situation(level=25, class_id=1)

    def wants(self, b, traits, now=NOW, leaning=""):
        wanted = RemedyChoice(persona(**traits), b).character(now, leaning)
        return wanted.kind.name if wanted else ""

    def test_what_was_not_tried_comes_first(self):
        b = book({GEAR: 4.0, SHOTS: 3.0})
        self.assertEqual(self.wants(b, PATIENT), "")
        b.known = {f"{k}/{r}": Tries(4.0, 0.0) for k in (GEAR, SHOTS) for r in ("buy", "order", "swap", "gather")}
        self.assertEqual(self.wants(b, PATIENT), "crafter")

    def test_an_empty_market_makes_a_patient_player_raise_a_crafter(self):
        losses = {GEAR: 3.0, SHOTS: 2.0}
        self.assertEqual(self.wants(book(losses), PATIENT), "")  # it buys first
        empty = vain(vain(book(losses), GEAR, "buy", "order", "swap", "gather"), SHOTS, "buy", "order")
        self.assertEqual(self.wants(empty, PATIENT), "crafter")
        self.assertEqual(self.wants(empty, HASTY), "")

    def test_a_loner_that_dies_raises_a_healer(self):
        b = vain(book({HEALING: 3.0, BUFFS: 1.5}), HEALING, "careful")
        self.assertEqual(self.wants(b, {**PATIENT, "teamplay": 0.0, "social": 0.0}), "healer")
        self.assertEqual(self.wants(b, {**PATIENT, "teamplay": 0.9, "social": 0.9}), "")

    def test_bad_luck_is_no_reason(self):
        b = book({HEALING: 4.0}, 2)
        self.assertEqual(self.wants(b, {**PATIENT, "teamplay": 0.0, "social": 0.0}), "")

    def test_the_next_one_is_dearer(self):
        b = vain(book({HEALING: 3.0, BUFFS: 1.5}), HEALING, "careful")
        choice = RemedyChoice(persona(teamplay=0.0, social=0.0, **PATIENT), b)
        gains = [w.gain if (w := choice.character(Situation(25, 1, others=n))) else 0.0 for n in range(8)]
        self.assertEqual(gains, sorted(gains, reverse=True))
        self.assertEqual(gains[-1], 0.0)

    def test_the_level_it_is_needed_at(self):
        b = book({MANA: 6.0, HEALING: 5.0})
        b.known = {"mana/small_batches": Tries(4.0, 0.0), "healing/careful": Tries(4.0, 0.0)}
        choice = RemedyChoice(persona(teamplay=0.0, social=0.0, **PATIENT), b)
        self.assertEqual(choice.character(Situation(20)).level, 30)
        self.assertEqual(choice.character(Situation(38)).level, 34)

    def test_a_crafter_for_the_grade_of_the_main_one(self):
        """2027-01-01: three players of level 40 raised one to level 20, who can make nothing of C."""
        losses = {GEAR: 3.0, SHOTS: 2.0}
        empty = vain(vain(book(losses), GEAR, "buy", "order", "swap", "gather"), SHOTS, "buy", "order")
        choice = RemedyChoice(persona(**PATIENT), empty)
        near, far = choice.character(Situation(30, 1)), choice.character(Situation(38, 1))
        self.assertEqual((near.kind.name, near.level), ("crafter", 20))
        self.assertTrue(far is None or far.level == 36 and far.gain < near.gain)
        self.assertIsNone(choice.character(Situation(55, 2)))

    def test_no_second_one_of_the_same_trade(self):
        """2027-01-01: two Scavengers raised a Scavenger."""
        empty = vain(vain(book({GEAR: 3.0, SHOTS: 2.0}), GEAR, "buy", "order", "swap", "gather"), SHOTS, "buy", "order")
        self.assertEqual(self.wants(empty, PATIENT), "crafter")
        for now in (Situation(25, SMITH), Situation(25, 57), Situation(25, 1, others=1, kinds=frozenset({"crafter"}))):
            self.assertNotEqual(self.wants(empty, PATIENT, now), "crafter")
        goods = vain(book({MATERIALS: 5.0}), MATERIALS, "buy", "swap", "gather")
        self.assertEqual(self.wants(goods, PATIENT, Situation(30, SMITH)), "gatherer")
        self.assertEqual(self.wants(goods, PATIENT, Situation(30, 54)), "")

    def test_it_puts_it_off_now_and_then(self):
        choice = RemedyChoice(persona(teamplay=0.0, social=0.0, **PATIENT), vain(book({HEALING: 5.0}), HEALING, "careful"))
        rng = random.Random(1)
        made = sum(choice.makes(self.NOW, rng) is not None for _ in range(400)) / 400
        self.assertTrue(0.15 < made < 0.35)

    def test_what_it_does_with_the_one_it_has(self):
        choice = RemedyChoice(persona(teamplay=0.9, social=0.9), book({GEAR: 3.0, HEALING: 2.0}))
        self.assertEqual(choice.decide(self.NOW), {GEAR: "buy", HEALING: "party"})
        self.assertNotEqual(choice.decide(Situation(level=8))[HEALING], "party")

    def test_classes(self):
        self.assertEqual(list(professions_of(MEMBERS["crafter"], persona())), [SMITH])
        self.assertEqual(set(professions_of(MEMBERS["healer"], persona())), set(HEALER_CLASSES))
        self.assertNotIn(1, professions_of(MEMBERS["fresh"], persona(), 1))


class RosterTest(Folder):
    def wanted(self, kind="healer", needs=(HEALING,), level=21):
        return SimpleNamespace(kind=MEMBERS[kind], needs=needs, level=level, gain=5.0)

    def test_it_is_kept_and_the_account_is_its_own(self):
        r = self.roster()
        member = r.add(self.wanted())
        self.assertEqual((member.account, r.main, r.others), ("one_2", "one", ["one_2"]))
        again = self.roster()
        self.assertEqual(again.members, r.members)
        login = again.login("one_2")
        self.assertEqual(login.account, "one_2")
        self.assertIn(login.newcomer.look([])["class_id"], (10, 25, 38))

    def test_one_at_a_time_and_not_without_end(self):
        r = self.roster()
        r.add(self.wanted())
        self.assertIsNone(r.add(self.wanted("crafter")))
        while r.raising:
            r.raising.grown = True
            r.add(self.wanted())
        self.assertEqual(len(r.members), MOST - 1)

    def test_raised_given_up_and_raised_on(self):
        r = self.roster()
        m = r.add(self.wanted())
        self.status("one_2", level=21, class_id=10)
        r.look()
        self.assertFalse(m.grown)  # without its class
        self.status("one_2", level=21, class_id=15)
        self.status("one", level=25)
        r.look()
        self.assertTrue(m.grown)
        self.status("one", level=34)
        r.look()
        self.assertEqual((m.grown, m.goal), (False, 30))
        for _ in range(GIVEN_UP):
            r.played("one", 3.0)
        self.assertEqual((m.given_up, r.raising), (True, None))
        r.played("one_2", 3.0)
        self.assertFalse(m.given_up)

    def test_the_window_beside_leaves_what_is_known_of_the_helper(self):
        r = self.roster()
        r.add(self.wanted()).grown = True
        self.status("one", level=25, position=[0, 0, 0])
        self.status("one_2", level=20, class_id=15, position=[5, 5, 0])
        me = FakeSession(100, 0)
        me.char.level, me.char.class_id = 21, 15
        me.leave = lambda: None
        window = Window(SessionConfig(account="one_2"), state_dir=self.dir)
        window._status(1.0)  # not in the game yet
        self.assertEqual(r.status("one_2")["level"], 20)
        window.session = me
        window._status(2.0)
        window.leave()
        now = r.status("one_2")
        self.assertEqual((now["level"], now["class_id"], now["position"], now["window"]), (21, 15, [100, 0, 0], "left"))
        r.look()
        self.assertTrue(r.members[0].grown)
        self.assertEqual(SessionChoice(r, NeedBook(), random.Random(1)).beside("one"), ["one_2"])

    def test_no_word_of_a_helper_is_no_reason_to_raise_it_again(self):
        r = self.roster()
        r.add(self.wanted()).grown = True
        self.status("one", level=25)
        self.status("one_2", window="left")
        r.look()
        self.assertTrue(r.members[0].grown)

    def test_one_it_likes_better_becomes_the_main_one(self):
        r = self.roster()
        r.add(self.wanted("fresh", (NOVELTY,), 20))
        self.status("one_2", level=20, class_id=1)
        r.played("one", 5.0)
        r.played("one_2", 6.0)
        self.assertEqual((r.main, r.others, self.roster().main), ("one_2", ["one"], "one_2"))

    def test_those_raised_before_stay(self):
        State(raised=30).save(FileStore(self.dir).record("state", "oneh"))
        r = self.roster()
        self.assertEqual([(m.account, m.kind) for m in r.members], [("oneh", "healer")])
        self.assertEqual((r.login("oneh").password, r.login("oneh").newcomer), ("oneh" + "pw", None))

    def test_a_damaged_file_leaves_the_first(self):
        (self.dir / "roster").mkdir()
        (self.dir / "roster" / "a.json").write_text("{")
        self.assertEqual(self.roster().others, [])

    def played(self, r, b, times=1500):
        choice = SessionChoice(r, b, random.Random(1))
        return sum(choice.plays() == "one_2" for _ in range(times)) / times

    def test_the_worse_the_need_the_more_sessions(self):
        r = self.roster()
        m = r.add(self.wanted())
        bad, mild, none = (self.played(r, book({HEALING: v})) for v in (3.0, 0.6, 0.0))
        self.assertTrue(bad > mild + 0.1 > none + 0.2, (bad, mild, none))
        m.grown = True
        self.assertEqual(self.played(r, book({HEALING: 3.0})), 0.0)

    def test_sought_work_keeps_a_trader_with_the_main_character(self):
        r, b = self.roster(), book({HEALING: 3.0})
        r.add(self.wanted())
        r.persona.motives["economy"] = 1.0
        before = self.played(r, b)
        self.status("one", level=25, sought=True)
        self.assertLess(self.played(r, b), before / 3)
        r.persona.motives["economy"] = 0.0
        self.assertAlmostEqual(self.played(r, b), before, delta=0.05)

    def test_the_helper_stands_beside_when_it_is_near(self):
        r, b = self.roster(), book({HEALING: 3.0})
        r.add(self.wanted()).grown = True
        choice = SessionChoice(r, b, random.Random(1))
        self.status("one", level=25, position=[0, 0, 0])
        self.status("one_2", level=21, class_id=15, position=[100, 0, 0])
        self.assertEqual((choice.beside("one"), choice.beside("one_2")), (["one_2"], []))
        self.status("one_2", level=21, class_id=15, position=[90_000, 0, 0])
        self.assertEqual(choice.beside("one"), [])
        self.assertGreater(self.played(r, b), 0.3)  # it has to come first


class AgentTest(Folder):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(agent_module, "GeoMap", lambda: None))
        person = persona(teamplay=0.0, social=0.0, **PATIENT)
        self.enterContext(mock.patch.object(agent_module.Persona, "load", lambda *_: person))

    def agent(self, draw=0.0, **cfg):
        rng = random.Random(1)
        rng.random = lambda: draw
        with mock.patch.object(agent_module.random, "Random", lambda *_: rng):
            a = Agent("a", [SessionConfig(account="one", password="x")],
                      CharacterConfig(state_dir=self.dir, market=True, **cfg), self.dir)
        if a.pilot is not None:
            self.addCleanup(a.pilot.pool.shutdown)
        return a

    def lacks(self, **losses):
        """And has tried what else there is."""
        b = book(losses, path=self.dir / "needs" / "a.json")
        for kind in losses:
            vain(b, kind, "careful")
        b.save()
        self.status("one", level=25, class_id=1, position=[0, 0, 0])

    def test_without_a_need_it_plays_the_one_it_has(self):
        a = self.agent()
        self.assertEqual(([c.account for c in a.characters], a.pilot, a.roster.others), (["one"], None, []))
        self.assertIsNotNone(a.characters[0].needs)

    def test_a_need_makes_it_raise_another_and_play_it(self):
        self.lacks(healing=5.0)
        a = self.agent()
        c = a.characters[0]
        self.assertEqual((c.account, a.roster.members[0].kind, a.home), ("one_2", "healer", "one"))
        self.assertEqual((c.cfg.goal_level, c.needs), (21, None))
        self.assertEqual([c.account for c in self.agent(0.99).characters], ["one"])

    def test_it_thinks_again_until_the_character_is_made(self):
        def planned():  # it has made up its mind, and played the main one that evening
            shutil.rmtree(self.dir / "roster", ignore_errors=True)
            r = Roster("a", persona(), SessionConfig(account="one"), FileStore(self.dir))
            r.add(Wanted(MEMBERS["healer"], (HEALING,), 30, 5.0))

        self.lacks(healing=5.0)
        planned()
        self.assertEqual([(m.kind, m.goal) for m in self.agent(0.99).roster.members], [("healer", 21)])
        planned()
        self.status("one", level=25, class_id=15)  # it can heal itself
        self.assertEqual(self.agent(0.99).roster.members, [])
        planned()
        self.status("one_2", level=3, class_id=10)
        self.assertEqual([m.kind for m in self.agent(0.99).roster.members], ["healer"])

    def test_who_comes_back_after_a_crash_does_not_think_of_another(self):
        self.lacks(healing=5.0)
        b = NeedBook.load(FileStore(self.dir).record("needs", "a"))
        b.played(0.2, {HEALING: 0.1})
        b.save()
        self.assertEqual(self.agent().roster.members, [])

    def test_with_a_mind_it_goes_on_at_the_level(self):
        self.lacks(healing=5.0)
        self.assertEqual(self.agent(mind=True).characters[0].cfg.goal_level, 0)

    def test_the_raised_helper_is_a_window(self):
        self.lacks(healing=5.0)
        self.agent()
        self.status("one_2", level=21, class_id=15, position=[0, 0, 0])
        a = self.agent(0.99)
        self.assertEqual([c.account for c in a.characters], ["one"])
        self.assertEqual([w.account for w in a.pilot.windows], ["one_2"])
        a._mana_wanted(80.0)
        self.assertEqual(a.pilot.mana, ManaNeed(80.0))
        a._mana_wanted(0.0)
        self.assertIsNone(a.pilot.mana)

    def test_the_raised_helper_goes_to_the_main_one(self):
        self.lacks(healing=5.0)
        a, went = self.agent(), []
        self.status("one", level=25, position=[1, 2, 3])
        a.playing = SimpleNamespace(account="one_2", left_offline=False,
                                    session=SimpleNamespace(char=SimpleNamespace(level=20)),
                                    traveller=SimpleNamespace(reach=lambda p: went.append((p.x, p.y, p.z)) or True))
        a._to_the_main_one()
        a.playing.session.char.level = 21
        a._to_the_main_one()
        self.assertEqual(went, [(1, 2, 3)])

    def test_a_session_that_ends_badly_counts_as_well(self):
        a = self.agent()
        a.needs.played(2.0, {GEAR: 1.0})
        player = mock.Mock(account="one", left_offline=True)
        player.play_round.return_value = False
        player.log_out.side_effect = AttributeError("on the way out")
        a.characters, a._play = [player], lambda c: setattr(a, "playing", player)
        with self.assertRaises(AttributeError):
            a.run()
        self.assertEqual(NeedBook.load(FileStore(self.dir).record("needs", "a")).troubles[GEAR].sessions, 1)

    def test_who_goes_for_a_goal_has_no_needs(self):
        self.assertIsNone(self.agent(goal_level=20).roster)


class SenseTest(unittest.TestCase):
    def character(self, step="hunt", **values):
        world = SimpleNamespace(dead=False, sitting=False, ready=True)
        char = SimpleNamespace(level=25, cur_hp=100.0, max_hp=100.0, buffs=[], class_id=1)
        c = SimpleNamespace(_step=(step,), in_town=False, persona=persona(), hunt_check=SimpleNamespace(unshot=False),
                            session=SimpleNamespace(world=world, char=char, party=None, own_windows=set(), tickers=[]),
                            state=State())
        for k, v in values.items():
            next(o for o in (world, char, c) if hasattr(o, k)).__dict__[k] = v
        return c

    def test_death_costs_who_is_alone(self):
        c, sense = self.character(dead=True), HealingSense()
        self.assertGreater(sense.lost(c, 0.01), 0.1)
        self.assertEqual(sense.lost(c, 0.01), 0.01)  # it lies there still
        c.session.party = SimpleNamespace(members={1: {"name": "Friend"}})
        self.assertEqual(HealingSense().lost(c, 0.01), 0.0)
        c.session.own_windows = {"friend"}
        self.assertGreater(HealingSense().lost(c, 0.01), 0.1)

    def test_sitting_with_wounds(self):
        self.assertEqual(HealingSense().lost(self.character(sitting=True, cur_hp=50.0), 1.0), 1.0)
        self.assertEqual(HealingSense().lost(self.character(sitting=True), 1.0), 0.0)

    def test_shots_and_buffs_count_in_the_hunt(self):
        c = self.character()
        self.assertEqual((ShotsSense().lost(c, 1.0), BuffsSense().lost(c, 1.0) > 0.0), (0.0, True))
        c.hunt_check.unshot = True
        self.assertGreater(ShotsSense().lost(c, 1.0), 0.0)
        c._step = ("market_sell",)
        self.assertEqual((ShotsSense().lost(c, 1.0), BuffsSense().lost(c, 1.0)), (0.0, 0.0))

    def test_the_goods_are_missed_while_none_come_in(self):
        now, goods, skill = [0.0], {1: (10, 5), 2: (4, 9)}, [2]
        craft = SimpleNamespace(gear_goods=lambda: goods, book=SimpleNamespace(skill=lambda: skill[0]))
        c, sense = self.character(), MaterialsSense(clock=lambda: now[0])
        c.market = SimpleNamespace(craft=craft, orders=None)

        def play(hours):
            lost = 0.0
            for _ in range(round(hours * 10)):
                now[0] += 360.0
                lost += sense.lost(c, 0.1)
            return lost

        self.assertEqual(play(0.9), 0.0)  # a plan alone is no loss
        self.assertGreater(play(1.0), 0.1)
        goods[1] = (6, 5)  # some came in
        self.assertEqual(play(0.9), 0.0)
        self.assertGreater(play(1.0), 0.1)
        skill[0] = 1  # a Scavenger makes hardly a thing
        self.assertEqual(play(1.0), 0.0)

    def test_waiting_for_mana(self):
        c, sense = self.character(), ManaSense()
        c.state.mana_waited = 1000.0
        self.assertEqual(sense.lost(c, 1.0), 0.0)  # of before
        c.state.mana_waited += 360.0
        self.assertAlmostEqual(sense.lost(c, 1.0), 0.1)

    def test_the_watch_survives_a_sense_that_fails(self):
        now, c, b = [0.0], self.character(), NeedBook()
        watch = NeedWatch(b, c, clock=lambda: now[0])
        with self.assertLogs("l2_agent.roster.sense", "ERROR"):  # the stand-in has neither items nor a market
            for _ in range(5):
                now[0] += 60.0
                watch.tick()
        self.assertAlmostEqual(b.session, 5 / 60)
        self.assertGreater(b.troubles[BUFFS].now, 0.0)
        session, c.session = c.session, None  # it left an offline store behind: the server closed the connection
        watch.close()
        self.assertEqual(session.tickers, [])


class MoodInCompanyTest(unittest.TestCase):
    """2027-01-01: a player in parties all night was bored by it, though it saw four places; its deaths did not count."""

    def setUp(self):
        self.book = DirectiveBook()
        mind = Mind.__new__(Mind)
        mind.book, mind._went = self.book, None
        self.c = Character.__new__(Character)
        self.c.mind, self.c._step, self.c._lay_dead = mind, ("mind", "party_play"), False
        self.c.mood = Mood(persona(openness=0.7), clock=lambda: 0.0, _updated=0.0)
        self.c.session = SimpleNamespace(world=SimpleNamespace(dead=False))

    def hours(self, *places, leader="Nera"):
        now = self.c.mood._updated
        for place in places:
            self.book.add(parse_command({"kind": "party_play", "args": {"leader": leader, "role": "dps"}, "why": "x"}))
            self.c.mind._went = (place, 0, 0)
            for _ in range(10):
                now += 180.0
                self.c.mood.update(self.c._activity(), now)
        return self.c.mood.boredom

    def test_another_place_is_something_new(self):
        same = self.hours("Windy Hill", "Windy Hill", "Windy Hill")
        self.setUp()
        self.assertLess(self.hours("Windy Hill", "Forgotten Temple", "Crypts of Disgrace"), same - 0.25)

    def test_a_death_counts_once(self):
        self.c.session.world.dead = True
        self.c._died_in_company()
        tilt = self.c.mood.tilt
        self.assertGreater(tilt, 0.1)
        self.c._died_in_company()
        self.assertEqual(self.c.mood.tilt, tilt)
        self.c.session.world.dead = False
        self.c._died_in_company()
        self.c._step, self.c.session.world.dead = ("hunt",), True
        self.c._died_in_company()  # the hunt tells it itself
        self.assertEqual(self.c.mood.tilt, tilt)


class HelperTest(unittest.TestCase):
    """The healer's window behind a fighter in the hunt."""

    def setUp(self):
        self.main, self.me = FakeSession(10000, 10000), FakeSession(10300, 10000)
        self.main.char.object_id = 5
        self.main.char.cur_hp, self.main.char.max_hp = 100.0, 100
        self.me.char.skills = [{"id": HEAL, "level": 1}, {"id": BATTLE_HEAL, "level": 1}]
        window = SimpleNamespace(account="one_2", session=self.me)
        self.pilot = Pilot([window], geo=FakeGeo())
        self.pilot.pool.shutdown()
        self.pilot.pool = None
        self.pilot.attach(self.main)
        self.play = HelperPlay(window, self.pilot, rng=random.Random(3))
        self.now = time.time()
        self.main.world.target_id = self.me.world.target_id = 0

    def cast(self, hp, steps=12):
        self.main.char.cur_hp = hp
        self.me.sent.clear()
        for _ in range(steps):
            self.now += 0.5
            self.play.step(self.now)
        return self.me.sent

    def test_it_heals_after_a_moment(self):
        self.assertEqual(self.play.heals, 0)
        self.cast(60.0, 1)
        self.assertEqual(self.play.heals, 0)
        self.assertIn(packets.build_use_skill(HEAL), self.cast(60.0))
        self.assertEqual(self.me.world.target_id, 5)
        self.assertIn(packets.build_use_skill(BATTLE_HEAL), self.cast(30.0))

    def test_no_heal_without_a_wound_or_for_the_dead(self):
        heals = {packets.build_use_skill(HEAL), packets.build_use_skill(BATTLE_HEAL)}
        self.assertFalse(heals & set(self.cast(95.0)))
        self.main.world.dead = True
        self.assertFalse(heals & set(self.cast(0.0)))


class GoalTest(unittest.TestCase):
    def finished(self, level, class_id, goal, skill=0, knows=()):
        char = SimpleNamespace(level=level, class_id=class_id, skills=[{"id": i, "level": 1} for i in knows])
        me = SimpleNamespace(mind=None, cfg=CharacterConfig(goal_level=goal, goal_skill=skill),
                             session=SimpleNamespace(char=char),
                             career=SimpleNamespace(profession=SimpleNamespace(class_id=29)))
        me._knows_goal = lambda: Character._knows_goal(me)
        return Character._finished(me)

    def test_the_healer_goes_on_after_its_class(self):
        self.assertTrue(self.finished(20, 29, 0))
        self.assertFalse(self.finished(20, 29, 30))
        self.assertFalse(self.finished(30, 25, 30))
        self.assertTrue(self.finished(30, 29, 30))
        self.assertFalse(self.finished(31, 29, 30, RECHARGE))
        self.assertTrue(self.finished(31, 29, 30, RECHARGE, (RECHARGE,)))


class SimulatorTest(unittest.TestCase):
    """Not a quota: whom the market moves to a character of its own."""

    def test_the_empty_market_raises_crafters(self):
        live, empty = (NeedWorld(120, 25, m).run() for m in (LIVE, EMPTY))
        self.assertLess(live.share("crafter"), 0.15)
        self.assertTrue(0.25 < empty.share("crafter") < 0.85, empty.text())

    def test_the_hasty_do_not(self):
        self.assertEqual(NeedWorld(60, 25, EMPTY, traits=HASTY).run().share("crafter"), 0.0)

    def test_loners_raise_a_healer_sooner(self):
        shy, kind = (NeedWorld(200, 25, traits={"teamplay": v, "social": v, **PATIENT}).run().share("healer") for v in (0.1, 0.9))
        self.assertGreater(shy, kind + 0.05)


if __name__ == "__main__":
    unittest.main()
