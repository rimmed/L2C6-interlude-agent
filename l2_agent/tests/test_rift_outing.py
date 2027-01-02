"""
Parties for the Dimensional Rift: who would like to go and has the price (``rift.wish``, ``rift.fragments``), how the agents
agree on it in the chat (``society.rift_outing``), and whole evenings of it in a game of nothing but chat (:mod:`rift_world`).

Run from ``l2_agent/``: ``python -m unittest tests.test_rift_outing``.
"""

import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from l2_agent.knowledge import Point
from l2_agent.market.stock import StockPolicy
from l2_agent.mind.directives import parse_command
from l2_agent.persona import MOTIVES, TRAITS, Mood, Persona
from l2_agent.rift.book import FRAGMENT, RiftBook
from l2_agent.rift.fragments import QUEST, FragmentStock
from l2_agent.rift.wish import RiftWish
from l2_agent.society.ads import GATHERS, AdReader
from l2_agent.society.outing import GATHERING, PLAYING
from l2_agent.society.party_finder import PartyFinder
from l2_agent.society.party_talk import ASK, OFFER, PartyTalk
from l2_agent.society.rift_outing import PLACE, WORDS
from l2_agent.testing.books import books_for_module

from tests.rift_world import TIER, RiftWorld

KNIGHT, CLERIC, WARRIOR, SPOILER = 4, 15, 1, 54
NINE = (KNIGHT, CLERIC, CLERIC, 7, 7, 1, 1, SPOILER, 11)


def setUpModule():
    books_for_module()


def session(level=33, fragments=0, adena=1_000_000, party=(), **more):
    char = SimpleNamespace(level=level, class_id=KNIGHT, max_hp=0, max_mp=0)
    members = {i: {"class_id": c, "level": level, "max_hp": 0, "max_mp": 0} for i, c in enumerate(party, 2)}
    return SimpleNamespace(char=char, adena=adena, quests={}, party=SimpleNamespace(members=members) if party else None,
                           knowledge=SimpleNamespace(item=lambda i: None), item_count=lambda i: fragments if i == FRAGMENT else 0, **more)


class FragmentTest(unittest.TestCase):
    def stock(self, wanted=True, **more):
        return FragmentStock(session(**more), RiftBook(), lambda: wanted)

    def test_who_wants_to_go_keeps_and_buys(self):
        self.assertEqual(self.stock(fragments=5).keeps(), {FRAGMENT: 54})
        count, most = self.stock(fragments=5).wants()[FRAGMENT]
        self.assertEqual(count, 13)
        self.assertGreater(most, 0)
        self.assertEqual(self.stock(fragments=18).wants(), {})
        self.assertEqual(self.stock(adena=100).wants(), {}, "no adena for it")
        self.assertEqual(self.stock(level=25).wants(), {}, "too young yet")
        self.assertEqual(self.stock(level=25, fragments=5).lacking(), 13, "it gathers for its first trip")

    def test_who_does_not_sells_them(self):
        stock = self.stock(wanted=False, fragments=30)
        self.assertEqual((stock.keeps(), stock.wants(), stock.pull()), ({FRAGMENT: 0}, {}, 0.0))

    def test_only_players_buy_them(self):
        """Without a price a merchant and a warehouse have nothing to do with them."""
        policy = StockPolicy({FRAGMENT: {"name": "Dimensional Fragment", "price": None}}.get)
        bag = [{"item_id": FRAGMENT, "object_id": 1, "count": 60}]
        self.assertEqual(policy.batches(bag), [], "junk for who knows nothing of the Rift")
        for keeps, left in ((0, [60]), (54, [6]), (90, [])):
            policy.tokens = lambda keeps=keeps: {FRAGMENT: keeps}
            found = policy.batches(bag)
            self.assertEqual([b.count for b in found], left)
            self.assertTrue(all(b.part for b in found))

    def test_the_quest_in_the_dungeon(self):
        sent, pages = [], iter(("list", "01", "02"))
        s = session(send=sent.append, quests_at=0.0, wait_until=lambda ready, _s: ready())
        s.knowledge.nearest_spawn = lambda npc, x, y: Point(*{31494: (500, 0, 0), 31495: (90000, 0, 0)}[npc]) if npc < 31496 else None
        followed = []

        class Talker:
            def choose(self, page, pattern):
                return {("list", "^Script$"): "quests", ("01", r"Q00634_\w+ 02\.htm$"): "take"}.get((page, pattern))

            def follow(self, link):
                followed.append(link)
                if link == "take":
                    s.quests[QUEST] = 1
                return next(pages)

        visits = []
        traveller = SimpleNamespace(visit=lambda npc, by_foot: visits.append(npc) or next(pages))
        self.assertTrue(FragmentStock(s, RiftBook(), lambda: True).take_quest(traveller, Talker(), Point(0, 0, 0)))
        self.assertEqual((visits, followed), ([31494], ["quests", "take"]))
        self.assertTrue(FragmentStock(s, RiftBook(), lambda: True).take_quest(traveller, Talker(), Point(0, 0, 0)))
        self.assertEqual(visits, [31494], "it has the quest already")


class WishTest(unittest.TestCase):
    def wish(self, s, likes=0.5, **mood):
        persona = Persona(dict.fromkeys(TRAITS, likes), dict.fromkeys(MOTIVES, likes))
        gate = SimpleNamespace(book=RiftBook(), open=lambda: True, inside=lambda: False, waits=lambda: False)
        w = RiftWish(s, persona, SimpleNamespace(**{"boredom": 0.0, "fatigue": 0.0, "tilt": 0.0, **mood}), gate)
        w.last_trip = -1e9
        return w

    def test_by_the_character_of_the_player(self):
        self.assertAlmostEqual(self.wish(session()).value(), 0.5)
        self.assertGreater(self.wish(session(), 0.7).value(), 0.7)
        self.assertLess(self.wish(session(), fatigue=0.9).value(), 0.3)
        self.assertEqual(self.wish(session(level=19)).value(), 0.0)

    def test_what_the_society_reads(self):
        out = self.wish(session(fragments=20)).status()
        self.assertEqual({k: out[k] for k in ("tier", "name", "need", "have", "levels", "open", "where")},
                         {"tier": 1, "name": "Recruit", "need": 18, "have": 20, "levels": [30, 36], "open": True, "where": ""})
        self.assertNotIn("strong", out)
        self.assertNotIn("tier", self.wish(session(level=37)).status(), "between two parts of it")
        self.assertTrue(self.wish(session(party=NINE[1:])).status()["strong"])
        self.assertFalse(self.wish(session(level=30, party=(1, 7))).status()["strong"])

    def test_a_trip_of_late_is_enough(self):
        s = session()
        w = self.wish(s)
        s.rift = SimpleNamespace(on=False, rooms=[1], since=w.clock(), tier=SimpleNamespace(number=1), phase="over", why="done", _began=5.0)
        self.assertEqual(w.status()["trip"], {"tier": 1, "phase": "over", "why": "done", "began": 5.0})
        self.assertLess(w.value(), 0.25)


def status(party=(), leader=None, **rift):
    return {"time": 100.0, "name": "Me", "class_id": WARRIOR, "level": 33, "party": list(party), "party_leader": leader, "directives": [],
            "places": [], "supplies": {"in_town": True},
            "rift": {"wish": 0.9, "have": 40, "open": True, "where": "", **TIER, **({"strong": True} if party else {}), **rift}}


def member(name, class_id=WARRIOR, leader=False):
    return {"name": name, "class_id": class_id, "level": 33, "leader": leader, "distance": 100}


class RiftOutingTest(unittest.TestCase):
    """One agent and the lines it hears."""

    PARTY = [member("Tank", KNIGHT), member("Heal", CLERIC), member("Ann"), member("Bob", SPOILER)]

    def setUp(self):
        persona = SimpleNamespace(**dict.fromkeys(("extraversion", "agreeableness", "risk", "openness", "teamplay", "status", "honesty", "social"), 0.9))
        self.finder = PartyFinder(persona, random.Random(4))
        self.rift, self.now = self.finder.rift, 100.0
        self.told()

    def told(self, **more):
        self.finder.told({**status(**more), "time": self.now}, "dps")

    def step(self, seconds=2.0, **more):
        self.now += seconds
        self.told(**more)
        return self.finder.step(self.now)

    def says(self, channel, name, text):
        self.finder.event({"kind": "chat", "channel": channel, "name": name, "text": text}, self.now)
        out, self.finder._out = self.finder._out, []
        return [o.text for o in out if hasattr(o, "text")]

    def leads(self, **more):
        self.rift._sets_out(self.now)
        self.finder.size = 5
        self.step(party=self.PARTY, leader="me", **more)
        self.finder.state, self.finder.trip = PLAYING, None

    def test_every_line_is_understood(self):
        words = {"place": PLACE, "name": "Recruit", "need": 18, "low": 30, "high": 36, "roles": "танк і хіл", "level": 33, "role": "дд", "have": 40}
        for line in WORDS["ad"]:
            ad = self.rift.reads("Ann", line.format(**words), AdReader().read("Ann", line.format(**words), 1.0), 1.0)
            self.assertEqual((ad.kind, ad.low, ad.high, ad.wanted, ad.goal), (GATHERS, 30, 36, {"tank", "healer"}, "rift:1"), line)
        talk = PartyTalk(random.Random(1))
        for line in WORDS["ask"]:
            move = talk.read(line.format(**words))
            self.assertEqual((move.kind, move.level, move.role), (ASK, 33, "dps"), line)
        self.assertTrue(all(talk.read(line.format(**words)).kind == OFFER for line in WORDS["offer"]))
        self.finder.outing = self.rift
        reads = self.rift.asks().reads
        for key, have, enough in (("has", 40, True), ("has_not", 5, False), ("goes_not", 0, False)):
            for line in WORDS[key]:
                self.assertIs(reads(line.format(**{**words, "have": have})), enough, line)
        for line in WORDS["question"]:
            self.assertIsNotNone(self.rift.answer("Ann", line.format(**words)), line)

    def test_who_has_the_price_goes_along(self):
        ad = "збираю паті в Dimensional Rift (Recruit) 30-36, треба дд"
        for more, goes in (({}, True), ({"have": 5}, False), ({"wish": 0.2}, False), ({"open": False}, False), ({"tier": 2, "levels": [38, 46]}, False)):
            self.setUp()
            self.told(**more)
            self.says("shout", "Ann", ad)
            said = [o.text for o in self.step(**more) if getattr(o, "to", "") == "Ann"]
            self.assertEqual(any("рифт" in line for line in said), goes, more)
        self.assertFalse(self.rift.goals)

    def test_the_answer_about_the_fragments(self):
        self.assertIn("40", self.says("whisper", "Ann", "маєш 18 фрагментів на рифт?")[0])
        self.assertIn("Ann", self.rift.goals)
        self.told(have=3)
        self.assertIn("3", self.says("whisper", "Kora", "маєш 18 фрагментів на рифт?")[0])
        self.assertNotIn("Kora", self.rift.goals)

    def test_the_leader_asks_for_them_and_shares_by_chance(self):
        self.rift._sets_out(self.now)
        self.assertIn("18", self.says("whisper", "Ann", "візьмеш у паті? 33 дд")[0])
        self.says("whisper", "Ann", "так, маю 20")
        invites = [c for _ in range(8) for c in self.step() if isinstance(c, dict) and c["kind"] == "invite"]
        self.assertEqual([(c["args"]["player"], c["args"]["distribution"]) for c in invites], [("Ann", 2)])
        self.says("whisper", "Kora", "візьмеш у паті? 33 хіл")
        self.assertTrue(self.says("whisper", "Kora", "ні, маю лише 4"))
        self.assertNotIn("Kora", self.finder.promised)

    def test_the_last_places_are_for_tank_and_healer(self):
        self.rift._sets_out(self.now)
        self.finder.size = 5
        self.assertTrue(self.rift.seat("dps"))
        self.finder.promised = {"Ann": 1.0, "Bob": 1.0}
        self.assertEqual([self.rift.seat(r) for r in ("dps", "spoiler", "healer", "tank")], [False, False, True, True])

    def test_nobody_is_taken_once_they_set_out(self):
        two = ("Ann", 33, "dps", "Zed", 33, "dps")
        self.leads()  # 2027-01-02: two came on the way, and the Rift let nobody in
        self.finder.size = 9
        self.assertFalse(self.rift.recruits())
        self.finder._asked_by_two(*two, self.now)
        self.finder._asked_by("Kora", 33, "dps", self.now)
        self.assertFalse(self.finder.promised)
        self.finder.promised = {"Kora": self.now}
        self.step(party=self.PARTY, leader="me")
        self.assertFalse(self.finder.promised)
        self.finder.state, self.finder._went, self.finder._asked_ready = GATHERING, False, 0.0
        self.assertTrue(self.rift.recruits())
        self.finder._asked_by_two(*two, self.now)
        self.assertEqual(set(self.finder.promised), {"Ann", "Zed"})

    AD = "збираю паті в Dimensional Rift (Recruit) 30-36, треба танк і хіл, вхід 18 фрагментів"

    def test_small_parties_that_wait_for_the_same_become_one(self):
        """2027-01-02: three parties of 3, 2 and 2 waited for a tank and a healer, each by itself."""
        three = [member("Ann"), member("Bob", SPOILER)]
        self.rift._sets_out(self.now)
        self.finder.size = 6
        self.step(party=three, leader="me")
        self.says("shout", "Kora", self.AD)
        out = [o for _ in range(80) for o in self.step(party=three, leader="me")]
        asks, = [o for o in out if getattr(o, "to", "") == "Kora"]
        self.assertEqual(PartyTalk.asks_for_both(asks.text), (33, "dps", "Ann", 33, "dps"))
        self.says("whisper", "Kora", "+, кидаю інвайт")
        self.assertTrue(self.finder.expects("Kora", self.now + 60.0))
        self.step(party=[], leader=None)
        self.step(party=[member("Kora", KNIGHT, True)], leader="Kora")
        self.assertIs(self.finder.outing, self.rift)

    def test_the_third_one_asks_for_itself(self):
        three = [member("Lead", leader=True), member("Ann")]
        self.rift._knows("Lead", self.now)
        self.step(party=three, leader="Lead")
        self.finder.event({"kind": "chat", "channel": "party", "name": "Lead", "text": "об'єднуємось з Kora, зараз прийде інвайт"}, self.now)
        asks, = [o for o in self.step(party=three, leader="Lead") if getattr(o, "to", "") == "Kora"]
        self.assertIn("фрагменти є", asks.text)
        self.step(party=[], leader=None)
        self.assertTrue(self.finder.expects("Kora", self.now))
        self.step(party=[member("Kora", KNIGHT, True)], leader="Kora")
        self.assertIs(self.finder.outing, self.rift)

    def test_who_gathers_takes_no_other_offer(self):
        self.rift._sets_out(self.now)
        said = self.says("whisper", "Ann", "го в паті? я 33 танк, збираю в Execution Ground")
        self.assertFalse(self.finder.expects("Ann", self.now), said)
        self.assertFalse(self.finder.should_accept(0.9, True))

    def test_a_healer_it_waits_for_leaves_a_hunt_sooner(self):
        two, five = self.PARTY[2:], self.PARTY
        for role, party, leader, minutes, goes in (("healer", two, "me", 11, True), ("healer", two, "me", 5, False), ("dps", two, "me", 40, False),
                                                   ("healer", five, "me", 40, False), ("dps", five, "Tank", 11, False), ("dps", five, "Tank", 40, True)):
            self.setUp()
            self.finder.told({**status(party=party, leader=leader), "time": self.now}, role)
            self.finder.life.since = self.now
            self.now += minutes * 60
            self.says("shout", "Kora", self.AD)
            left = False
            for _ in range(8):
                self.now += 100.0
                self.says("shout", "Kora", self.AD)
                if minutes < 10 and self.now - self.finder.life.since > 590:
                    break
                left = left or self.rift.tempts(self.now)
            self.assertEqual(left, goes, (role, leader, minutes))

    def test_a_spoiler_is_looked_for_but_not_waited_for(self):
        self.rift._sets_out(self.now)
        self.assertEqual(self.rift.wanted(self.now)[:3], ["healer", "tank", "spoiler"])
        self.assertNotIn("spoiler", self.rift.wanted(self.now + 1000.0))
        self.finder.size = 5
        self.step(party=[*self.PARTY[:3], member("Kai")], leader="me")
        self.assertTrue(self.rift.full(5, 0.0))

    def test_it_waits_for_who_is_missing(self):
        self.rift._sets_out(self.now)
        self.finder.size = 5
        self.step(party=[member("Tank", KNIGHT), *(member(n) for n in "ABC")], leader="me")
        self.assertFalse(self.rift.full(5, 5000.0), "no healer")
        self.step(party=self.PARTY, leader="me", strong=False)
        self.assertFalse(self.rift.full(5, 5000.0), "too weak")
        self.assertEqual(self.finder.size, 6, "one more would help")

    def test_the_way_the_trip_and_home(self):
        self.leads()
        way = [c for c in self.step(party=self.PARTY, leader="me") if isinstance(c, dict) and c["kind"] == "travel"]
        self.assertTrue(way[0]["args"]["rift"])
        parse_command(way[0])
        self.finder.event({"kind": "directive_done", "id": way[0]["id"], "note": "at"}, self.now)
        lead = [c for c in self.step(10.0, party=self.PARTY, leader="me", where="waiting") if isinstance(c, dict)]
        self.assertEqual([(c["kind"], c["args"]) for c in lead], [("lead", {"rift": 1, "healer": "Heal"})])
        parse_command(lead[0])
        over = {"party": self.PARTY, "leader": "me", "where": "waiting", "trip": {"tier": 1, "phase": "over", "why": "late", "began": 7.0}}
        self.step(**over)
        home = [c for c in self.step(**over) if isinstance(c, dict)]
        self.assertEqual([(c["kind"], c["args"]) for c in home], [("rift", {"step": "home"})])
        parse_command(home[0])
        self.finder.event({"kind": "directive_done", "id": home[0]["id"], "note": "at"}, self.now)
        bye = self.step(**{**over, "where": ""})
        self.assertEqual([c["kind"] for o in bye for c in getattr(o, "then", ())], ["leave_party"])

    def test_once_more_when_all_can_pay(self):
        for answers, again in ((("так, маю 20",) * 4, True), (("так, маю 20", "ні, маю лише 2"), False)):
            self.setUp()
            self.leads(where="waiting")
            over = {"party": self.PARTY, "leader": "me", "where": "waiting", "trip": {"tier": 1, "phase": "over", "why": "done", "began": 7.0}}
            self.rift.arrived_at = -1e9
            self.assertTrue(any("ще раз" in getattr(o, "text", "") for o in self.step(**over)))
            for m, text in zip(self.PARTY, answers):
                self.says("party", m["name"], text)
            out = self.step(**over)
            self.assertEqual(any(isinstance(c, dict) and c["kind"] == "lead" for c in out), again)
            self.assertEqual(self.rift.still(), again)

    def test_a_member_follows_the_word_of_its_leader(self):
        self.says("whisper", "Ann", "маєш 18 фрагментів на рифт?")
        party = {"party": [member("Ann", leader=True), member("Heal", CLERIC)], "leader": "Ann"}
        self.step(**party)
        self.assertIs(self.finder.outing, self.rift)
        self.assertEqual(self.finder.state, GATHERING)
        self.says("party", "Ann", "йдемо в Dimensional Rift")
        self.assertEqual((self.finder.trip.what, self.finder.trip.args["rift"]), ("travel", True))

    def test_without_the_flag_nothing_changes(self):
        plain = {k: v for k, v in status().items() if k != "rift"}
        self.finder.told({**plain, "time": self.now}, "dps")
        self.assertFalse(self.rift.begins(self.now))
        self.assertTrue(self.says("whisper", "Ann", "маєш 18 фрагментів на рифт?")[0] in WORDS["goes_not"])


class EveningTest(unittest.TestCase):
    """Thirty agents for two hours."""

    def test_parties_go_and_come_back(self):
        classes = (4, 15, 54, 1, 7, 11, 45, 15, 4, 1, 7, 35)
        people = [(f"P{chr(65 + i // 26)}ra{chr(97 + i % 26)}n", classes[i % 12], 30 + i % 7) for i in range(30)]
        fragments = {name: 40 if i % 5 else 5 for i, (name, _, _) in enumerate(people)}
        with tempfile.TemporaryDirectory() as folder:
            world = RiftWorld(Path(folder), people, 1, fragments)
            world.run(5400.0, step=4)
            self.assertTrue(world.done)
            for _, party in world.done:
                classes_of = Counter(world.people[n]["class_id"] for n in party)
                self.assertGreaterEqual(len(party), 5)
                self.assertTrue(classes_of[KNIGHT] and classes_of[CLERIC])
            self.assertTrue(all(have >= 0 for have in world.have.values()))


if __name__ == "__main__":
    unittest.main()
