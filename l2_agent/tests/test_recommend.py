"""
Recommendations (the blue name): who has earned one, when it is given, what is said to one who asks, and the giving itself.

Run from ``l2_agent/``: ``python -m unittest tests.test_recommend``.
"""

import json
import random
import struct
import tempfile
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.mind import recommend as hands
from l2_agent.mind.directives import parse_command
from l2_agent.mind.events import EventFeed
from l2_agent.mind.port import append_line
from l2_agent.mind.recommend import Evaluation, HelpWatch
from l2_agent.session import RESURRECTION_ASKED
from l2_agent.society.memory import Person
from l2_agent.society.recommend import DAY_S, RecWish, credit, owes
from l2_agent.society.router import asks_recommend
from l2_agent.society.society import Society
from l2_agent.society.talker import BANK
from l2_agent.testing.recs_sim import simulate
from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.packets import SystemMessageId as M
from tests.test_market import char_info

CLERIC, KNIGHT, WARRIOR = 15, 4, 1


def system_message(msg_id, *params) -> bytes:
    body = bytes([G.SYSTEM_MESSAGE]) + struct.pack("<ii", msg_id, len(params))
    for p in params:
        body += struct.pack("<ii", 1, p) if isinstance(p, int) else struct.pack("<i", 12) + (p + "\0").encode("utf-16-le")
    return body


class AskTest(unittest.TestCase):
    """What is taken for an ask."""

    def test_asks(self):
        for line in ("рекніть плз", "рекни мене", "дай рек", "кинь рек плз", "Rika рек плз", "recommend me pls", "хто рекне?",
                     "можеш рекнути", "дайте рекомендацію будь ласка", "rec pls", "реків не даси?"):
            self.assertEqual(asks_recommend(line), "ask", line)
        for line in ("рек за рек?", "rec for rec", "Rika, рек на рек"):
            self.assertEqual(asks_recommend(line), "exchange", line)

    def test_no_asks(self):
        for line in ("дяк за рек", "кинув тобі рек", "рекомендую цей спот", "рецепт є?", "дай рецепт", "рекорд!", "нема реків",
                     "WTS recipe", "треба реген", "хто рекомендує спот?", "привіт"):
            self.assertEqual(asks_recommend(line), "", line)

    def test_the_answers_are_no_asks(self):
        for key, lines in BANK.items():
            for line in lines if key.startswith("rec_") else ():
                self.assertEqual(asks_recommend(line), "", line)


class WishTest(unittest.TestCase):
    """The worked examples of the plan, without the mood."""

    def wish(self, *deeds, attitude=0.0, kind=0.5, now=0.0, **more):
        p = Person()
        for name, extra in deeds:
            credit(p, name, 0.0, extra)
        return RecWish(owes(p, now), attitude, kind, **more)

    def test_examples(self):
        healer = self.wish(("party", 0.15), attitude=0.4, kind=0.6)
        self.assertAlmostEqual(healer.score(), 0.51)
        self.assertTrue(healer.wants())
        self.assertFalse(self.wish(("party", 0.0), attitude=0.05).wants())
        self.assertTrue(self.wish(("raised", 0.0)).wants())
        self.assertFalse(self.wish().wants(0.10))
        self.assertTrue(self.wish(attitude=0.5, kind=0.8).wants(0.35))

    def test_refusals(self):
        raised = ("raised", 0.0)
        self.assertEqual(self.wish(raised, attitude=-0.4).refusal(), "dislikes")
        self.assertEqual(self.wish(raised, level=9).refusal(), hands.YOUNG)
        self.assertEqual(self.wish(raised, left=0).refusal(), hands.NONE_LEFT)
        self.assertEqual(self.wish(raised, since=3600.0).refusal(), hands.ALREADY)
        self.assertFalse(self.wish(raised, left=1).wants(), "the last one is kept")

    def test_gratitude_fades_and_does_not_pile_up(self):
        p = Person()
        for _ in range(9):
            credit(p, "deal", 0.0)
        self.assertAlmostEqual(owes(p, 0.0), 0.10)
        credit(p, "raised", 0.0)
        self.assertAlmostEqual(owes(p, DAY_S), 0.35)

    def test_about_one_a_day(self):
        """A guess at how often things happen goes in, so the bounds are wide."""
        out = simulate(players=80, days=8)
        self.assertTrue(0.5 < out["a day"] < 2.0, out)


class SocietyRecTest(unittest.TestCase):
    """Two agents of the society beside a stranger."""

    AGENTS = (("a1", "Rika", CLERIC), ("a2", "Nenebo", KNIGHT))

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.mind, self.now, self.n = root / "mind", time.time(), 0
        for account, name, cls in self.AGENTS:
            (self.mind / account).mkdir(parents=True)
            (self.mind / account / "events.jsonl").write_text("")
            self.status(account, name=name, class_id=cls, level=30, mp=[700, 700], hp=[900, 900], party=[],
                        recs={"left": 6, "have": 0}, players=[{"name": "Sumo", "distance": 300}])
        self.society = Society([a for a, _, _ in self.AGENTS], rng=random.Random(3), root=self.mind,
                               social_dir=root / "social", persona_dir=root / "persona", recs=True)
        self.society.step(now=self.now)
        for link in self.society.links:
            link.talker.persona.traits.update(extraversion=0.9, conscientiousness=0.9, agreeableness=0.5, honesty=0.5)
        self.rika = self.society.links[0]

    def tearDown(self):
        self.dir.cleanup()

    def status(self, account, **new):
        path = self.mind / account / "status.json"
        old = json.loads(path.read_text()) if path.exists() else {}
        path.write_text(json.dumps({**old, "time": self.now + 1e6, **new}))

    def event(self, account, kind, **data):
        self.n += 1
        append_line(self.mind / account / "events.jsonl", {"id": self.n, "time": self.now, "kind": kind, **data})

    def chat(self, text, channel="whisper", name="Sumo", to=("a1",)):
        for account in to:
            self.event(account, "chat", channel=channel, name=name, text=text, own=False)

    def run_for(self, seconds, every=0.5):
        for _ in range(int(seconds / every)):
            self.now += every
            self.society.step(self.now)

    def sent(self, account="a1", kind=None):
        path = self.mind / account / "commands.jsonl"
        out = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [c for c in out if kind is None or c["kind"] == kind]

    def recs(self, account="a1"):
        return self.sent(account, "recommend")

    def done(self, command, note="recommended", kind="directive_done", account="a1"):
        self.event(account, kind, what="recommend", note=note, **{"id": command["id"]})

    def deed(self, how="raised"):
        self.rika.talker.rng.seed(1)
        with mock.patch.object(RecWish, "remembers", return_value=True), mock.patch("l2_agent.society.recommend.MOOD", 0.0):
            self.event("a1", "helped", name="Sumo", how=how)
            self.run_for(0.5)

    def said(self, key, account="a1"):
        line = self.sent(account, "say")[-1]["args"]["text"].lower()
        return any(x[:4].lower() in line for x in BANK[key])

    def test_a_raise_is_thanked_after_the_fight(self):
        self.status("a1", play="fight")
        self.deed()
        self.run_for(30)
        self.assertEqual(self.recs(), [], "not in the fight")
        self.status("a1", play="")
        self.run_for(20)
        (command,) = self.recs()
        self.assertEqual(command["args"], {"player": "Sumo", "reason": "raised"})
        parse_command(command)
        self.done(command)
        self.run_for(5)
        person = self.rika.state.people["Sumo"]
        self.assertEqual((person.merits, person.gave_rec > 0), ([], True))
        self.assertGreater(person.attitude, 0)
        self.deed()
        self.run_for(30)
        self.assertEqual(len(self.recs()), 1, "once a day")

    def test_one_who_left_is_waited_for(self):
        self.deed()
        self.status("a1", players=[])
        self.run_for(60)
        self.assertEqual(self.recs(), [])
        self.event("a1", "player_near", name="Sumo")
        self.run_for(25)
        self.assertEqual(len(self.recs()), 1)
        self.done(self.recs()[0], "away", "directive_failed")
        self.run_for(25)
        self.assertEqual(len(self.recs()), 1, "gone again")

    def test_a_bad_moment_for_the_party(self):
        self.status("a1", party=[{"name": "Kaya", "class_id": WARRIOR, "hp": 10, "distance": 100}])
        self.deed()
        self.run_for(30)
        self.assertEqual(self.recs(), [])

    def test_a_cheat_gets_nothing(self):
        self.rika.state.relations.note("Sumo", "cheated_me")
        self.rika.state.relations.attitude("Sumo")
        self.deed("buffed")
        self.chat("рекни плз")
        self.run_for(20)
        self.assertEqual(self.recs(), [])
        self.assertTrue(self.said("refuse_angry"))

    def test_the_healer_of_a_long_party_at_its_end(self):
        mate = {"name": "Kaya", "class_id": CLERIC, "hp": 100, "distance": 100}
        self.rika.state.person("Kaya").attitude = 0.9
        self.status("a1", party=[mate, {"name": "Boro", "class_id": WARRIOR, "hp": 100, "distance": 100}])
        with mock.patch.object(RecWish, "remembers", return_value=True), \
                mock.patch("l2_agent.society.recommend.IN_PARTY_S", (9000.0, 9000.0)):
            self.run_for(1700, 50)
            self.assertNotIn("Kaya", [t.player for t in self.society.recs.thoughts])
            self.run_for(200, 50)
        self.assertEqual([t.player for t in self.society.recs.thoughts], ["Kaya"], "the warrior is not known enough")
        self.assertEqual(self.recs(), [])
        self.chat("всім бб", "party", "Kaya")
        self.run_for(15)
        self.assertEqual(self.recs()[0]["args"], {"player": "Kaya", "reason": "party"})

    def test_a_raid_boss_together(self):
        self.rika.state.person("Kaya").attitude = 0.9
        party = [{"name": "Kaya", "class_id": WARRIOR, "hp": 100, "distance": 100}]
        with mock.patch.object(RecWish, "remembers", return_value=True):
            self.status("a1", party=party, raid={"boss": 1, "phase": "over", "why": "beaten", "began": 5.0})
            self.run_for(5)
            self.assertEqual(self.rika.state.people["Kaya"].merits, [])
            self.status("a1", raid={"boss": 1, "phase": "over", "why": "killed", "began": 9.0})
            self.run_for(5)
        self.assertEqual([m["kind"] for m in self.rika.state.people["Kaya"].merits], ["raid"])

    def test_a_gift_and_an_own_character(self):
        self.status("a1", companions=[{"name": "MyBuffer"}])
        self.event("a1", "trade_done", done=True, gift=True, player="Sumo")
        self.event("a1", "trade_done", done=True, gift=True, player="MyBuffer")
        self.event("a1", "trade_done", done=True, gift=False, player="Boro")
        self.run_for(1)
        people = self.rika.state.people
        self.assertEqual([m["kind"] for m in people["Sumo"].merits], ["gift"])
        self.assertNotIn("MyBuffer", people)
        self.assertNotIn("Boro", people)

    def test_a_stranger_who_asks_is_refused_once(self):
        self.chat("рекни плз")
        self.run_for(20)
        self.assertEqual(self.recs(), [])
        self.assertTrue(self.said("rec_no"), self.sent())
        before = len(self.sent())
        self.chat("ну рекни плз")
        self.run_for(20)
        self.assertEqual(len(self.sent()), before, "begging is not answered")

    def test_an_ask_to_all_of_strangers_is_passed_over(self):
        self.chat("рекніть плз", "all", to=("a1", "a2"))
        self.run_for(20)
        self.assertEqual(self.sent("a1") + self.sent("a2"), [])

    def test_a_friend_who_asks(self):
        self.rika.state.person("Sumo").attitude = 0.9
        self.chat("Rika рекни плз", "all", to=("a1", "a2"))
        self.run_for(15)
        (command,) = self.recs()
        self.assertEqual(self.sent("a2"), [])
        self.done(command, "none_left", "directive_failed")
        self.run_for(10)
        self.assertTrue(self.said("rec_none"), self.sent())
        self.assertEqual(len(self.recs()), 1)

    def test_none_left(self):
        self.status("a1", recs={"left": 0, "have": 0})
        self.rika.state.person("Sumo").attitude = 0.9
        self.chat("рекни плз")
        self.run_for(15)
        self.assertEqual(self.recs(), [])
        self.assertTrue(self.said("rec_none"), self.sent())

    def exchange(self, honesty):
        self.rika.talker.persona.traits.update(agreeableness=0.95, honesty=honesty)
        self.chat("рек за рек?")
        self.run_for(10)
        self.assertEqual(self.recs(), [])
        self.assertTrue(self.said("rec_exchange"), self.sent())
        self.event("a1", "recommended", name="Sumo")
        self.run_for(20)
        return self.recs()

    def test_an_exchange_is_kept_by_the_honest(self):
        (command,) = self.exchange(0.6)
        self.assertEqual(command["args"]["reason"], "rec for rec")

    def test_an_exchange_is_not_kept_by_the_dishonest(self):
        self.assertEqual(self.exchange(0.0), [])

    def test_off_by_default(self):
        self.society.recs = None
        self.event("a1", "helped", name="Sumo", how="raised")
        self.chat("рекни плз")
        self.run_for(30)
        self.assertEqual(self.recs(), [])

    def test_the_memory_keeps_it(self):
        self.deed("gift")
        self.rika.state.save()
        kept = self.rika.state.record.load()["people"]["Sumo"]
        self.assertEqual(Person(**kept).merits[0]["kind"], "gift")


class FakeSession:
    """The session as far as a recommendation needs it: the server answers at once."""

    ME, SUMO, MATE = 1, 2, 3

    def __init__(self):
        self.char = SimpleNamespace(object_id=self.ME, level=30, recom_left=6, recom_have=2)
        self.world = SimpleNamespace(dead=False, target_id=0)
        self.players = {self.SUMO: (10, 0), self.MATE: (20, 0)}
        self.player_info = {self.SUMO: {"name": "Sumo"}, self.MATE: {"name": "Kaya"}}
        self.party = SimpleNamespace(members={self.MATE: {"name": "Kaya"}})
        self.trade, self.confirm, self.craft_jobs, self.own_windows = None, None, deque(), set()
        self.listeners, self.sent, self.written, self.position = [], [], [], (0, 0, 0)
        self.journal = SimpleNamespace(write=self.written.append)
        self.reply = system_message(M.YOU_RECOMMENDED, "Sumo", 5)

    def tell(self, body, now=100.0):
        for listener in self.listeners:
            listener(body, now)

    def send(self, packet):
        self.sent.append(packet)
        if packet[2] == 0xB9 and self.reply:
            self.tell(self.reply)

    def wait_until(self, predicate, timeout, step=0.1):
        return bool(predicate())


class EvaluationTest(unittest.TestCase):
    """Giving one."""

    def setUp(self):
        self.s = FakeSession()
        self.character = SimpleNamespace(session=self.s, in_fight=False)
        self.evaluation = Evaluation(self.character)

    def test_it_aims_first(self):
        self.assertEqual(self.evaluation.give("Sumo", 2, "raised"), (True, hands.DONE))
        self.assertEqual([p[2] for p in self.s.sent], [packets.GameClientPacket.ACTION, 0xB9])
        self.assertEqual(self.s.sent[1], b"\x07\x00\xb9\x02\x00\x00\x00")
        self.assertEqual(self.s.written, [{"kind": "recommend", "status": "ok", "player": "Sumo", "reason": "raised"}])

    def test_the_server_refuses(self):
        for msg, note in hands.REFUSALS.items():
            self.s.reply = system_message(msg)
            self.assertEqual(self.evaluation.give("Sumo", 2), (False, note))
        self.s.reply = None
        self.assertEqual(self.evaluation.give("Sumo", 2), (False, hands.SILENT))

    def test_not_now_or_never(self):
        s = self.s
        for change, note in ((lambda: setattr(self.character, "in_fight", True), hands.FIGHT),
                             (lambda: setattr(s.world, "dead", True), hands.FIGHT),
                             (lambda: setattr(s, "trade", object()), hands.BUSY), (lambda: s.players.clear(), hands.AWAY),
                             (lambda: s.player_info[2].update(karma=9), hands.FLAGGED),
                             (lambda: s.player_info[2].update(rec_have=255), hands.IS_FULL),
                             (lambda: setattr(s.char, "recom_left", 0), hands.NONE_LEFT),
                             (lambda: setattr(s.char, "level", 9), hands.YOUNG), (lambda: s.own_windows.add("sumo"), hands.OWN)):
            self.setUp()
            s = self.s
            change()
            self.assertEqual(self.evaluation.give("Sumo", 2), (False, note))
            self.assertEqual(s.sent, [])

    def test_the_target_without_an_answer_to_the_click(self):
        self.s.world.target_id = 2
        self.evaluation.give("Sumo", 2)
        self.assertEqual(len(self.s.sent), 1)


class HelpWatchTest(unittest.TestCase):
    """Who has done something for the character."""

    def setUp(self):
        self.s, self.told = FakeSession(), []
        HelpWatch(self.s, lambda kind, **data: self.told.append((kind, data)))

    def cast(self, caster, skill, target=1, now=100.0):
        self.s.tell(bytes([G.MAGIC_SKILL_USE]) + struct.pack("<iiiiii", caster, target, skill, 1, 0, 0), now)

    def test_buffs_and_heals_of_strangers(self):
        for skill in (1068, 1040, 1011, 1204):
            self.cast(2, skill)
            self.cast(3, skill)  # of the party: its job
            self.cast(2, skill, target=3)
            self.cast(1, skill)
        self.assertEqual(self.told, [("helped", {"name": "Sumo", "how": h}) for h in ("buffed", "healed")])
        self.cast(2, 1068, now=100.0 + 2 * hands.ONE_HELP_S)
        self.assertEqual(len(self.told), 3)

    def raised_by(self, name, after=3.0):
        self.s.world.dead = True
        self.s.confirm = {"message_id": RESURRECTION_ASKED, "requester": 0, "name": name, "received": 100.0}
        self.s.tell(bytes([G.CONFIRM_DLG]) + bytes(20), 100.0)
        self.s.tell(bytes([G.REVIVE]) + struct.pack("<i", 1), 100.0 + after)

    def test_a_raise(self):
        self.raised_by("Kaya")
        self.assertEqual(self.told, [])
        self.raised_by("Sumo", 60.0)  # it went to the village itself
        self.assertEqual(self.told, [])
        self.raised_by("Sumo")
        self.assertEqual(self.told, [("helped", {"name": "Sumo", "how": "raised"})])

    def test_a_craft_and_a_recommendation(self):
        self.s.craft_jobs.append({"side": "by", "with": "Borvik", "count": 1})
        self.s.tell(system_message(1146))
        self.s.tell(system_message(1146))
        self.s.tell(system_message(M.RECOMMENDED_BY, "Sumo"))
        self.assertEqual(self.told, [("helped", {"name": "Borvik", "how": "crafted"}), ("recommended", {"name": "Sumo"})])


class PacketTest(unittest.TestCase):
    """CharInfo with what stands behind the private store."""

    def test_how_many_another_has(self):
        body = char_info(karma=5)
        self.assertEqual(packets.parse_char_info_store(body)["rec_have"], 0)
        # store, two cubics, room, effects, left, have
        cut = body.rindex(struct.pack("<i", 54) + struct.pack("<ii", 500, 500)) - 10
        body = body[:cut] + struct.pack("<HHHBiBH", 2, 7, 8, 0, 0, 3, 213) + body[cut + 10:]
        self.assertEqual(packets.parse_char_info_store(body)["rec_have"], 213)


class GiftTest(unittest.TestCase):
    """A trade window with one side empty."""

    def feed(self, own, other):
        s = mock.MagicMock()
        s.chat, s.listeners, s.party, s.party_invite, s.trade_request, s.trade_result = [], [], None, None, None, None
        s.player_info = {2: {"name": "Sumo"}}
        feed = EventFeed(s)
        for name in ("_self", "_party_state", "_clan_state", "_players", "_supplies"):
            setattr(feed, name, lambda now: None)
        s.trade = SimpleNamespace(partner_id=2, own=own, other=other, own_ok=True, other_ok=True)
        feed.poll(1e10)
        s.trade, s.trade_result = None, (1, 1e10 + 1)
        feed.poll(1e10 + 1)
        return next(e.data for e in feed.take() if e.kind == "trade_done")

    def test_something_for_nothing(self):
        thing = [{"item_id": 57, "count": 5}]
        self.assertEqual(self.feed([], thing), {"done": True, "player": "Sumo", "gift": True})
        self.assertFalse(self.feed(thing, thing)["gift"])


if __name__ == "__main__":
    unittest.main()
