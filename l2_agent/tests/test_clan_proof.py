"""
The clan's quest for its fourth level, Proof of Clan Alliance (:mod:`l2_agent.clan.proof`): the leader's stages, a
member's parts, and how the clan agrees on them in its chat and hands the things over.

    python -m unittest tests.test_clan_proof
"""

import random
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_client import packets
from l2_agent.clan import proof as P
from l2_agent.clan.memory import ClanMemory
from l2_agent.clan.proof import AllianceProof
from l2_agent.clan.recruit import Recruiter, read_quest
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.society.clan_talk import ClanTalk
from l2_agent.society.party_finder import Say
from l2_agent.store import file_record

NOW = 1.7e9


@dataclass
class Facts:
    """The quest's facts the runner hands out."""

    id: int
    kill_npcs: list
    name: str = "Proof of Clan Alliance"


class Bag:
    """A session as the quest sees it: the bag, the quest list, the NPCs in sight."""

    def __init__(self, level=45, adena=50000, **items):
        self.char = SimpleNamespace(level=level, name="Mira", class_id=36, cur_hp=1000, max_hp=2000, buffs=[])
        self.world = SimpleNamespace(dead=False)
        self.executor = SimpleNamespace(hurry=False)
        self.sent = []
        self.items = {int(k): v for k, v in items.items()}
        self.adena = adena
        self.quests: dict[int, int] = {}
        self.npcs: dict[int, SimpleNamespace] = {}

    def item_count(self, item: int) -> int:
        return self.items.get(item, 0)

    def wait_until(self, predicate, timeout, step=0.1) -> bool:
        return bool(predicate())

    def idle(self, seconds: float) -> None:
        self.waited = getattr(self, "waited", 0.0) + seconds

    def send(self, packet) -> None:
        self.sent.append(packet)
        if packet == packets.build_quest_abort(P.QUEST):
            self.quests.pop(P.QUEST, None)

    def items_of(self, item: int) -> list[dict]:
        return [{"object_id": item + 9000}] if self.item_count(item) else []

    def poison(self, on: bool = True) -> None:
        self.char.buffs = [{"skill_id": P.POISON_SKILL}] if on else []


class Runner:
    """The quest runner: ``server(npc, prefer)`` plays the server's part of a talk."""

    def __init__(self, s: Bag, server):
        self.session, self.server, self.talks, self.hunts = s, server, [], []
        self.ends = "timeout"  # how a hunt without a herb ends
        self.book = SimpleNamespace(facts=lambda quest: Facts(quest, []))
        self.talker = SimpleNamespace(follow=lambda link: self.server(P.STATUE, (link.command,)))

    def refresh(self):
        return self.session.quests

    def advance(self, npc, facts, prefer=()):
        self.talks.append(npc)
        return self.server(npc, prefer)

    def open(self, npc, facts=None):
        self.talks.append(npc)
        return SimpleNamespace(links=[SimpleNamespace(command="Script Q00501_ProofOfClanAlliance 30757-03.htm")])

    def hunt_spread(self, facts, until, timeout, max_deaths=5, spot_s=180.0, levels=0):
        self.spot_s = spot_s
        self.hunts.append(facts)
        self.hurried = self.session.executor.hurry
        self.server("hunt", ())
        return SimpleNamespace(reason="done" if until() else self.ends)


class Road:
    """The traveller: every way is open."""

    def __init__(self):
        self.went = []

    def go_to_npc(self, npc) -> bool:
        self.went.append(npc)
        return True

    def merchant(self, item):
        return 30078


class LeaderTest(unittest.TestCase):
    """The leader's side: Sir Kristof, Kalis, the wait, the poison, the antidote."""

    def test_potions_under_the_poison(self):
        s = Bag(**{"1061": 3, "1060": 5})
        proof = AllianceProof(s, None, None, None)
        proof._wait(0.01)
        proof._wait(0.01)  # the first one still works
        self.assertEqual(s.sent, [packets.build_use_item(1061 + 9000)])
        proof._drank_at -= P.DRINK_EVERY_S
        s.char.cur_hp = 1900
        proof._wait(0.01)
        self.assertEqual(len(s.sent), 1)

    def test_no_quest_without_the_potions(self):
        s, runner = Bag(), None
        proof = AllianceProof(s, Runner(s, lambda npc, prefer: None), None, Road(), SimpleNamespace(buy=lambda *a: {}))
        self.assertFalse(proof.lead())
        self.assertIn("potions", proof.refusal)
        self.assertEqual(proof.quests.talks, [])

    def test_a_death_under_the_poison_begins_the_quest_anew(self):
        """2026-12-27: the leader died in the third minute; Kalis takes no herbs then, the statue no second symbol."""
        s = Bag()
        s.quests[P.QUEST] = 3
        proof = AllianceProof(s, Runner(s, lambda npc, prefer: None), None, Road())
        self.assertFalse(proof.lead())
        self.assertEqual((s.sent, proof.stage()), ([packets.build_quest_abort(P.QUEST)], P.START))
        self.assertGreater(proof.brief(True)["anew_at"], 0.0)
        member = Bag()
        member.quests[P.QUEST] = 1
        proof = AllianceProof(member, Runner(member, lambda npc, prefer: None), None, Road())
        self.assertEqual((proof.errand(P.ANEW), member.quests), ("", {}))

    def test_stages_follow_the_condition_and_the_bag(self):
        s = Bag()
        proof = AllianceProof(s, None, None, None)
        self.assertEqual(proof.stage(), P.START)
        s.quests[P.QUEST] = 1
        self.assertEqual(proof.stage(), P.KALIS_FIRST)
        s.quests[P.QUEST] = 2
        self.assertEqual(proof.stage(), P.WAIT_SYMBOLS)
        s.items[P.SYMBOL] = 3
        self.assertEqual(proof.stage(), P.POISON)
        s.quests[P.QUEST], s.items = 3, {P.RECIPE: 1}
        self.assertEqual(proof.stage(), P.POISONED)
        s.items[P.BLOOD] = 1
        self.assertEqual(proof.stage(), P.ANTIDOTE_NOW)
        s.quests[P.QUEST], s.items = 4, {P.VOUCHER: 1}
        self.assertEqual(proof.stage(), P.REPORT)
        s.quests, s.items = {}, {P.PROOF: 1}
        self.assertEqual(proof.stage(), P.DONE)

    def test_the_leader_goes_through_the_quest(self):
        s, road = Bag(level=52), Road()
        bought = []

        def buy(merchant, wanted):
            bought.append((merchant, wanted))
            s.items.update(wanted)

        def server(npc, prefer):
            cond = s.quests.get(P.QUEST)
            if npc == P.KRISTOF and cond is None:
                s.quests[P.QUEST] = 1
            elif npc == P.KALIS and cond == 1:
                s.quests[P.QUEST] = 2
            elif npc == P.KALIS and cond == 2 and s.item_count(P.SYMBOL) >= 3 and "30759-07.htm" in prefer:
                s.quests[P.QUEST], s.items = 3, {P.RECIPE: 1, P.BOUGHT_POTION: 100}
                s.poison()
            elif npc == P.KALIS and cond == 3 and s.item_count(P.BLOOD):
                s.quests[P.QUEST], s.items = 4, {P.VOUCHER: 1, P.ANTIDOTE: 1}
            elif npc == P.KRISTOF and cond == 4:
                s.quests, s.items = {}, {P.PROOF: 1}

        runner = Runner(s, server)
        proof = AllianceProof(s, runner, None, road, SimpleNamespace(buy=buy))
        proof._wait = lambda seconds: None
        self.assertTrue(proof.lead())  # potions, Sir Kristof, then Kalis
        self.assertEqual(bought, [(30078, {P.BOUGHT_POTION: 167})])
        road.went.remove(P.KRISTOF)
        self.assertEqual((runner.talks, proof.stage()), ([P.KRISTOF, P.KALIS], P.WAIT_SYMBOLS))
        self.assertTrue(proof.lead())  # it waits beside Kalis
        self.assertEqual((road.went, proof.stage()), ([P.KRISTOF, P.KALIS, P.KALIS], P.WAIT_SYMBOLS))
        s.items[P.SYMBOL] = 3  # the members handed them over
        self.assertTrue(proof.lead())
        self.assertEqual(proof.stage(), P.POISONED)
        self.assertTrue(proof.lead())  # held by the poison, it waits
        s.items[P.BLOOD] = 1
        self.assertTrue(proof.lead())  # the antidote and straight to Sir Kristof
        self.assertEqual((proof.stage(), runner.talks[-2:]), (P.DONE, [P.KALIS, P.KRISTOF]))
        self.assertEqual(s.sent[-1], packets.build_use_item(P.ANTIDOTE + 9000))  # drunk, or it stays rooted

    def test_a_refusal_is_said(self):
        s = Bag(**{"1539": 80})
        proof = AllianceProof(s, Runner(s, lambda npc, prefer: None), None, Road())
        self.assertFalse(proof.lead())
        self.assertIn("Kristof", proof.refusal)


class MemberTest(unittest.TestCase):
    """A member's parts: the statue, a herb, the boxes, the way to the leader."""

    def test_the_statue_gives_a_symbol_and_it_goes_to_the_leader(self):
        s, road = Bag(level=41), Road()
        runner = Runner(s, lambda npc, prefer: s.items.update({P.SYMBOL: 1}))
        proof = AllianceProof(s, runner, None, road)
        self.assertEqual(proof.errand(P.SYMBOL_PART), P.DELIVER)
        self.assertEqual(proof.holds(), P.SYMBOL)
        self.assertEqual((proof.errand(P.DELIVER), road.went), (P.DELIVER, [P.STATUE, P.KALIS]))
        s.items.clear()  # handed over
        self.assertEqual(proof.errand(P.DELIVER), "")
        low = AllianceProof(Bag(level=39), runner, None, road)
        self.assertEqual(low.errand(P.SYMBOL_PART), "")
        self.assertIn("40", low.refusal)

    def test_a_way_that_ends_early_does_not_end_the_errand(self):
        s = Bag()
        road = Road()
        road.go_to_npc = lambda npc: False
        proof = AllianceProof(s, Runner(s, lambda npc, prefer: None), None, road)
        self.assertEqual(proof.errand(P.SYMBOL_PART), P.SYMBOL_PART)
        self.assertIn("no way", proof.refusal)

    def test_the_herb_the_boxes_and_the_blood(self):
        s, road = Bag(level=50), Road()
        state = {"boxes": False}

        def server(npc, prefer):
            if npc == "hunt":
                s.items[P.HERBS[20644]] = 1
            elif npc == P.ATHREA and not state["boxes"] and "30758-03.htm" in prefer:
                state["boxes"] = True
                s.npcs = {i: SimpleNamespace(npc_id=P.BOXES[i % 5]) for i in range(16)}
            elif npc == P.ATHREA and not s.npcs:
                s.items[P.BLOOD] = 1

        hunter = SimpleNamespace(hunt=lambda home, until, timeout, monsters: s.npcs.clear())
        runner = Runner(s, server)
        proof = AllianceProof(s, runner, hunter, road)
        self.assertEqual(proof.errand(P.HERB_PART, 20644), P.DELIVER)
        self.assertEqual(runner.hunts[0].kill_npcs, [20644])
        self.assertTrue(runner.hurried)
        self.assertFalse(runner.session.executor.hurry)
        self.assertTrue(60.0 < runner.spot_s < 120.0)  # an empty place is left soon
        self.assertEqual((proof.holds(), road.went), (P.BLOOD, [P.ATHREA, P.KALIS]))

    def test_a_hunt_that_cannot_be_is_told_from_one_that_takes_long(self):
        runner = Runner(Bag(level=50), lambda npc, prefer: None)
        proof = AllianceProof(runner.session, runner, None, Road())
        for ends, stuck in (("timeout", False), ("no spawn", True), ("done", False), ("deaths", True)):
            runner.ends = ends
            self.assertEqual((proof.errand(P.HERB_PART, 20685), proof.stuck), (P.HERB_PART, stuck), ends)

    def test_no_boxes_yet_and_no_herb_yet(self):
        s = Bag(level=50)
        runner = Runner(s, lambda npc, prefer: None)
        proof = AllianceProof(s, runner, None, Road())
        self.assertEqual(proof.errand(P.HERB_PART, 20685), P.HERB_PART)
        self.assertIn("no herb", proof.refusal)
        s.items[P.HERBS[20685]] = 1
        self.assertEqual(proof.errand(P.HERB_PART, 20685), P.BOXES_PART)  # the others are still hunting
        self.assertEqual(proof.refusal, "")  # it waits, that is no failure
        self.assertEqual(proof.errand(P.HERB_PART, 1), P.BOXES_PART)  # it has a herb: the shaman's name does not matter

    def test_nobody_waits_beside_athrea_for_ever(self):
        """2026-12-28: 23 minutes, a try a minute; one herb was not found, and the first one's holder was elsewhere."""
        s, now = Bag(level=50), [NOW]
        s.items[P.HERBS[20644]] = 1
        s.idle = lambda seconds: now.__setitem__(0, now[0] + seconds)
        proof = AllianceProof(s, Runner(s, lambda npc, prefer: None), None, Road())
        with mock.patch.object(P.time, "time", lambda: now[0]):
            part = P.HERB_PART
            while part:
                part = proof.errand(part, 20644)
                self.assertLess(now[0], NOW + P.BOXES_WAIT_S + 60)
            self.assertEqual(proof.herb(), P.HERBS[20644])  # it keeps it
            now[0] += 3000.0
            self.assertEqual(proof.errand(P.BOXES_PART), P.BOXES_PART)  # called: it waits again


def persona(**values) -> Persona:
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


POISONED = {"leader": True, "may_invite": False, "room": 0, "recruits": False,
            "quest": {"id": 501, "stage": P.POISONED, "symbols": 0}}
LOYAL = dict(social=0.9, teamplay=0.9, extraversion=0.8, agreeableness=0.9, conscientiousness=0.9)
WOLVES = {"id": 7, "name": "Wolves", "leader": "Aldric", "level": 3, "reputation": 0, "members": 5, "online": 5,
          "ally": ""}


class TalkTest(unittest.TestCase):
    """The clan agrees on the quest in its chat."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def talk(self, name: str, seed: int = 1) -> ClanTalk:
        talk = ClanTalk(persona(**LOYAL), random.Random(seed),
                        ClanMemory(name, file_record(Path(self.folder.name) / f"{name}.heard.json")))
        talk.persona_name = name
        return talk

    @staticmethod
    def status(name, clan_self, level=50, players=(), at=NOW, **more) -> dict:
        return {"name": name, "level": level, "class_id": 0, "time": at, "clan": WOLVES, "position": [0, 0, 0],
                "clan_self": {"can_join": True, **clan_self},
                "players": [{"name": p, "clan": True, "distance": d} for p, d in players], **more}

    @staticmethod
    def said(out: list, channel: str = "clan") -> list[Say]:
        return [o for o in out if isinstance(o, Say) and o.channel == channel]

    @staticmethod
    def commands(out: list) -> list[dict]:
        return [o for o in out if not isinstance(o, Say)] + [c for o in out if isinstance(o, Say) for c in o.then]

    def chat(self, speaker: str, text: str) -> dict:
        return {"kind": "chat", "name": speaker, "channel": "clan", "text": text}

    def sent(self, out: list) -> dict[str, int]:
        """Whom the leader's lines send to which shaman."""
        lines = [read_quest(line.text) for line in self.said(out)]
        return {name: shaman for line in lines if line and line["part"] == "herb" for name, shaman in line["who"].items()}

    def test_the_herbs_go_by_level_and_to_another_when_one_cannot(self):
        """2026-12-28: level 45 was sent to shamans of 49 and tried 171 times, and the leader never heard of it."""
        boss = self.talk("Aldric")
        lead = {**POISONED, "members": [{"name": n, "level": level, "online": True, "grade": 5, "unit": 0, "seen": 0}
                                        for n, level in (("Bran", 77), ("Kael", 49), ("Mira", 54))]}

        def turn(after: float) -> dict[str, int]:
            boss.told(self.status("Aldric", lead, at=NOW + after))
            return self.sent(boss.step(NOW + after))

        self.assertEqual(turn(0), {"bran": 20576, "kael": 20685, "mira": 20644})
        self.assertEqual(turn(60), {})
        # Mira cannot, and says so once; the leader sends others at once, only those whose shaman is another now
        mira = self.talk("Mira", 2)
        closed = {"quest": 501, "part": "herb", "monster": 20644, "at": NOW + 90}
        mira.told(self.status("Mira", {"leader": False, "errand_closed": closed}, at=NOW + 100))
        line, = self.said(mira.step(NOW + 100))
        self.assertEqual(read_quest(line.text), {"part": "stuck", "monster": 20644})
        self.assertEqual(self.said(mira.step(NOW + 110)), [])
        self.assertTrue(boss.event(self.chat("Mira", line.text), NOW + 101))
        self.assertEqual(turn(102), {"bran": 20644, "mira": 20576})
        # one with a herb keeps to it; when nothing is left for Mira, that is said once
        have = Recruiter(random.Random(1)).line("q_have", shaman="Harit Lizardman Shaman")
        self.assertEqual(read_quest(have), {"part": "have", "monster": 20644})
        self.assertTrue(boss.event(self.chat("Bran", have), NOW + 110))
        stuck = Recruiter(random.Random(1))
        boss.event(self.chat("Mira", stuck.line("q_stuck", shaman="Oel Mahum Witch Doctor")), NOW + 111)
        self.assertEqual(turn(112), {"kael": 20576, "mira": 20685})
        boss.event(self.chat("Mira", stuck.line("q_stuck", shaman="Vanor Silenos Shaman")), NOW + 121)
        boss.told(self.status("Aldric", lead, at=NOW + 122))
        said = self.said(boss.step(NOW + 122))
        self.assertEqual([read_quest(line.text) for line in said], [None])
        self.assertEqual(turn(2000), {})

    def test_a_new_poison_wants_new_herbs(self):
        """2026-12-28: the leader counted on a herb of the try before, and nobody was sent for it."""
        boss = self.talk("Aldric")
        members = [{"name": n, "level": 55, "online": True, "grade": 5, "unit": 0, "seen": 0} for n in ("Bran", "Kael", "Mira")]
        have = Recruiter(random.Random(1)).line("q_have", shaman="Harit Lizardman Shaman")

        def turn(quest: dict, after: float) -> dict[str, int]:
            boss.told(self.status("Aldric", {**quest, "members": members}, at=NOW + after))
            return self.sent(boss.step(NOW + after))

        waits = {**POISONED, "quest": {**POISONED["quest"], "stage": "symbols"}}
        turn(waits, 0)
        boss.event(self.chat("Bran", have), NOW + 1)
        self.assertEqual(len(turn(POISONED, 400)), 3)
        boss.event(self.chat("Bran", have), NOW + 401)
        self.assertNotIn("bran", turn(POISONED, 1200))

    def test_who_gave_a_symbol_and_is_free_goes_for_a_missing_herb_too(self):
        boss = self.talk("Aldric")
        lead = {**POISONED, "members": [{"name": n, "level": level, "online": True, "grade": 5, "unit": 0, "seen": 0}
                                        for n, level in (("Bran", 77), ("Kael", 50), ("Mira", 52), ("Odo", 53), ("Pip", 45))]}
        boss.told(self.status("Aldric", lead))
        for name in ("Pip", "Odo", "Kael", "Mira", "Bran"):  # their symbols are in, the last one first in the row
            boss.event({"kind": "trade_changed", "player": name, "own": [], "other": [{"item_id": P.SYMBOL}]}, NOW)
        self.assertEqual(self.sent(boss.step(NOW)), {"bran": 20576, "kael": 20685, "mira": 20644})
        have = Recruiter(random.Random(1)).line("q_have", shaman="Oel Mahum Witch Doctor")
        self.assertTrue(boss.event(self.chat("Bran", have), NOW + 60))
        boss.told(self.status("Aldric", lead, at=NOW + 61))
        self.assertEqual(self.sent(boss.step(NOW + 61)), {"odo": 20685})  # Pip is too low for a shaman
        boss.told(self.status("Aldric", lead, at=NOW + 70))
        self.assertEqual(self.sent(boss.step(NOW + 70)), {})
        # Odo gave none: the three are not told all over again
        self.assertTrue(boss.event(self.chat("Odo", Recruiter(random.Random(1)).line("q_no_symbol")), NOW + 71))
        boss.told(self.status("Aldric", lead, at=NOW + 72))
        self.assertEqual(self.said(boss.step(NOW + 72)), [])
        # later on, too, nobody goes for the found one, whoever came first
        boss.memory.helpers.reverse()
        boss.memory.helpers.remove("Bran")
        for after in (2000, 4000):
            boss.told(self.status("Aldric", lead, at=NOW + after))
            self.assertNotIn(20576, self.sent(boss.step(NOW + after)).values())
        # one is enough: when Kael has the herb, Odo hunts no longer
        have = Recruiter(random.Random(1)).line("q_have", shaman="Vanor Silenos Shaman")
        for monster, ends in ((20685, 1), (20644, 0)):
            odo = self.talk("Odo", 2)
            odo.told(self.status("Odo", {"leader": False, "gave_symbol": True,
                                         "errand": {"quest": 501, "part": "herb", "monster": monster, "herb": 0}}))
            odo.event(self.chat("Kael", have), NOW + 80)
            self.assertEqual([c["args"] for c in self.commands(odo.step(NOW + 81)) if c["kind"] == "clan_errand"],
                             [{"quest": 501, "part": "herb", "monster": 0}] * ends)

    def test_with_three_herbs_the_leader_calls_to_athrea(self):
        """Morlen, HolyArrow and Bovosai of 2026-12-28: the finder of the first herb had said that it gave no symbol."""
        boss = self.talk("Aldric")
        lead = {**POISONED, "members": [{"name": n, "level": 56, "online": True, "grade": 5, "unit": 0, "seen": 0}
                                        for n in ("Arrow", "Morlen", "Bovosai", "Ralen")]}
        words = Recruiter(random.Random(1))

        def turn(after: float) -> list[Say]:
            boss.told(self.status("Aldric", lead, at=NOW + after))
            return self.said(boss.step(NOW + after))

        turn(0)
        boss.event(self.chat("Arrow", words.line("q_no_symbol")), NOW + 10)
        turn(20)
        boss.event(self.chat("Arrow", words.line("q_have", shaman="Oel Mahum Witch Doctor")), NOW + 400)
        for after in (401, 1000, 1900):  # nobody is sent for the herb that is found
            self.assertNotIn(20576, self.sent(turn(after)).values())
        boss.event(self.chat("Morlen", words.line("q_have", shaman="Harit Lizardman Shaman")), NOW + 2000)
        self.assertLessEqual(set(self.sent(turn(2001)).values()), {20685})
        boss.event(self.chat("Bovosai", words.line("q_have", shaman="Vanor Silenos Shaman")), NOW + 2100)
        line, = turn(2101)
        self.assertEqual(read_quest(line.text), {"part": "boxes", "first": "Arrow"})
        self.assertEqual(turn(2200), [])
        self.assertEqual(len(turn(2402)), 1)
        for text in Recruiter.Q_BOXES:
            self.assertEqual(read_quest(text.format(name="Arrow")), {"part": "boxes", "first": "Arrow"})
        for me, goes in (({"gave_symbol": True, "herb": 3832}, 1), ({"gave_symbol": True}, 1), ({}, 0),
                         ({"gave_symbol": True, "errand": {"quest": 501, "part": "herb", "monster": 20685}}, 1),
                         ({"gave_symbol": True, "errand": {"quest": 501, "part": "boxes"}}, 0),
                         ({"gave_symbol": True, "errand": {"quest": 501, "part": "deliver", "holds": P.BLOOD}}, 0)):
            morlen = self.talk("Morlen", 2)
            morlen.told(self.status("Morlen", {"leader": False, **me}))
            self.assertTrue(morlen.event(self.chat("Aldric", line.text), NOW + 2102))
            out = [c["args"] for c in self.commands(morlen.step(NOW + 2103)) if c["kind"] == "clan_errand"]
            self.assertEqual(out, [{"quest": 501, "part": "boxes"}] * goes, me)

    def test_who_has_a_herb_and_no_errand_says_so(self):
        arrow = self.talk("Arrow")
        arrow.told(self.status("Arrow", {"leader": False, "gave_symbol": True, "herb": 3834}))
        line, = self.said(arrow.step(NOW))
        self.assertEqual(read_quest(line.text), {"part": "have", "monster": 20576})
        self.assertEqual(self.said(arrow.step(NOW + 5)), [])
        self.assertTrue(arrow.event(self.chat("Aldric", "Arrow з Vanor Silenos Shaman"), NOW + 6))  # the leader forgot
        out = arrow.step(NOW + 7)
        self.assertEqual((len(self.said(out)), self.commands(out)), (1, []))

    def test_who_died_too_often_says_so_once(self):
        mira = self.talk("Mira")
        closed = {"quest": 503, "part": "eggs", "monster": 0, "at": NOW - 5, "deaths": 3}
        mira.told(self.status("Mira", {"leader": False, "errand_closed": closed}))
        line, = self.said(mira.step(NOW))
        self.assertIn("3", line.text)
        self.assertEqual(self.said(mira.step(NOW + 5)), [])
        for text in Recruiter.Q_FELL:
            self.assertIsNone(read_quest(text.format(deaths=3)), text)

    def test_a_leader_that_forgot_hears_again_who_has_a_herb(self):
        kael = self.talk("Kael")
        kael.told(self.status("Kael", {"leader": False, "errand": {"quest": 501, "part": "herb", "monster": 20644, "herb": 3832}}))
        self.assertEqual(len(self.said(kael.step(NOW))), 1)
        self.assertEqual(self.said(kael.step(NOW + 10)), [])
        kael.event(self.chat("Aldric", "Mira з Vanor Silenos Shaman"), NOW + 11)
        self.assertEqual(self.said(kael.step(NOW + 12)), [])
        kael.event(self.chat("Aldric", "Mira з Harit Lizardman Shaman"), NOW + 13)
        line, = self.said(kael.step(NOW + 14))
        self.assertEqual(read_quest(line.text), {"part": "have", "monster": 20644})
        # ... and Mira, sent for it in vain, gets one that is missing
        boss = self.talk("Aldric", 3)
        lead = {**POISONED, "members": [{"name": n, "level": 60, "online": True, "grade": 5, "unit": 0, "seen": 0}
                                        for n in ("Bran", "Mira", "Odo")]}
        boss.told(self.status("Aldric", lead))
        first = self.sent(boss.step(NOW))
        mira = first.pop(next(n for n, m in first.items() if m == 20644))
        self.assertEqual(mira, 20644)
        self.assertTrue(boss.event(self.chat("Kael", line.text), NOW + 20))
        boss.told(self.status("Aldric", lead, at=NOW + 21))
        again = self.sent(boss.step(NOW + 21))
        self.assertEqual(len(again), 1)
        self.assertNotIn(20644, again.values())

    def test_only_who_gave_a_symbol_goes_for_a_herb(self):
        """The server gives herbs to no others. After a restart the leader knew nobody and named the first three."""
        boss = self.talk("Aldric")
        lead = {**POISONED, "members": [{"name": n, "level": 60, "online": True, "grade": 5, "unit": 0, "seen": 0}
                                        for n in ("Bran", "Dana", "Kael", "Mira", "Odo")]}
        boss.told(self.status("Aldric", lead))
        for name in ("Bran", "Odo", "Mira"):
            boss.event(self.chat(name, Recruiter(random.Random(3)).line("q_going")), NOW + 1)
        for name in ("Kael", "Mira"):  # their symbols are in: before those that only said they come
            boss.event({"kind": "trade_changed", "player": name, "own": [], "other": [{"item_id": P.SYMBOL}]}, NOW + 2)
        again = self.talk("Aldric")
        again.told(self.status("Aldric", lead))
        self.assertEqual(set(self.sent(again.step(NOW + 3))), {"mira", "kael", "bran"})
        bran = self.talk("Bran", 2)
        bran.told(self.status("Bran", {"leader": False}))
        self.assertTrue(bran.event(self.chat("Aldric", "Bran з Oel Mahum Witch Doctor"), NOW + 4))
        out = bran.step(NOW + 5)
        self.assertEqual([c for c in self.commands(out) if c["kind"] == "clan_errand"], [])
        self.assertTrue(again.event(self.chat("Bran", self.said(out)[0].text), NOW + 6))
        self.assertIn("odo", self.sent(again.step(NOW + 7)))

    def test_a_member_takes_another_shaman_but_not_the_closed_one(self):
        order = "Mira з Oel Mahum Witch Doctor"
        for me, goes in (({"errand": {"quest": 501, "part": "herb", "monster": 20644, "herb": 0}}, 1),
                         ({"errand": {"quest": 501, "part": "herb", "monster": 0, "herb": 0}}, 1),  # its herb was found
                         ({"errand": {"quest": 501, "part": "herb", "monster": 20576, "herb": 0}}, 0),
                         ({"errand": {"quest": 501, "part": "herb", "monster": 20644, "herb": 3832}}, 0),
                         ({"errand_closed": {"quest": 501, "part": "herb", "monster": 20576, "at": NOW - 900}}, 0)):
            mira = self.talk("Mira", 2)
            mira.told(self.status("Mira", {"leader": False, "gave_symbol": True, **me}))
            mira.event(self.chat("Aldric", order), NOW + 1)
            self.assertEqual(len([c for c in self.commands(mira.step(NOW + 2)) if c["kind"] == "clan_errand"]), goes, me)

    def test_the_words_of_the_quest_are_read_as_meant(self):
        words = Recruiter()
        for kind, reads in (("Q_HAVE", {"part": "have", "monster": 20685}), ("Q_STUCK", {"part": "stuck", "monster": 20685}),
                            ("Q_STUCK_STATUE", {"part": "stuck", "monster": 0}), ("Q_NO_HERB", None),
                            ("Q_SYMBOLS", {"part": "symbol"}), ("Q_GOING", {"part": "going"}), ("Q_NO_SYMBOL", {"part": "no symbol"}), ("Q_HERBS", None)):
            for text in getattr(words, kind):
                self.assertEqual(read_quest(text.format(shaman="Vanor Silenos Shaman")), reads, text)

    def test_symbols_herbs_and_the_hand_over(self):
        members = [{"name": n, "level": 50, "online": True, "grade": 5, "unit": 0, "seen": 0}
                   for n in ("Mira", "Kael", "Bran", "Dana")]
        boss = self.talk("Aldric")
        lead = {"leader": True, "may_invite": False, "room": 0, "members": members, "recruits": False,
                "quest": {"id": 501, "stage": P.WAIT_SYMBOLS, "symbols": 0}}
        boss.told(self.status("Aldric", lead))
        call = self.said(boss.step(NOW))[0]
        self.assertEqual(read_quest(call.text), {"part": "symbol"})
        self.assertEqual(self.said(boss.step(NOW + 60)), [])  # not again at once
        # three members come, the leader remembers who
        mira = self.talk("Mira", 2)
        mira.told(self.status("Mira", {"leader": False}))
        mira.rng.random = lambda: 0.0  # willing
        self.assertTrue(mira.event(self.chat("Aldric", call.text), NOW + 1))
        out = mira.step(NOW + 2)
        self.assertEqual(read_quest(self.said(out)[0].text), {"part": "going"})
        self.assertEqual(self.commands(out), [{"kind": "clan_errand", "args": {"quest": 501, "part": "symbol"},
                                               "why": "Aldric needs three members at the statue"}])
        for name in ("Mira", "Kael", "Bran"):
            self.assertTrue(boss.event(self.chat(name, Recruiter(random.Random(3)).line("q_going")), NOW + 5))
        gave = self.talk("Odo", 7)
        gave.told(self.status("Odo", {"leader": False, "gave_symbol": True}))
        gave.rng.random = lambda: 0.0
        self.assertFalse(gave.event(self.chat("Aldric", call.text), NOW + 1))  # the leader still waits for the others
        healer = self.talk("Heal", 8)
        healer.told({**self.status("Heal", {"leader": False}), "class_id": 16})
        healer.rng.random = lambda: 0.0
        self.assertFalse(healer.event(self.chat("Aldric", call.text), NOW + 1))  # it would hunt the shaman alone
        self.assertTrue(healer.event(self.chat("Aldric", call.text), NOW + 700))  # nobody else has come
        low = self.talk("Pip", 3)
        low.told(self.status("Pip", {"leader": False}, level=35))
        self.assertFalse(low.event(self.chat("Aldric", call.text), NOW + 1))  # the statue takes 40+
        low.told(self.status("Pip", {"leader": False}, level=45))
        low.rng.random = lambda: 0.0
        self.assertFalse(low.event(self.chat("Aldric", call.text), NOW + 1))  # and the shamans are of level 49 to 55
        # with the symbol beside the leader: a trade, the symbol in, OK
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 501, "part": "deliver", "holds": P.SYMBOL}},
                              players=[("Aldric", 900)], at=NOW + 300))
        self.assertEqual(self.commands(mira.step(NOW + 300)), [])  # not near enough yet
        mira.told(self.status("Mira", {"leader": False, "errand": {"quest": 501, "part": "deliver", "holds": P.SYMBOL}},
                              players=[("Aldric", 0)], at=NOW + 320))  # on the very same spot, too
        self.assertEqual([c["kind"] for c in self.commands(mira.step(NOW + 320))], ["trade_open"])
        self.assertEqual(self.commands(mira.step(NOW + 325)), [])  # one trade at a time
        mira.event({"kind": "trade_changed", "player": "Aldric", "own": [], "other": []}, NOW + 326)
        self.assertEqual([(c["kind"], c["args"]) for c in self.commands(mira.step(NOW + 327))],
                         [("trade_add", {"item_id": P.SYMBOL, "count": 1}), ("trade_confirm", {})])
        # poisoned, the leader sends the three that came for the herbs, each for its own
        boss.told(self.status("Aldric", {**lead, "quest": {"id": 501, "stage": P.POISONED, "symbols": 0}}, at=NOW + 600))
        poisoned, *herbs = self.said(boss.step(NOW + 600))
        self.assertIsNone(read_quest(poisoned.text))
        self.assertEqual([read_quest(line.text) for line in herbs],  # a line each: the game cuts a long one in two
                         [{"part": "herb", "who": {name: shaman}} for name, shaman in
                          (("bran", 20685), ("kael", 20644), ("mira", 20576))])
        for_bran, for_kael, _ = herbs
        self.assertFalse(any(len(line.text) > 80 for line in herbs))
        kael = self.talk("Kael", 4)
        kael.told(self.status("Kael", {"leader": False, "gave_symbol": True}, at=NOW + 600))
        kael.rng.random = lambda: 0.0
        self.assertTrue(kael.event(self.chat("Aldric", for_kael.text), NOW + 601))
        self.assertEqual(self.commands(kael.step(NOW + 602))[0]["args"], {"quest": 501, "part": "herb", "monster": 20644})
        # still on its way to the statue (called twice), or with the symbol handed over: the herb goes first
        for errand, goes in (({"part": "symbol", "holds": 0}, True), ({"part": "deliver", "holds": 0}, True),
                             ({"part": "deliver", "holds": P.BLOOD}, False), ({"part": "herb", "holds": 0}, False)):
            bran = self.talk("Bran", 6)
            bran.told(self.status("Bran", {"leader": False, "gave_symbol": True, "errand": {"quest": 501, **errand}}, at=NOW + 600))
            bran.rng.random = lambda: 0.0
            self.assertEqual(bran.event(self.chat("Aldric", for_bran.text), NOW + 601), goes)
        # the poison killed the leader: it says so once, and each member forgets its symbol, whatever it was sent on
        boss.told(self.status("Aldric", {**lead, "quest": {"id": 501, "stage": P.START, "symbols": 0,
                                                           "anew_at": NOW + 690}}, at=NOW + 700))
        anew = self.said(boss.step(NOW + 700))[0]
        self.assertEqual(read_quest(anew.text), {"part": "anew"})
        self.assertEqual(self.said(boss.step(NOW + 710)), [])
        self.assertTrue(bran.event(self.chat("Aldric", anew.text), NOW + 701))
        self.assertEqual(self.commands(bran.step(NOW + 702))[-1]["args"], {"quest": 501, "part": "anew"})
        self.assertEqual([read_quest(line) for line in Recruiter.Q_ANEW], [{"part": "anew"}] * 2)
        dana = self.talk("Dana", 5)
        dana.told(self.status("Dana", {"leader": False}, at=NOW + 600))
        self.assertFalse(dana.event(self.chat("Aldric", for_kael.text), NOW + 601))  # not named


if __name__ == "__main__":
    unittest.main()
