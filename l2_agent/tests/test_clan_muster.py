"""
The clan comes together for a hunt of its quest and goes there as a party: :mod:`l2_agent.clan.muster`, the steps of
:mod:`l2_agent.clan.ambition`, the talk, the party (``society.party_finder``) and the way (``mind.rally``).

    python -m unittest tests.test_clan_muster
"""

import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.clan import ambition as A
from l2_agent.clan import muster as M
from l2_agent.clan.ambition import ClanAmbition
from l2_agent.clan.memory import ClanMemory
from l2_agent.clan.muster import Comer, Muster, able, line_up
from l2_agent.clan.recruit import Recruiter, read_need, read_quest, read_second
from l2_agent.knowledge import Point
from l2_agent.mind import rally
from l2_agent.mind.chat import split_line
from l2_agent.mind.rally import Rally
from l2_agent.society.clan_talk import ClanTalk
from l2_agent.society.party_finder import CLAN_AGAIN_S, GATHERING, PLAYING, PartyFinder, Say
from l2_agent.society.party_talk import WORDS, PartyTalk
from l2_agent.store import file_record
from tests.party_world import World
from tests.test_clan_proof import LOYAL, persona

NOW = 1.7e9
#: NorthWolves of 2026-12-28: name -> (class, level)
WOLVES = {"CrazyHawk": (6, 73), "Dancer": (34, 61), "Mage": (13, 64), "OldTank": (20, 65), "Orc": (51, 66), "Bishop3": (43, 67),
          "Blade": (37, 69), "Pal": (5, 70), "Necro": (12, 72), "Bishop2": (16, 72), "Cardinal": (97, 76)}


def comer(name):
    from l2_agent.roles import party_role

    return Comer(name, WOLVES[name][1], party_role(WOLVES[name][0]))


LEADER, OTHERS = comer("CrazyHawk"), [comer(n) for n in WOLVES if n != "CrazyHawk"]


class MusterTest(unittest.TestCase):
    def test_the_party_has_a_tank_and_two_healers(self):
        party = line_up(LEADER, OTHERS)
        self.assertEqual((len(party), party[0].name), (9, "CrazyHawk"))
        self.assertTrue({"Cardinal", "Bishop2", "Necro", "Blade", "Mage"} <= {c.name for c in party})
        self.assertFalse(able(line_up(LEADER, [c for c in OTHERS if c.role != "healer"])))
        # a leader that is no tank takes the strongest one along
        self.assertEqual(line_up(comer("Necro"), OTHERS)[1].name, "Pal")

    def muster(self, others, called=10, waited=0.0):
        m = Muster()
        m.hold("giants", NOW)
        return m, m.ready(LEADER, others, called, NOW + waited)

    def test_when_they_set_out(self):
        self.assertTrue(self.muster(OTHERS)[1])  # a full party
        four = [comer(n) for n in ("Cardinal", "Blade", "Necro")]
        six = [*four, comer("Mage"), comer("Orc")]
        self.assertTrue(self.muster(four, called=3)[1])  # all there are
        self.assertFalse(self.muster(six)[1])  # others may still come
        self.assertTrue(self.muster(six, waited=M.PATIENT_S)[1])
        self.assertFalse(self.muster(four, waited=M.PATIENT_S)[1])
        self.assertTrue(self.muster(four, waited=M.WAITS_S)[1])

    def test_not_without_a_healer(self):
        m, go = self.muster([c for c in OTHERS if c.role != "healer"], waited=M.PATIENT_S)
        self.assertEqual((go, m.rests(NOW + M.PATIENT_S)), (False, False))
        m, go = self.muster([c for c in OTHERS if c.role != "healer"], waited=M.WAITS_S)
        self.assertEqual((go, m.part, m.rests(NOW + M.WAITS_S + 1)), (False, "", True))
        self.assertFalse(m.rests(NOW + M.WAITS_S + M.PUT_OFF_S + 1))

    def test_a_second_party_only_when_it_can_pass_by_itself(self):
        m, _ = self.muster(OTHERS)
        self.assertEqual(len(m.parties), 1)  # two are left: no party
        more = [*OTHERS, Comer("Heal", 60, "healer"), Comer("Rogue", 61, "dps"), Comer("Bow", 62, "dps"), Comer("Shield", 63, "tank")]
        m, _ = self.muster(more)
        first, second = m.parties
        self.assertEqual((len(first), set(first) & set(second)), (9, set()))
        self.assertGreaterEqual(len(second), M.LEAST)

    def test_who_is_too_low_does_not_count(self):
        m, go = self.muster([*(comer(n) for n in ("Cardinal", "Blade", "Necro")), Comer("Kid", 40, "dps")], waited=M.WAITS_S)
        self.assertNotIn("Kid", m.parties[0])


class Game:
    """What the leader's and a member's steps ask of the game."""

    def __init__(self, me="CrazyHawk"):
        cls, level = WOLVES[me]
        self.char = SimpleNamespace(name=me, level=level, class_id=cls)
        self.quests, self.items, self.party = {A.QUEST: 5}, {}, None
        members = [SimpleNamespace(name=n, level=lv, class_id=c, online=True) for n, (c, lv) in WOLVES.items()]
        self.clan = SimpleNamespace(leader="CrazyHawk", online=lambda: members)
        self.position, self.now, self.reached = (0, 0, 0), NOW, []
        self.players, self.player_info = {}, {}
        self.world = SimpleNamespace(dead=False)
        self.book = SimpleNamespace(facts=lambda quest: SimpleNamespace(quest_items=[A.CRYSTAL], kill_npcs=[]))
        self.knowledge = SimpleNamespace(spawn_points=lambda m: [Point(191930, 61646, -4892), Point(191900, 61600, -4892), Point(187605, 62570, -4916)]
                                         if m in (20654, 20656) else [])
        self.hunts = 0

    def item_count(self, item):
        return self.items.get(item, 0)

    def idle(self, seconds):
        self.now += seconds

    def distance(self, x, y):
        return Point(*self.position).distance(x, y)

    def reach(self, place, arrive=0, interrupt=None):
        self.reached.append(place)
        self.position = (place.x, place.y, place.z)
        return True

    def refresh(self):
        return self.quests

    def hunt_spread(self, *a, **k):
        self.hunts += 1

    def come(self, *names):
        for i, name in enumerate(names, 1):
            self.players[i], self.player_info[i] = (A.ADEN_GATE.x + 100, A.ADEN_GATE.y), {"name": name}


class StepsTest(unittest.TestCase):
    def setUp(self):
        self.game = Game()
        self.quest = ClanAmbition(self.game, self.game, self.game, self.game)
        clock = mock.patch.object(A.time, "time", lambda: self.game.now)
        clock.start()
        self.addCleanup(clock.stop)

    def test_the_leader_waits_in_the_town_and_does_not_hunt_alone(self):
        game, quest = self.game, self.quest
        self.assertEqual(quest.gathers(NOW), {"part": "giants"})  # on its way: the clan is called already
        self.assertTrue(quest.lead())
        self.assertEqual((game.reached, game.hunts), ([A.ADEN_GATE], 0))
        self.assertFalse(quest.gathers(game.now)["go"])
        game.come(*(n for n in WOLVES if n != "CrazyHawk"))
        self.assertTrue(quest.lead())
        muster = quest.gathers(game.now)
        self.assertTrue(muster["go"])
        self.assertEqual((muster["parties"][0][0], len(muster["parties"][0])), ("CrazyHawk", 9))
        json.dumps(muster)  # goes into the status
        self.assertNotIn("muster", quest.brief(True))  # who has come is no progress of the quest

    def test_nobody_came(self):
        while not self.quest.rests(self.game.now):
            self.quest.lead()
            self.assertLess(self.game.now, NOW + M.WAITS_S + 60)
        self.assertEqual(self.quest.gathers(self.game.now), {"part": "giants", "put_off": True})
        self.assertFalse(self.quest.lead())
        self.assertIn("later", self.quest.refusal)

    def test_after_the_party(self):
        """With things of the quest got the clan is called again at once, without any later."""
        for got in (0, 3):
            self.setUp()
            game, quest = self.game, self.quest
            game.come(*(n for n in WOLVES if n != "CrazyHawk"))
            quest.lead()
            game.party = SimpleNamespace(members={1: {}})
            game.now += 1500
            quest.lead()
            self.assertTrue(quest.gathers(game.now)["go"], "it plays")
            game.party, game.items = None, {A.CRYSTAL: got}
            quest.lead()
            self.assertEqual(quest.rests(game.now), not got)

    def test_with_the_stones_the_muster_is_over(self):
        self.game.items = {A.CRYSTAL: 10, A.POWER_STONE: 10}
        self.assertIsNone(self.quest.gathers(NOW))

    def test_a_member_waits_beside_the_gatekeeper(self):
        game = Game("Cardinal")
        quest = ClanAmbition(game, game, game, game)
        self.assertEqual((quest.errand(M.MUSTER, 20654), quest.refusal), (M.MUSTER, ""))
        self.assertEqual(quest.errand(M.MUSTER, 20654), M.MUSTER)
        self.assertEqual((game.reached, game.hunts), ([A.ADEN_GATE], 0))
        game.reach = lambda *a, **k: False
        game.position = (0, 0, 0)
        self.assertEqual(quest.errand(M.MUSTER, 20668), M.MUSTER)
        self.assertIn("no way", quest.refusal)

    def test_the_camps_one_after_the_other(self):
        first = self.quest.camp("giants")
        self.assertGreater(first.x, 191000)
        self.game.position = (first.x, first.y, first.z)
        second = self.quest.camp("giants")
        self.assertEqual(second.x, 187605)
        self.game.position = (second.x, second.y, second.z)
        self.assertEqual(self.quest.camp("giants"), first)
        self.assertEqual({A.part_of(m) for m in (20654, 0)} | {A.part_of(20668)}, {"giants", "graves"})


class TalkTest(unittest.TestCase):
    def talk(self, name):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return ClanTalk(persona(**LOYAL), random.Random(3), ClanMemory(name, file_record(Path(folder.name) / f"{name}.json")))

    @staticmethod
    def status(name, me, level=70, at=NOW):
        return {"name": name, "level": level, "class_id": 97, "time": at, "clan": {"name": "NorthWolves", "leader": "CrazyHawk", "online": 11},
                "clan_self": me}

    def lines(self, talk, at):
        return [o for o in talk.step(at) if isinstance(o, Say)]

    def test_the_words(self):
        for part, monster in (("giants", 20654), ("graves", 20668)):
            for text in Recruiter.Q_MUSTER[part]:
                self.assertEqual(read_quest(text), {"part": "muster", "monster": monster}, text)
                self.assertIsNone(read_need(text), text)
        for text in (*Recruiter.Q_LATER, *Recruiter.Q_ENOUGH):
            self.assertEqual(read_quest(text), {"part": "later"}, text)
        for text in Recruiter.Q_MUSTER_COMING:
            self.assertIsNone(read_quest(text.format(role="хіл", level=70)), text)
        self.assertEqual(read_second(Recruiter.Q_SECOND[0].format(name="Pal", names="Heal, Bow")), ("Pal", ["Heal", "Bow"]))
        for text in WORDS["regroup"]:
            self.assertTrue(PartyTalk.regroups(text), text)
        for text in (*WORDS["back_soon"], *WORDS["go"], *WORDS["resupply"]):
            self.assertFalse(PartyTalk.regroups(text), text)

    def leads(self, boss, at, stage="giants", **muster):
        boss.told(self.status("CrazyHawk", {"leader": True, "members": [], "quest": {
            "id": 503, "stage": stage, **({"muster": {"part": stage, **muster}} if stage in A.GROUNDS else {})}}, at=at))
        return [read_quest(o.text) for o in self.lines(boss, at)]

    def test_the_leader_calls_until_they_set_out(self):
        boss, call = self.talk("CrazyHawk"), {"part": "muster", "monster": 20654}
        self.assertEqual(self.leads(boss, NOW), [call])
        self.assertEqual(self.leads(boss, NOW + 60), [])
        self.assertEqual(self.leads(boss, NOW + 430), [call])
        self.assertEqual(self.leads(boss, NOW + 900, go=True, parties=[["CrazyHawk", "Pal"]]), [])
        self.assertEqual(self.leads(boss, NOW + 3000, stage="talk"), [{"part": "later"}])
        self.assertEqual(self.leads(boss, NOW + 3060, stage="talk"), [])
        self.assertEqual(self.leads(boss, NOW + 4000, stage="graves"), [{"part": "muster", "monster": 20668}])

    def test_put_off(self):
        boss = self.talk("CrazyHawk")
        self.leads(boss, NOW)
        self.assertEqual(self.leads(boss, NOW + 60, put_off=True), [{"part": "later"}])
        self.assertEqual(self.leads(boss, NOW + 120, put_off=True), [])
        self.assertEqual(len(self.leads(boss, NOW + 180)), 1)  # the next one

    def hears(self, me, text, level=70):
        mira = self.talk("Mira")
        mira.rng.random = lambda: 0.0
        mira.told(self.status("Mira", {"leader": False, **me}, level=level))
        taken = mira.event({"kind": "chat", "name": "CrazyHawk", "channel": "clan", "text": text}, NOW)
        out = mira.step(NOW + 1)
        return taken, [c["args"] for o in out for c in (o.then if isinstance(o, Say) else [o]) if c["kind"] == "clan_errand"]

    def test_a_member_comes(self):
        order = {"quest": 503, "part": "muster", "monster": 20654}
        call = Recruiter.Q_MUSTER["giants"][0]
        self.assertEqual(self.hears({}, call), (True, [order]))
        self.assertEqual(self.hears({}, call, level=40), (False, []))
        self.assertEqual(self.hears({"errand": {"part": "eggs"}}, call), (True, [order]))  # it had agreed to the drakes
        self.assertEqual(self.hears({"errand": order}, call), (True, []))
        self.assertEqual(self.hears({}, Recruiter.Q_HUNT["giants"][0]), (True, [order]))  # nobody goes there alone
        self.assertEqual(self.hears({"errand": order}, Recruiter.Q_MUSTER["graves"][0]), (True, [{**order, "monster": 20668}]))
        self.assertEqual(self.hears({"errand": order}, Recruiter.Q_ENOUGH[0]), (True, [{"quest": 503, "part": "later"}]))


class ClanWorld(World):
    """The clan's evening: the leader's muster has said go, the others wait beside it."""

    go, stage, held, errands = True, "giants", (), True

    def _statuses(self):
        super()._statuses()
        for name in self.people:
            path = self.mind / name / "status.json"
            status = json.loads(path.read_text())
            leads = name == "CrazyHawk"
            muster = {"part": self.stage, "go": self.go, "parties": [["CrazyHawk", *self.held]]}
            status["clan"] = {"name": "NorthWolves", "leader": "CrazyHawk", "online": len(self.people)}
            status["clan_self"] = {"leader": True, "pressing": "quest", "quest": {"id": 503, "stage": self.stage, "muster": muster}} if leads else \
                {"leader": False, **({"pressing": "errand", "errand": {"quest": 503, "part": "muster", "monster": 20654,
                                                                       "mates": [n for n in self.people if n != name]}} if self.errands else {})}
            path.write_text(json.dumps(status))


class PartyTest(unittest.TestCase):
    def world(self, names):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        people = [(n, *WOLVES[n]) for n in names]
        with mock.patch.object(ClanWorld, "held", tuple(n for n in names if n != "CrazyHawk")):
            world = ClanWorld(Path(folder.name), people)
        world.held = tuple(n for n in names if n != "CrazyHawk")
        return world

    def commands(self, world, name, kind):
        path = world.mind / name / "commands.jsonl"
        return [c for c in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if c["kind"] == kind]

    def test_nine_of_the_clan_go_to_the_giants(self):
        names = [c.name for c in line_up(LEADER, OTHERS)]
        world = self.world(names)
        world.run(900)
        self.assertEqual([sorted(p) for p in world.parties], [sorted(names)])
        self.assertEqual(world.parties[0][0], "CrazyHawk")
        for name in names:
            travel = self.commands(world, name, "travel")
            self.assertTrue(travel, name)
            self.assertEqual((travel[0]["args"]["place"], travel[0]["args"]["part"]), ("Giants' Cave", "giants"), name)
            self.assertEqual(travel[0]["args"].get("leader"), None if name == "CrazyHawk" else "CrazyHawk")
            self.assertEqual(world.people[name]["mode"]["kind"], "lead" if name == "CrazyHawk" else "party_play", name)
        self.assertFalse([line for line in world.said if line[2] == "whisper"], "no talk before the invitation")
        # the leader has what the giants give: they part and go their ways
        world.go, world.stage, world.errands = False, "talk", False
        world.run(120)
        self.assertEqual(world.parties, [])

    def finder(self, name="CrazyHawk", party=(), **me):
        finder = PartyFinder(persona(), random.Random(1))
        finder.told({"name": name, "level": 73, "time": NOW, "party": list(party), "party_leader": "me" if party else None, "supplies": {"in_town": True},
                     "clan": {"name": "NorthWolves", "leader": "CrazyHawk"}, "clan_self": me}, "tank")
        return finder

    def test_a_clanmate_is_let_in_only_at_the_muster(self):
        errand = {"part": "muster", "mates": ["CrazyHawk", "Pal"]}
        self.assertTrue(self.finder("Mira", errand=errand).expects("Pal", NOW))
        self.assertFalse(self.finder("Mira", errand=errand).expects("Stranger", NOW))
        self.assertFalse(self.finder("Mira", errand={**errand, "part": "eggs"}).expects("Pal", NOW))

    def playing(self, **quest):
        party = [{"name": "Cardinal", "class_id": 97, "level": 76, "hp": 100, "distance": 100}]
        finder = self.finder(party=party, leader=True, pressing="quest", quest={
            "stage": "giants", "muster": {"part": "giants", "go": True, "parties": [["CrazyHawk", "Cardinal"]], **quest}})
        finder.step(NOW)
        self.assertEqual((finder.for_clan, finder.place, finder.state), (True, "Giants' Cave", GATHERING))
        finder.state, finder.trip, finder._out = PLAYING, None, []
        return finder

    def test_alone_in_the_town_the_leader_calls_all_back(self):
        finder = self.playing()
        finder._travel(NOW)
        finder._out.clear()
        finder.event({"kind": "directive_failed", "id": finder.trip.id, "note": rally.NOBODY}, NOW + 5)
        said = [o.text for o in finder._out if isinstance(o, Say)]
        self.assertTrue(PartyTalk.regroups(said[0]))
        self.assertEqual((finder.trip.what, finder.place), ("return", "Giants' Cave"))
        # a member that hears it goes back to the town, then sets out with the others
        party = [{"name": "CrazyHawk", "class_id": 6, "level": 73, "hp": 100, "distance": None, "leader": True}]
        mira = self.finder("Mira", party=party, errand={"part": "muster", "mates": ["CrazyHawk"]})
        mira._status.update(party_leader="CrazyHawk", supplies={"in_town": False})
        mira.step(NOW)
        mira.state, mira.place, mira.trip = PLAYING, "Giants' Cave", None
        mira.event({"kind": "chat", "channel": "party", "name": "CrazyHawk", "text": said[0]}, NOW + 6)
        self.assertEqual(mira.trip.what, "regroup")
        mira.event({"kind": "directive_done", "id": mira.trip.id}, NOW + 60)
        self.assertEqual(mira.trip.what, "return")
        mira.event({"kind": "directive_done", "id": mira.trip.id}, NOW + 70)
        self.assertEqual(mira.trip.args["part"], "giants")

    def test_the_gravekeeper_is_the_leaders_own_step(self):
        finder = self.playing(keeper=True)
        finder.step(NOW + 1)
        self.assertEqual((finder.trip.what, finder.trip.args), ("clan", {"step": "quest"}))

    def test_at_the_end_to_the_town_first_and_then_they_part(self):
        finder = self.playing()
        finder._status["clan_self"] = {"leader": True, "quest": {"stage": "talk"}}
        finder._status["supplies"] = {"in_town": False}
        self.assertEqual([c["kind"] for c in finder.step(NOW + 1) if isinstance(c, dict)], ["town"])
        self.assertEqual(finder.step(NOW + 5), [])
        finder.event({"kind": "directive_done", "id": finder.trip.id}, NOW + 25)
        finder._status["supplies"] = {"in_town": True}
        out = finder.step(NOW + 26)
        self.assertEqual([c["kind"] for o in out if isinstance(o, Say) for c in o.then], ["leave_party"])

    def test_too_many_deaths(self):
        finder = self.playing()
        for _ in range(4):
            finder.life.falls.append(NOW)
        out = finder.step(NOW + 1)
        self.assertEqual([c["kind"] for o in out if isinstance(o, Say) for c in o.then], ["leave_party"])

    def test_another_party_is_left_for_the_muster(self):
        party = [{"name": "Stranger", "class_id": 97, "level": 60, "leader": True, "distance": 100}]
        finder = self.finder("Mira", party=party, pressing="errand", errand={"part": "muster", "mates": ["CrazyHawk"]})
        finder._status["party_leader"] = "Stranger"
        self.assertEqual([c["kind"] for o in finder.step(NOW) if isinstance(o, Say) for c in o.then], ["leave_party"])

    def test_who_did_not_come_is_asked_again(self):
        quest = {"stage": "giants", "muster": {"part": "giants", "go": True, "parties": [["CrazyHawk", "Cardinal", "Pal"]]}}
        finder = self.finder(leader=True, pressing="quest", quest=quest)
        invites = lambda out: [c["args"]["player"] for c in out if isinstance(c, dict) and c["kind"] == "invite"]  # noqa: E731
        self.assertEqual(invites(finder.step(NOW)), ["Cardinal"])
        self.assertEqual(finder._clan_at, NOW)
        finder._status["time"] = NOW + CLAN_AGAIN_S + 1
        finder.invited, finder.promised = ("", 0.0), {}
        self.assertEqual(invites(finder.step(NOW + CLAN_AGAIN_S + 1)), ["Cardinal"])


    def test_a_missed_invitation_comes_once_more(self):
        quest = {"stage": "giants", "muster": {"part": "giants", "go": True, "parties": [["CrazyHawk", "Cardinal"]]}}
        finder = self.finder(leader=True, pressing="quest", quest=quest)
        invites = lambda out: [c["args"]["player"] for c in out if isinstance(c, dict) and c["kind"] == "invite"]  # noqa: E731
        self.assertEqual(invites(finder.step(NOW)), ["Cardinal"])
        for at, again in ((10, ["Cardinal"]), (30, [])):
            finder.event({"kind": "invite_answer", "name": "Cardinal", "accepted": False, "why": "no answer"}, NOW + at)
            finder._status["time"] = NOW + at + 8
            self.assertEqual(invites(finder.step(NOW + at + 8)), again)

    def test_who_comes_late_is_taken_along_while_the_party_stands(self):
        party = [{"name": "Cardinal", "class_id": 97, "level": 76, "hp": 100, "distance": 100}]
        finder = self.finder(party=party, leader=True, pressing="quest", quest={
            "stage": "giants", "muster": {"part": "giants", "go": True, "parties": [["CrazyHawk", "Cardinal"]], "late": ["Saisha"]}})
        out = finder.step(NOW) + finder.step(NOW + 1)
        self.assertEqual([c["args"]["player"] for c in out if isinstance(c, dict) and c["kind"] == "invite"], ["Saisha"])

    def test_who_was_called_first_keeps_its_place(self):
        names = [f"Pal{i}" for i in range(8)]
        finder = self.finder(leader=True, pressing="quest", quest={
            "stage": "giants", "muster": {"part": "giants", "go": True, "parties": [["CrazyHawk", *names]], "late": ["Late"]}})
        finder.step(NOW)
        self.assertEqual(finder.size, 9)
        finder.event({"kind": "invite_answer", "name": "Pal0", "accepted": True}, NOW + 1)
        party = [{"name": "Pal0", "class_id": 97, "level": 76, "hp": 100, "distance": 100}]
        finder._status.update(party=party, party_leader="me", time=NOW + 2)
        finder.step(NOW + 2)
        self.assertNotIn("Late", finder.promised)

    def test_the_call_is_one_line_of_the_chat(self):
        for lines in Recruiter.Q_MUSTER.values():
            for line in lines:
                self.assertEqual(split_line(line), [line])


class CatchUpTest(unittest.TestCase):
    """Behind the party that has set out."""

    OUT, SPOT = Point(0, 0, 0), Point(30000, 0, 0)

    def go(self, me, others):
        from l2_agent.mind.mind import Mind

        at, walks = {"x": me}, []

        def walk(to, arrive, timeout):
            walks.append(to.x)
            at["x"] = to.x - arrive
            return True

        session = SimpleNamespace(
            party=SimpleNamespace(members={i: {"name": name} for i, name in enumerate(others)}), world=SimpleNamespace(dead=False),
            distance=lambda x, y: Point(at["x"], 0, 0).distance(x, y), idle=lambda s: None)
        where = lambda oid: (list(others.values())[oid], 0, 0)  # noqa: E731
        mind = SimpleNamespace(session=session, character=SimpleNamespace(traveller=SimpleNamespace(walk=walk)))
        return Mind._catch_up(mind, SimpleNamespace(where=where), "CrazyHawk", self.SPOT, self.OUT), walks

    def test_after_the_leader_with_another_one(self):
        self.assertEqual(self.go(0, {"CrazyHawk": 10000, "Pal": 100}), (True, [10000]))

    def test_not_alone(self):
        self.assertEqual(self.go(0, {"CrazyHawk": 10000, "Pal": 9000}), (None, []))

    def test_alone_when_it_is_not_far(self):
        self.assertEqual(self.go(0, {"CrazyHawk": 5000, "Pal": 5000}), (True, [5000]))

    def test_from_the_town_the_gatekeeper_comes_first(self):
        self.assertEqual(self.go(-20000, {"CrazyHawk": 10000, "Pal": -20000}), (None, []))

    def test_beside_the_leader_it_is_just_followed(self):
        self.assertEqual(self.go(9000, {"CrazyHawk": 10000, "Pal": 9000}), (None, []))


class JourneyTest(unittest.TestCase):
    """The mind's ``travel`` with a part of the quest."""

    def go(self, leader, met, position=(146737, 25807, -2013), part="giants"):
        from l2_agent.mind import mind as mind_module

        calls = []

        class Way:
            def __init__(self, *a):
                pass

            def meet(self, place, leader, alone, half):
                calls.append(("meet", place["exit"], place["x"], alone, half))
                return met

            def march(self, spot):
                calls.append(("march", spot.x))
                return True

        spot = Point(191930, 61646, -4892)
        session = SimpleNamespace(position=position, distance=lambda x, y: Point(*position).distance(x, y))
        character = SimpleNamespace(clan_desk=SimpleNamespace(ambition=SimpleNamespace(camp=lambda part: spot)), traveller=None)
        me = SimpleNamespace(character=character, session=session, _catch_up=lambda *a: None)
        with mock.patch.object(mind_module, "Rally", Way):
            out = mind_module.Mind._to_clan_hunt(me, "Giants' Cave", part, leader)
        return out, calls

    def test_the_way(self):
        meet = ("meet", [168217, 37990, -4072], 191930, False, True)
        self.assertEqual(self.go("", rally.GOES), ((True, "at Giants' Cave"), [meet, ("march", 191930)]))
        self.assertEqual(self.go("Hawk", rally.WITH), ((True, "goes along with Hawk"), [meet]))
        self.assertEqual(self.go("", rally.NOBODY), ((False, rally.NOBODY), [meet]))
        self.assertEqual(self.go("Hawk", rally.GOES), ((False, rally.NOBODY), [meet]))  # who goes first is not here
        self.assertEqual(self.go("", rally.GOES, position=(187605, 62570, -4916))[1], [("march", 191930)])  # to the next camp
        self.assertFalse(self.go("", rally.GOES, part="eggs")[0][0])


class MarchTest(unittest.TestCase):
    def setUp(self):
        self.now, self.log = 1000.0, []
        self.spots = {1: (100, 0, 0), 2: (100, 0, 0)}
        members = {1: {"name": "Heal", "class_id": 16, "level": 72, "cur_hp": 9, "cur_mp": 90, "max_mp": 100},
                   2: {"name": "Bow", "class_id": 9, "level": 70, "cur_hp": 9}}
        self.members = members
        self.session = SimpleNamespace(
            position=(0, 0, 0), world=SimpleNamespace(dead=False, teleports=0, sitting=False), idle=self.idle, send=self.sit,
            wait_until=lambda check, timeout: check(), party=SimpleNamespace(members=members), char=SimpleNamespace(level=70),
            distance=lambda x, y: Point(*self.session.position).distance(x, y))
        self.traveller = SimpleNamespace(walk=self.walk, interrupted=False, nav=SimpleNamespace(stand_up=self.stand),
                                         fighter=SimpleNamespace(attackers=list, defend=lambda: None))
        self.rally = Rally(self.session, self.traveller, self.spots.get)
        clock = mock.patch.object(rally.time, "time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.on_idle = lambda: None

    def idle(self, seconds):
        self.now += seconds
        self.on_idle()

    def sit(self, packet):
        self.session.world.sitting = True
        self.log.append("sits")

    def stand(self):
        self.session.world.sitting = False
        self.log.append("stands")

    def walk(self, spot, arrive, timeout, interrupt):
        self.traveller.interrupted = False
        while self.session.distance(spot.x, spot.y) > arrive:
            if interrupt():
                self.traveller.interrupted = True
                return False
            x = self.session.position[0] + 200
            self.session.position, self.now = (x, 0, 0), self.now + 1.5
            for oid in self.follow:
                self.spots[oid] = (x - 100, 0, 0)
        return True

    follow = (1, 2)

    def test_together(self):
        self.assertTrue(self.rally.march(Point(9000, 0, 0)))
        self.assertLess(self.now, 1100)

    def test_who_falls_behind_is_waited_for_but_not_for_ever(self):
        self.follow = (1,)
        waited = []
        self.on_idle = lambda: waited.append(self.now)
        self.assertTrue(self.rally.march(Point(9000, 0, 0)))
        self.assertGreater(len(waited), 30)
        self.assertLess(self.now, 1000 + 45 * 1.5 + 2 * rally.BEHIND_S)

    def test_nobody_goes_on_without_the_healer(self):
        self.follow = (2,)
        self.assertFalse(self.rally.march(Point(9000, 0, 0)))
        self.assertLess(self.session.position[0], 2000)
        self.assertGreaterEqual(self.now, 1000 + rally.HEALER_BEHIND_S)
        self.assertTrue(self.rally.march(Point(9000, 0, 0), healer=False), "a party of the day goes on after a while")
        self.session.position = (0, 0, 0)
        # a second one beside them is enough
        self.members[2]["class_id"] = 16
        self.members[2].update(cur_mp=90, max_mp=100)
        self.spots[2] = self.session.position
        self.assertTrue(self.rally.march(Point(9000, 0, 0)))

    def test_the_healer_gets_its_mp_back(self):
        self.members[1]["cur_mp"] = 10
        self.on_idle = lambda: self.members[1].update(cur_mp=self.members[1]["cur_mp"] + 1)
        self.assertTrue(self.rally.march(Point(3000, 0, 0)))
        self.assertEqual(self.log, ["sits", "stands"])
        self.assertGreaterEqual(self.members[1]["cur_mp"], 75)

    def test_a_death_that_ended_in_a_town_ends_it(self):
        def walk(*a, **k):
            self.session.world.teleports += 1
            self.traveller.interrupted = True
            return False

        self.traveller.walk = walk
        self.assertFalse(self.rally.march(Point(9000, 0, 0)))

    def test_not_out_of_the_gate_with_too_few(self):
        place = {"place": "Giants' Cave", "x": 30000, "y": 0, "z": 0, "exit": [0, 0, 0], "way_pack": 99}
        self.traveller.reach = lambda spot, arrive: True
        self.spots.update({1: (50, 0, 0), 2: (-50000, 0, 0), 3: (-50000, 0, 0)})
        self.members[3] = {"name": "Late"}
        self.assertEqual(self.rally.meet(place, "Heal", alone=False, half=True), rally.NOBODY)
        self.assertGreater(self.now - 1000, rally.RALLY_S)
        self.spots[2] = (50, 0, 0)
        self.assertEqual(self.rally.meet(place, "Heal", alone=False, half=True), rally.WITH)


if __name__ == "__main__":
    unittest.main()
