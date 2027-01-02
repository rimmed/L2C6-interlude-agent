"""
Adena for a teleport: who lacks it and how much, who is asked, who gives, the gift itself.

Run from ``l2_agent/``: ``python -m unittest tests.test_fare_talk``.
"""

import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.knowledge import Area, Point
from l2_agent.mind import fares
from l2_agent.mind.directives import parse_command
from l2_agent.mind.fares import FareGift, FareNeed, town_named
from l2_agent.mind.port import append_line
from l2_agent.society.fare_talk import PLAIN, asks_fare, stands_in
from l2_agent.society.haggle import adena_text
from l2_agent.society.society import Society
from l2_agent.society.talker import BANK
from l2_agent.travel import Hop
from tests.test_haggle import FakeSession, FakeSocial

GATE = Point(43824, -47664, -800)
GOAL, OTHER = Point(147000, -56000, -2700), Point(80000, 53000, -1500)


class AskTest(unittest.TestCase):
    """Which lines ask for the fare."""

    def test_asks(self):
        for line, amount in (("не вистачає 9 400 на тп з Руни", 9400), ("дай 10к на тп плз", 10_000), ("підкинь адени на телепорт", PLAIN),
                             ("позич 5.5к адени на порт до Гірана", 5500), ("хто дасть 15 тис на тп?", 15_000),
                             ("Rika, скинь 8к на гк", 8000), ("nema adeny na tp, dai 5k", 5000), ("брак... не вистачає 700 на тп", 700)):
            self.assertEqual(asks_fare(line), amount, line)

    def test_no_asks(self):
        for line in ("є хто на тп? треба 62 лвл", "кому не вистачає на тп?", "дякую за 9к на тп", "WTB СС 9к", "го на гк, треба бафи",
                     "нема сое, чекайте біля гк", "треба на тп", "тп 5к коштує", "треба шотів 2к", "не вистачає мани", "привіт"):
            self.assertIsNone(asks_fare(line), line)

    def test_the_bank(self):
        """Every ask is read as one, with its sum and its town; no answer is: else two agents ask each other for ever."""
        for lack in (300, 9400, 12_000, 60_000):
            for key in ("fare_ask", "fare_ask_here"):
                for line in BANK[key]:
                    said = line.format(lack=adena_text(lack), town="Hunters Village")
                    self.assertEqual(asks_fare(said), lack, said)
                    self.assertEqual(stands_in(said), "Hunters Village" if key == "fare_ask" else "", said)
        for key, lines in BANK.items():
            for line in lines if not key.startswith("fare_ask") else ():
                self.assertIsNone(asks_fare(line), line)

    def test_where_it_stands(self):
        self.assertEqual(stands_in("дай 5к на тп до Гірана"), "")
        self.assertEqual(stands_in("я в Руні, дай 5к на тп в Гіран"), "Rune")
        self.assertEqual([town_named(t) for t in ("з Орена", "в Шутгарті", "Хейн", "Годдард")], ["Oren", "Schuttgart", "Heine", "Goddard"])


class TownTraveller:
    """One gatekeeper in Rune; the fee to each goal is given."""

    def __init__(self, s, fees):
        self.s, self.fees = s, fees
        self.here = Area("Rune", 15000, 100000, -88000, -25000)
        self.went, self.arrives, self.walked = [], True, []

    def _towns(self):
        return [(31320, GATE, [])]

    def in_a_town(self, x, y):
        return GATE.distance(x, y) < 5000

    def plan(self, goal, adena=None):
        fee = self.fees.get(goal)
        return None if fee is None or fee > (self.s.adena if adena is None else adena) else [Hop(31320, "there", fee, goal)]

    def reach(self, goal, arrive=0, interrupt=None):
        self.went.append(goal)
        if self.arrives:
            self.s.position = (goal.x, goal.y, goal.z)
            self.s.players = {7: (goal.x, goal.y)}
        return self.arrives

    def walk(self, goal, arrive=0):
        self.walked.append(goal)
        self.s.position = (goal.x, goal.y, goal.z)
        return True


class FareNeedTest(unittest.TestCase):
    """One who stands in Rune with 19 adena."""

    def setUp(self):
        self.s = SimpleNamespace(position=(43792, -48928, -800), adena=19, world=SimpleNamespace(dead=False))
        self.sent = False
        self.traveller = TownTraveller(self.s, {GOAL: 9400, OTHER: 30_000})
        self.need = FareNeed(self.s, self.traveller, lambda: self.sent)
        self.now = time.time()

    def test_what_it_lacks(self):
        self.assertIsNone(self.need.brief())
        self.need.refused(GOAL, self.now)
        self.assertEqual(self.need.brief(self.now), {"lack": 9400, "town": "Rune", "gate": [GATE.x, GATE.y, GATE.z]})
        self.s.adena = 9400  # it has sold something meanwhile
        self.assertIsNone(self.need.brief(self.now))

    def test_the_cheapest_but_the_partys_place_first(self):
        self.need.refused(OTHER, self.now)
        self.need.refused(GOAL, self.now)
        self.assertEqual(self.need.wish(self.now).goal, GOAL)
        self.sent = True
        self.need.refused(OTHER, self.now)
        self.assertEqual(self.need.wish(self.now).goal, OTHER)
        self.assertIsNone(self.need.wish(self.now + fares.WISH_S + 1))

    def test_no_need(self):
        self.need.refused(Point(1, 1, 1), self.now)  # no way at any price
        self.assertIsNone(self.need.brief(self.now))
        self.traveller.fees[OTHER] = 90_000
        self.need.refused(OTHER, self.now)
        self.assertIsNone(self.need.brief(self.now), "nobody asks for so much")
        self.need.refused(GOAL, self.now)
        self.s.world.dead = True
        self.assertIsNone(self.need.brief(self.now))
        self.s.world.dead, self.s.position = False, (0, 0, 0)
        self.assertIsNone(self.need.brief(self.now), "not in the town")


class FareGiftTest(unittest.TestCase):
    """The giver beside or far from Seliora."""

    def setUp(self):
        self.s = FakeSession(partner=[])
        self.s.adena, self.s.chat, self.s.world = 1_000_000, [], SimpleNamespace(dead=False)
        self.s.char.items[1]["count"] = 1_000_000
        self.s.journal = mock.Mock()
        self.s.distance = lambda x, y: ((x - self.s.position[0]) ** 2 + (y - self.s.position[1]) ** 2) ** 0.5
        self.social = FakeSocial(self.s)
        self.traveller = TownTraveller(self.s, {GATE: 5000, GOAL: 5000})
        self.said, self.promised = [], []
        self.character = SimpleNamespace(session=self.s, traveller=self.traveller, in_fight=False)
        self.gift = FareGift(self.character, lambda to, text: self.said.append((to, text)),
                             lambda to, n: self.promised.append((to, n)), random.Random(1))

    def give(self, amount=9400, **more):
        return self.gift.give(self.social, "Seliora", amount, **more)

    def test_beside(self):
        self.assertEqual(self.give(), (True, "given 9400"))
        self.assertEqual(self.promised, [("Seliora", 9400)])
        self.assertEqual(self.traveller.went, [])

    def test_no_more_than_its_share(self):
        self.assertEqual(self.give(50_001), (False, fares.DEAR))
        self.s.adena = 100_000
        self.assertEqual(self.give(), (False, fares.DEAR))
        self.assertEqual(self.promised, [])

    def test_far_and_cheap(self):
        self.s.players = {}
        self.assertEqual(self.give(town="Rune"), (True, "given 9400"))
        self.assertEqual(self.traveller.went, [GATE])

    def test_far_and_dear(self):
        self.s.players, self.traveller.fees = {}, {GATE: 25_000}  # there and back: more than its share
        self.assertEqual(self.give(town="Rune"), (False, fares.DEAR))
        self.assertEqual(self.give(town=""), (False, fares.FAR))
        self.assertEqual(self.give(where=(0, 90_000, 0)), (False, fares.FAR), "a member in the wilds")
        self.assertEqual((self.promised, self.traveller.went), ([], []))

    def test_the_trade_is_cancelled(self):
        self.s.partner_ok = False
        with mock.patch("l2_agent.market.deal.WINDOW_S", 0.3), mock.patch.object(fares, "HOLDS_OUT_S", 0.3):
            ok, note = self.give()
        self.assertFalse(ok)
        self.assertTrue(note.startswith(fares.REFUSED), note)

    def test_called_off(self):
        self.s.chat.append({"name": "Seliora", "channel": "whisper", "own": False, "time": time.time(), "text": "відбій, вже маю, дяк"})
        self.assertEqual(self.give(), (False, fares.CALLED_OFF))
        self.assertEqual(self.social.finished, [])

    def test_in_a_fight(self):
        self.character.in_fight = True
        self.assertEqual(self.give(), (False, fares.FIGHT))


class SocietyFareTest(unittest.TestCase):
    """A party of three agents and a player, one of them in Rune with 19 adena; a fourth agent of its clan."""

    AGENTS = ("a1", "RedBlade"), ("a2", "Rika"), ("a3", "Nenebo"), ("a4", "Boka")
    NEED = {"lack": 9400, "town": "Rune", "gate": [GATE.x, GATE.y, GATE.z]}

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.mind, self.now, self.n = self.root / "mind", time.time(), 0
        names = [n for _, n in self.AGENTS[:3]] + ["Sumo"]
        for account, name in self.AGENTS:
            (self.mind / account).mkdir(parents=True)
            (self.mind / account / "events.jsonl").write_text("")
            party = [{"name": n, "distance": 300, "in_town": True} for n in names if n != name] if name in names else []
            self.status(account, name=name, class_id=4, level=60, mp=[700, 700], hp=[900, 900], adena=1_000_000, party=party,
                        players=[{"name": "Sumo", "distance": 300}], clan={"name": "FrostBlades"})
        self.start()

    def start(self, **more):
        self.society = Society([a for a, _ in self.AGENTS], rng=random.Random(3), root=self.mind,
                               social_dir=self.root / "social", persona_dir=self.root / "persona", **more)
        self.society.fares.likes_to = lambda *a: 1.0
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

    def chat(self, text, channel="party", name="RedBlade", to=("a2", "a3")):
        for account in to:
            self.event(account, "chat", channel=channel, name=name, text=text, own=False)

    def run_for(self, seconds):
        for _ in range(int(seconds * 2)):
            self.now += 0.5
            self.society.step(self.now)

    def sent(self, account, kind=None):
        path = self.mind / account / "commands.jsonl"
        out = [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        for command in out:
            parse_command(command)
        return [c for c in out if kind is None or c["kind"] == kind]

    def said(self, account):
        return [c["args"] for c in self.sent(account, "say")]

    def asks(self, account="a1"):
        return [a for a in self.said(account) if asks_fare(a["text"]) is not None]

    def befriend(self, account, *names):
        link = next(x for x in self.society.links if x.account == account)
        for name in names:
            link.state.relations.state.person(name).attitude = 0.5

    # -- the asker

    def test_nobody_answers(self):
        """Its party, two friends, the clan, then it is quiet for hours."""
        self.befriend("a1", "Olga", "Petro", "Ivan")
        self.status("a1", needs_fare=self.NEED)
        self.run_for(1200)
        asks = self.asks()
        self.assertEqual([a["channel"] for a in asks], ["party", "whisper", "whisper", "clan"])
        self.assertEqual(len({a.get("to") for a in asks[1:3]}), 2)
        self.assertEqual([asks_fare(a["text"]) for a in asks], [9400] * 4)
        self.assertEqual(self.sent("a1", "go_to")[0]["args"], {"x": GATE.x, "y": GATE.y, "z": GATE.z})
        self.assertEqual(self.sent("a1", "take_break"), [], "who plays in a party goes by its word")

    def test_it_asks_again_hours_later(self):
        self.status("a1", needs_fare=self.NEED, party=[])
        self.run_for(300)
        self.assertEqual([a["channel"] for a in self.asks()], ["clan"])
        self.assertTrue(self.sent("a1", "take_break"))
        self.now += 2 * 3600
        self.run_for(200)
        self.assertEqual(len(self.asks()), 1)
        self.now += 2 * 3600
        self.run_for(200)
        self.assertEqual(len(self.asks()), 2)

    def test_it_got_adena_meanwhile(self):
        """Before the first line: not a word. With a promise: it is called off."""
        self.status("a1", needs_fare=self.NEED)
        self.run_for(10)
        self.status("a1", needs_fare=None)
        self.run_for(200)
        self.assertEqual(self.said("a1"), [])
        self.status("a1", needs_fare=self.NEED)
        self.run_for(65)
        self.assertEqual(len(self.asks()), 1)
        self.chat("зараз принесу", name="Sumo", to=("a1",))
        self.run_for(200)
        self.assertEqual(len(self.asks()), 1, "it waits for who has promised")
        self.status("a1", needs_fare=None)
        self.run_for(60)
        off = self.said("a1")[-1]
        self.assertEqual((off["channel"], off["to"]), ("whisper", "Sumo"))
        self.assertIn("відбій", off["text"].lower())

    def test_two_promise(self):
        self.status("a1", needs_fare=self.NEED)
        self.run_for(65)
        self.chat("ок, зараз підкину", name="Rika", to=("a1",))
        self.chat("несу", name="Sumo", to=("a1",))
        self.run_for(10)
        (off,) = [a for a in self.said("a1") if "відбій" in a["text"].lower()]
        self.assertEqual(off["to"], "Sumo")

    def test_the_gift_comes(self):
        """A player's, too: a word of thanks, a better attitude, nobody is asked any more."""
        self.status("a1", needs_fare=self.NEED)
        self.run_for(65)
        self.chat("ок, зараз підкину", name="Sumo", to=("a1",))
        self.run_for(20)
        self.event("a1", "trade_done", done=True, player="Sumo", gift=True)
        self.status("a1", needs_fare=None)
        self.run_for(300)
        thanks = [a for a in self.said("a1") if a.get("to") == "Sumo"]
        self.assertEqual(len(thanks), 1)
        self.assertNotIn("відбій", thanks[0]["text"])
        self.assertEqual(len(self.asks()), 1)
        self.assertAlmostEqual(self.society.links[0].state.relations.attitude("Sumo"), 0.15)

    def test_the_promise_is_not_kept(self):
        self.status("a1", needs_fare=self.NEED)
        self.run_for(65)
        self.chat("ок, зараз підкину", name="Rika", to=("a1",))
        self.run_for(300)
        self.chat("сорі, не вийшло", name="Rika", to=("a1",))
        self.assertEqual(len(self.asks()), 1)
        self.run_for(700)
        self.assertGreater(len(self.asks()), 1)

    # -- the giver

    ASK = "не вистачає 9.4к на тп, я в Rune біля гк, підкиньте хто може"

    def test_one_of_two_brings_it(self):
        """The one who is first says so, the other lets it be."""
        self.chat(self.ASK)
        self.run_for(0.5)
        for gift, wait in zip(self.society.fares.gifts, (5, 20), strict=True):
            gift.due = self.now + wait
        for _ in range(60):
            self.run_for(0.5)
            for me, other, name in (("a2", "a3", "Rika"), ("a3", "a2", "Nenebo")):
                if self.sent(me, "give_fare") and not getattr(self, "told", False):
                    self.told = True
                    self.event(me, "fare_promised", player="RedBlade", amount=9400)
                    self.run_for(5)
                    self.chat(self.said(me)[-1]["text"], name=name, to=(other,))
        gifts = [c for a in ("a2", "a3") for c in self.sent(a, "give_fare")]
        self.assertEqual(len(gifts), 1)
        self.assertEqual(gifts[0]["args"], {"player": "RedBlade", "amount": 9400, "town": "Rune"})
        self.assertEqual(self.sent("a4"), [])

    def test_a_players_ask(self):
        self.chat("Rika, дай 10к на тп плз", channel="all", name="Sumo", to=("a2", "a3", "a4"))
        self.run_for(60)
        (command,) = self.sent("a2", "give_fare")
        self.assertEqual(command["args"], {"player": "Sumo", "amount": 10_000})
        self.assertEqual(self.sent("a3") + self.sent("a4"), [])
        self.event("a2", "directive_done", what="give_fare", note="given 10000", id=command["id"])
        self.run_for(5)
        self.chat("дай ще 10к на тп", channel="whisper", name="Sumo", to=("a2",))
        self.run_for(60)
        self.assertEqual(len(self.sent("a2", "give_fare")), 1, "once in some hours")
        self.assertEqual(len(self.said("a2")), 1)
        self.now += 6 * 3600 + 10
        self.status("a2", time=self.now)
        self.chat("дай 10к на тп", channel="whisper", name="Sumo", to=("a2",))
        self.run_for(60)
        self.assertEqual(len(self.sent("a2", "give_fare")), 2)

    def test_it_has_too_little(self):
        for account in ("a2", "a3"):
            self.status(account, adena=100_000)
        self.chat(self.ASK)
        self.run_for(60)
        self.assertEqual(self.sent("a2") + self.sent("a3"), [], "an ask to all: silence")
        self.chat("дай 10к на тп", channel="whisper", name="Sumo", to=("a2",))
        self.run_for(60)
        self.assertEqual((len(self.said("a2")), self.sent("a2", "give_fare")), (1, []))

    def test_who_does_not_go(self):
        """Far away: the leader stays with its party; nobody goes to one in the wilds."""
        far = [{"name": "RedBlade", "distance": 90_000, "in_town": False}]
        self.status("a2", party=far, party_leader="me", players=[])
        self.status("a3", party=far, party_leader="Rika", players=[])
        self.chat("не вистачає 9.4к на тп, підкиньте")
        self.run_for(60)
        self.assertEqual(self.sent("a2") + self.sent("a3"), [])
        self.now += 3600
        self.chat(self.ASK)
        self.run_for(60)
        self.assertEqual((self.sent("a2"), len(self.sent("a3", "give_fare"))), ([], 1))

    def test_it_waits_for_the_end_of_the_fight(self):
        self.status("a2", play="fight", target={"name": "Ol Mahum", "attackable": True}, step=["fight"])
        with mock.patch.object(type(self.society.fares), "busy", staticmethod(lambda link: "fare_busy" if self.fights else "")):
            self.fights = True
            self.chat(self.ASK, to=("a2",))
            self.run_for(60)
            self.assertEqual(self.sent("a2"), [])
            self.fights = False
            self.run_for(2)
            self.assertEqual(len(self.sent("a2", "give_fare")), 1)

    def test_it_fails(self):
        """Who has promised says so."""
        self.chat(self.ASK, to=("a2",))
        self.run_for(60)
        (command,) = self.sent("a2", "give_fare")
        self.event("a2", "fare_promised", player="RedBlade", amount=9400)
        self.run_for(10)
        self.event("a2", "directive_failed", what="give_fare", note="not taken, time over", id=command["id"])
        self.run_for(10)
        self.assertEqual(len(self.said("a2")), 2)


if __name__ == "__main__":
    unittest.main()
