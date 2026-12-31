"""
Buffs for a player outside the party: who responds to the ask and what it says, and the buffing itself.

Run from ``l2_agent/``: ``python -m unittest tests.test_favours``.
"""

import json
import random
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.mind import favour
from l2_agent.mind.directives import parse_command
from l2_agent.mind.favour import BuffFavour
from l2_agent.mind.port import append_line
from l2_agent.society.router import asks_buff, called, classify
from l2_agent.society.society import Society
from l2_agent.society.talker import BANK
from l2_client import packets

CLERIC, ORC_SHAMAN, KNIGHT = 15, 50, 4


class AskTest(unittest.TestCase):
    """The owner's lines of 2026-12-31 and those of the agents of the night before."""

    def test_asks(self):
        for line in ("бафніть, будь ласка", "holyviking бафні ", "Nenebo блафні, будь ласка", "хтось бафне?", "нуль сс, йду до гк, бафне хто", "бфани мене",
                     "можеш бафнути?", "треба баф", "дай баф", "buff me pls", "bafny pls", "Rika баф", "можна баф?",
                     "shakomi, ти можеш підбаффити мене?", "я тут, дд без сс. хтось має баф?", "сс закінчились, хтось бафне?"):
            self.assertTrue(asks_buff(line), line)
            self.assertEqual(classify(line)[1].name, "buff", line)

    def test_no_asks(self):
        for line in ("ну я без сосок, хтось хоче баф?", "мб хіл, треба баф?", "афк на хвильку, іду за бафом і шмотом",
                     "дякс за баф", "я тут, чекаю на баф", "без бафів не качаю", "бахни моба", "сам бафни його",
                     "баф, але швидко, моби зростають))", "я маю сс д, бафну HolyFox77", "який баф спав?", "привіт"):
            self.assertFalse(asks_buff(line), line)

    def test_the_answers_are_no_asks(self):
        """Else two agents answer each other for ever."""
        for key, lines in BANK.items():
            if key.startswith("favour_") or key in ("not_my_role", "refuse_angry"):
                for line in lines:
                    self.assertFalse(asks_buff(line), line)

    def test_who_is_called(self):
        self.assertEqual(called("holyviking бафні", "HolyViking99", {"holyviking"}), "holyviking")
        self.assertEqual(called("holyviking бафні", "holyviking", {"HolyViking99"}), "holyviking")
        self.assertEqual(called("holyvik бафни", "HolyViking99", set()), "HolyViking99")
        self.assertIsNone(called("хтось бафне?", "rika21", {"Nenebo"}))


class SocietyFavourTest(unittest.TestCase):
    """Agents of the society in a town beside a stranger."""

    AGENTS = (("a1", "Rika", CLERIC), ("a2", "Nenebo", CLERIC), ("a3", "SteelRider", KNIGHT), ("a4", "Boka", ORC_SHAMAN))

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind, self.now, self.n = root / "mind", time.time(), 0
        for account, name, cls in self.AGENTS:
            (self.mind / account).mkdir(parents=True)
            (self.mind / account / "events.jsonl").write_text("")
            self.status(account, name=name, class_id=cls, level=30, mp=[700, 700], hp=[900, 900], party=[],
                        players=[{"name": "Sumo", "distance": 300}])
        self.society = Society([a for a, _, _ in self.AGENTS], rng=random.Random(3), root=self.mind,
                               social_dir=root / "social", persona_dir=root / "persona")
        self.society.favours.likes_to = lambda link, attitude, named: 1.0
        self.society.step(now=self.now)

    def tearDown(self):
        self.dir.cleanup()

    def status(self, account, **new):
        path = self.mind / account / "status.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**old, **new}))

    def event(self, account, kind, **data):
        self.n += 1
        append_line(self.mind / account / "events.jsonl", {"id": self.n, "time": self.now, "kind": kind, **data})

    def chat(self, text, channel="all", name="Sumo", to=("a1", "a2", "a3", "a4")):
        for account in to:
            self.event(account, "chat", channel=channel, name=name, text=text, own=False)

    def run_for(self, seconds):
        for _ in range(int(seconds * 2)):
            self.now += 0.5
            self.society.step(self.now)

    def sent(self, account, kind=None):
        path = self.mind / account / "commands.jsonl"
        out = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [c for c in out if kind is None or c["kind"] == kind]

    def test_called_by_its_name(self):
        self.chat("Nenebo блафні, будь ласка")
        self.run_for(10)
        (command,) = self.sent("a2", "buff_player")
        self.assertEqual(command["args"], {"player": "Sumo"})
        parse_command(command)
        self.event("a2", "directive_done", what="buff_player", note="buffed 5", **{"id": command["id"]})
        self.run_for(30)
        (word,) = self.sent("a2", "say")
        self.assertEqual(word["args"]["channel"], "all")
        for other in ("a1", "a3", "a4"):
            self.assertEqual(self.sent(other), [])
        self.chat("Nenebo ще бафни")  # too soon: one word, and no "зараз" before it
        self.run_for(30)
        self.assertEqual([c["kind"] for c in self.sent("a2")], ["buff_player", "say", "say"])
        self.assertTrue(any(line[:6] in self.sent("a2")[-1]["args"]["text"].lower() for line in BANK["favour_lately"]))

    def test_the_refusal_comes_once_into_the_same_chat(self):
        self.society.favours.likes_to = lambda link, attitude, named: 0.0
        self.status("a2", party=[{"name": "Kaya", "class_id": 4, "hp": 100}], party_leader="Kaya")
        self.chat("Nenebo бафни")
        self.run_for(30)
        (word,) = self.sent("a2")
        self.assertEqual((word["kind"], word["args"]["channel"]), ("say", "all"))
        self.chat("бафни", channel="whisper", to=("a2",))
        self.run_for(30)
        self.assertEqual((self.sent("a2")[-1]["args"]["channel"], self.sent("a2")[-1]["args"]["to"]), ("whisper", "Sumo"))

    def test_one_who_cannot_says_why(self):
        for account, name, lines in (("a3", "SteelRider", "not_my_role"), ("a4", "Boka", "favour_party_only")):
            self.chat(f"{name} бафни")
            self.run_for(12)
            (word,) = self.sent(account)
            self.assertTrue(any(line[:8].lower() in word["args"]["text"].lower() for line in BANK[lines]), word)
        self.status("a1", mp=[60, 700])
        self.chat("Rika бафни")
        self.run_for(30)
        self.assertEqual([c["kind"] for c in self.sent("a1")], ["say"])

    def test_an_ask_to_all_is_for_those_who_can(self):
        self.chat("бафніть, будь ласка")
        self.run_for(12)
        self.assertEqual(self.sent("a3") + self.sent("a4"), [])
        volunteers = [c for a in ("a1", "a2") for c in self.sent(a, "buff_player")]
        self.assertTrue(volunteers)
        self.assertTrue(all(c["args"].get("volunteer") for c in volunteers))
        self.assertFalse(self.sent("a1", "say") + self.sent("a2", "say"))  # the word comes when it is done

    def test_nobody_goes_when_another_has_answered(self):
        self.chat("хтось бафне?")
        self.run_for(1)
        self.chat("стій, зараз", name="Prophet")
        self.run_for(20)
        self.assertEqual(self.sent("a1") + self.sent("a2"), [])

    def test_the_busy_let_it_be(self):
        self.status("a1", play="fight")
        self.status("a2", party=[{"name": "Kaya", "class_id": 4, "hp": 40, "distance": 200}])
        self.chat("бафніть")
        self.run_for(12)
        self.assertEqual(self.sent("a1") + self.sent("a2"), [])

    def plans(self, account, player):
        link = next(x for x in self.society.links if x.account == account)
        before = len(self.sent(account, "buff_player"))
        self.society._planned(link, [{"id": "l1", "kind": "buff_player", "args": {"player": player}, "why": "x"}], self.now)
        return len(self.sent(account, "buff_player")) - before

    def test_the_model_buffs_only_who_asked(self):
        """2026-12-31: 680 of 692 orders were the model's, nobody had asked for most of them."""
        self.assertEqual(self.plans("a1", "Sumo"), 0)
        self.society.favours.likes_to = lambda link, attitude, named: 0.0
        self.chat("бафніть, будь ласка")
        self.run_for(1)
        self.assertEqual((self.plans("a3", "Sumo"), self.plans("a4", "Sumo")), (0, 0), "they cannot")
        self.assertEqual(self.plans("a1", "Sumo"), 1)
        self.assertTrue(self.sent("a1", "buff_player")[-1]["args"]["volunteer"])
        self.assertEqual(self.plans("a2", "Sumo"), 1, "it learns of the other's cast in the game, not from here")
        self.assertTrue(self.sent("a2", "buff_player")[-1]["args"]["volunteer"])
        self.now += 60
        self.assertEqual((self.plans("a1", "Sumo"), self.plans("a2", "Sumo")), (0, 0), "not the same one so soon")
        self.now += 400
        self.assertEqual(self.plans("a1", "Sumo"), 0, "asked long ago")

    def test_the_model_buffs_a_friend_now_and_then_and_nobody_unfit(self):
        links = {x.account: x for x in self.society.links}
        links["a1"].state.relations.friends = lambda: {"Sumo", "Kaya", "Far"}
        self.status("a1", party=[{"name": "Kaya", "class_id": 4, "hp": 100}],
                    players=[{"name": "Sumo", "distance": 300}, {"name": "Kaya", "distance": 90}, {"name": "Far", "distance": 4000}])
        self.run_for(1)
        self.assertEqual((self.plans("a1", "Kaya"), self.plans("a1", "Far"), self.plans("a1", "Gone")), (0, 0, 0))
        self.status("a1", mp=[60, 700])
        self.run_for(1)
        self.assertEqual(self.plans("a1", "Sumo"), 0, "no MP to give")
        self.status("a1", mp=[700, 700])
        self.run_for(1)
        self.assertEqual(self.plans("a1", "Sumo"), 1)
        self.now += 1000
        self.assertEqual(self.plans("a1", "Sumo"), 0)

    def test_agents_ask_each_other_but_not_all_day(self):
        self.chat("Rika, бафнеш?", name="SteelRider", to=("a1",))
        self.run_for(10)
        self.assertEqual(self.sent("a1", "buff_player")[0]["args"]["player"], "SteelRider")
        self.event("a1", "directive_done", what="buff_player", note="buffed 5", id=self.sent("a1", "buff_player")[0]["id"])
        self.run_for(20)
        before = len(self.sent("a1"))
        self.chat("Rika, бафнеш?", name="SteelRider", to=("a1",))
        self.run_for(20)
        self.assertEqual(len(self.sent("a1")), before)

    def test_it_says_when_it_did_not_work(self):
        self.chat("бафни", channel="whisper", to=("a1",))
        self.run_for(5)
        (command,) = self.sent("a1", "buff_player")
        self.event("a1", "directive_failed", what="buff_player", note="away", id=command["id"])
        self.run_for(10)
        self.assertTrue(any(line[:6] in self.sent("a1", "say")[-1]["args"]["text"].lower() for line in BANK["favour_far"]))

    def test_one_line_told_late_is_answered_once(self):
        """2026-12-31: "сорі, ні" and four seconds later "ні" to the same line."""
        self.chat("йди за мною", channel="all", to=("a1",))
        self.run_for(7)
        self.assertNotIn(True, [self.society.decided[k][1] != {"a1"} for k in self.society.decided])
        at = [d[0] for d in self.society.decided.values()]
        self.chat("йди за мною", channel="all", to=("a2",))
        self.run_for(1)
        self.assertEqual([d[0] for d in self.society.decided.values()], at)


class FakeSession:
    """The session as far as the buffing needs it: the server casts what it is told to."""

    ME, SUMO, OTHER = 1, 2, 3

    def __init__(self):
        skills = [{"id": k, "level": 1} for k in (1068, 1040, 1204, 1085)]
        self.char = SimpleNamespace(object_id=self.ME, skills=skills, cur_mp=700, max_mp=700)
        self.world = SimpleNamespace(dead=False, sitting=True, cast_until=0.0, target_id=99)
        self.party, self.players = None, {self.SUMO: (300, 0)}
        self.player_info = {self.SUMO: {"name": "Sumo", "base_class": 4}}
        self.shops, self.listeners, self.sent, self.position = {}, [], [], (0, 0, 0)
        self.journal = SimpleNamespace(write=lambda record: None)
        self.takes = True

    def player_at(self, oid):
        return self.players.get(oid)

    def height_of(self, _oid):
        return 0

    def distance(self, x, y):
        return ((self.position[0] - x) ** 2 + (self.position[1] - y) ** 2) ** 0.5

    def cast(self, caster, target, skill):
        for listener in self.listeners:
            listener(bytes([packets.GameServerPacket.MAGIC_SKILL_USE]) + struct.pack(
                "<iiiiii", caster, target, skill, 1, 0, 0) + bytes(20), time.time())

    def send(self, packet):
        self.sent.append(packet)
        if packet == packets.build_request_action_use(0):
            self.world.sitting = False
        for sk in self.char.skills:
            if self.takes and packet == packets.build_use_skill(sk["id"]):
                self.cast(self.ME, self.world.target_id, sk["id"])

    def wait_until(self, predicate, timeout, step=0.1):
        return bool(predicate())

    def idle(self, seconds):
        pass


class BuffFavourTest(unittest.TestCase):
    """The buffing: the set, the target, what stops it."""

    def setUp(self):
        self.s = FakeSession()
        self.walks = []

        def walk(target, **kwargs):
            self.walks.append(target)
            self.s.position = (target.x - 200, target.y, 0)

        self.character = SimpleNamespace(session=self.s, in_fight=False, fighter=SimpleNamespace(nav=SimpleNamespace(move_to=walk)))
        self.favour = BuffFavour(self.character)

    def casts(self):
        return [k["id"] for p in self.s.sent for k in self.s.char.skills if p == packets.build_use_skill(k["id"])]

    def test_a_fighter_gets_the_fighters_set(self):
        self.assertEqual(self.favour.give("Sumo", 2), (True, "buffed 3"))
        self.assertEqual(self.casts(), [1068, 1040, 1204])
        self.assertEqual(self.s.world.target_id, 2)
        self.assertFalse(self.s.world.sitting)
        self.assertEqual(self.favour.give("Sumo", 2), (True, favour.LATELY))

    def test_a_mystic_gets_acumen(self):
        self.s.player_info[2]["base_class"] = 39
        self.favour.give("Sumo", 2)
        self.assertEqual(self.casts()[0], 1085)

    def test_it_walks_up(self):
        self.s.players[2] = (1200, 0)
        self.assertTrue(self.favour.give("Sumo", 2)[0])
        self.assertEqual(len(self.walks), 1)
        self.s.players[2] = (9000, 0)
        self.assertEqual(self.favour.give("Other", 2), (False, favour.AWAY))

    def test_who_gets_nothing(self):
        for change, why in ((lambda: self.s.shops.update({2: {}}), favour.STORE),
                            (lambda: self.s.player_info[2].update(pvp=True), favour.FLAGGED),
                            (lambda: setattr(self.character, "in_fight", True), favour.FIGHT),
                            (lambda: setattr(self.s.char, "cur_mp", 100), favour.MANA),
                            (lambda: self.s.char.skills.clear(), favour.NOTHING),
                            (lambda: setattr(self.s, "takes", False), favour.REFUSES),
                            (lambda: setattr(self.s, "party", SimpleNamespace(members={7: {"cur_hp": 30, "max_hp": 100}})),
                             favour.FIGHT)):
            self.setUp()
            change()
            self.assertEqual(self.favour.give("Sumo", 2), (False, why))
        self.setUp()
        self.assertEqual(self.favour.give("Nobody", None), (False, favour.AWAY))

    def test_the_mp_of_the_party_stays(self):
        self.s.char.cur_mp, self.s.party = 340, SimpleNamespace(members={})
        self.assertEqual(self.favour.give("Sumo", 2), (False, favour.MANA))

    def test_a_volunteer_leaves_it_to_another(self):
        self.s.cast(3, 2, 1068)
        self.assertEqual(self.favour.give("Sumo", 2, volunteer=True), (True, favour.ANOTHERS))
        self.assertEqual(self.casts(), [])
        self.assertTrue(self.favour.give("Sumo", 2)[1].startswith(favour.DONE))  # called by its name it does


if __name__ == "__main__":
    unittest.main()
