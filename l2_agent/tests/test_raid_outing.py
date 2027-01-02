"""
How agents agree on a raid boss in the chat: the lines they write and read, who goes along, who goes to see whether the boss
is there, and how the party ends. In a game of nothing but chat (:mod:`raid_world`).

Run from ``l2_agent/``: ``python -m unittest tests.test_raid_outing``.
"""

import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.society.ads import GATHERS, AdReader
from l2_agent.society.outing import GATHERING, PLAYING
from l2_agent.society.party_finder import PartyFinder
from l2_agent.society.party_talk import ASK, OFFER, PartyTalk
from l2_agent.society.raid_outing import Look, Trip
from l2_agent.society.raid_share import RaidShare
from l2_agent.society.raid_talk import ALIVE, GONE, KILLED, TAKEN, WORDS, RaidTalk
from l2_agent.testing.books import books_for_module

from tests.raid_world import RaidWorld

KUTUS = 25001
BOSSES = [{"id": KUTUS, "name": "Greyclaw Kutus", "level": 23}, {"id": 2, "name": "Zombie Lord Crowl", "level": 25},
          {"id": 3, "name": "Zombie Lord Farakelsus", "level": 20}, {"id": 4, "name": "Tirak", "level": 28},
          {"id": 5, "name": "Madness Beast", "level": 20}]


def setUpModule():
    books_for_module()


class RaidTalkTest(unittest.TestCase):
    def setUp(self):
        self.talk = RaidTalk(random.Random(1))

    def boss(self, text):
        return (self.talk.boss_in(text, BOSSES) or {}).get("id")

    def test_a_boss_by_name(self):
        for text, boss in (("збираю на Greyclaw Kutus", KUTUS), ("го на кутуса", KUTUS), ("рб Ktuus стоїть?", KUTUS), ("Zombie Lord", None),
                           ("йдемо на Farakelsus", 3), ("хто на Tirak?", 4), ("bad beast", None), ("Madness Beast нема", 5), ("всім привіт", None)):
            self.assertEqual(self.boss(text), boss, text)

    def test_every_line_is_understood(self):
        """What one agent writes the others read, whichever of the lines it is."""
        t, words = self.talk, {"boss": "Greyclaw Kutus", "old": "Tirak", "who": "Ann", "item": "", "level": 25, "role": "дд", "low": 21,
                               "high": 31, "roles": "танк і хіл"}
        reads = {"look_party": t.asks_look, "look_friend": t.asks_look, "looks": t.looks, "looks_friend": t.looks, "looks_both": t.together,
                 "looks_not": t.refuses, "waiting": t.asks_waiting, "ours": t.agrees, "call": t.goes, "other": t.goes, "off": t.off}
        for key, understood in reads.items():
            for line in WORDS[key]:
                self.assertTrue(understood(line.format(**words)), line)
        for key, state in (("alive", ALIVE), ("gone", GONE), ("taken", TAKEN), ("fought", TAKEN), ("state_alive", ALIVE), ("state_killed", KILLED),
                           ("state_gone", GONE)):
            for line in WORDS[key]:
                self.assertEqual(t.state_in(line.format(**words)), state, line)
        for key in ("looks_not", "looks_both", "look_party", "ad", "ask", "off"):
            self.assertFalse(any(t.looks(line.format(**words)) for line in WORDS[key]), key)

    def test_the_party_search_reads_them(self):
        words = {"boss": "Kutus", "item": ", цікавить Scale Mail", "level": 25, "role": "дд", "low": 21, "high": 31, "roles": "танк і хіл"}
        for line in (*WORDS["ad"], *WORDS["ad_there"]):
            ad = AdReader().read("Ann", line.format(**words), 1.0)
            self.assertEqual((ad.kind, ad.low, ad.high, ad.wanted), (GATHERS, 21, 31, {"tank", "healer"}), line)
        talk = PartyTalk(random.Random(1))
        for line in WORDS["ask"]:
            move = talk.read(line.format(**words))
            self.assertEqual((move.kind, move.level, move.role), (ASK, 25, "dps"), line)
        self.assertTrue(all(talk.read(line.format(**words)).kind == OFFER for line in WORDS["offer"]))


def status(name="Me", level=26, party=(), leader=None, **more):
    bosses = [{**b, "score": 0.1, "fits": True, "up": 0.6, "distance": 90000, "wants": [["Scale Mail", True]],
               **({"party": [True, 0.8, ""]} if party else {})} for b in BOSSES]
    return {"time": 100.0, "name": name, "class_id": 1, "level": level, "party": list(party), "party_leader": leader, "directives": [], "places": [],
            "supplies": {"in_town": True}, "raids": {"wish": 0.9, "bosses": bosses}, **more}


def member(name, class_id=1, leader=False):
    return {"name": name, "class_id": class_id, "level": 26, "leader": leader, "distance": 100}


class RaidOutingTest(unittest.TestCase):
    """One agent and the lines it hears."""

    def setUp(self):
        persona = SimpleNamespace(**dict.fromkeys(("extraversion", "agreeableness", "risk", "openness", "teamplay", "status", "honesty", "social"), 0.9))
        self.finder = PartyFinder(persona, random.Random(4))
        self.raid, self.now, self.attitude = self.finder.raid, 100.0, {}
        self.told()

    def told(self, **more):
        self.finder.told({**status(**more), "time": self.now}, "dps", lambda name: self.attitude.get(name, 0.0))

    def says(self, channel, name, text):
        return self.finder.event({"kind": "chat", "channel": channel, "name": name, "text": text}, self.now)

    def step(self, seconds=2.0, **more):
        self.now += seconds
        self.told(**more)
        return self.finder.step(self.now)

    def steps(self, seconds, **more):
        return [x for _ in range(int(seconds // 2)) for x in self.step(**more)]

    @staticmethod
    def lines(out, channel=None):
        return [x.text for x in out if not isinstance(x, dict) and channel in (None, x.channel)]

    @staticmethod
    def commands(out, kind):
        return [x["args"] for x in out if isinstance(x, dict) and x["kind"] == kind]

    def lead(self, **entry):
        self.raid.trip = Trip(KUTUS)
        f = self.finder
        f.outing, f.organizes, f.place, f.size, f.state, f.since = self.raid, True, "Greyclaw Kutus", 9, GATHERING, self.now

    def test_it_answers_an_ad_for_a_boss_it_wants(self):
        self.assertTrue(self.says("shout", "Ann", "збираю паті на рб Kutus 21-31, треба дд"))
        out = self.steps(120)
        self.assertIn("Kutus", " ".join(self.lines(out, "whisper")))
        self.assertEqual(self.raid.goals["Ann"], KUTUS)

    def test_not_for_one_it_knows_to_be_dead(self):
        dead = status()
        dead["raids"]["bosses"][0]["up"] = 0.0
        self.says("shout", "Ann", "збираю паті на рб Kutus 21-31, треба дд")
        out = self.steps(120, raids=dead["raids"])
        self.assertFalse(any("Kutus" in x for x in self.lines(out, "whisper")))

    def test_who_has_no_raids_takes_no_raid_for_a_hunt(self):
        self.says("shout", "Ann", "збираю паті на рб Kutus 21-31, треба дд")
        self.told(raids={})
        self.says("shout", "Bob", "збираю паті на рб Kutus 21-31, треба дд")
        ad = self.finder.ads.ads["Bob"]
        self.assertEqual(ad.goal, "raid:0")
        self.assertFalse(self.raid.joins(ad, self.now))

    def test_a_friend_looks_and_reports(self):
        self.attitude["Ann"] = 0.9
        self.assertTrue(self.says("whisper", "Ann", "привіт! глянеш, чи стоїть Greyclaw Kutus? я поки паті зберу"))
        out = self.step()
        self.assertTrue(RaidTalk.looks(self.lines(out, "whisper")[0]) or RaidTalk.together(self.lines(out, "whisper")[0]))
        scout = self.commands(out + self.step(), "scout")
        self.assertEqual(scout, [{"raid": KUTUS}])
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "alive"}, self.now)
        self.assertEqual(RaidTalk.state_in(self.lines(self.step(), "whisper")[0]), ALIVE)
        self.assertTrue(self.raid.away())
        self.assertTrue(self.finder.expects("Ann", self.now), "its invitation is taken")
        self.step(party=[member("Ann", leader=True)], leader="Ann")
        self.assertIs(self.finder.outing, self.raid)
        self.assertEqual(self.finder.place, "Greyclaw Kutus")
        self.says("party", "Ann", "всі готові?")
        out = self.step(party=[member("Ann", leader=True)], leader="Ann")
        self.assertEqual((len(self.lines(out, "party")), self.commands(out, "prepare")), (1, []), "it stays by the boss")

    def test_strangers_by_the_boss_are_asked(self):
        self.attitude["Ann"] = 0.9
        self.says("whisper", "Ann", "глянеш, чи стоїть Kutus? я поки паті зберу")
        self.step()
        self.step()
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "alive: Zed"}, self.now)
        asked = [x for x in self.step() if not isinstance(x, dict)]
        self.assertEqual(asked[0].to, "Zed")
        self.assertTrue(RaidTalk.asks_waiting(asked[0].text))
        self.says("whisper", "Zed", "так, зараз наші підійдуть")
        told = [x for x in self.step() if not isinstance(x, dict)]
        self.assertEqual((told[0].to, RaidTalk.state_in(told[0].text)), ("Ann", TAKEN))
        self.assertIsNone(self.raid.errand)

    def test_who_stands_there_says_so(self):
        self.lead()
        self.raid.there = self.now
        self.assertTrue(self.says("whisper", "Zed", "чекаєте паті на Kutus?"))
        self.assertTrue(RaidTalk.agrees(self.lines(self.finder.step(self.now + 1))[0]))

    def test_the_leader_hears_that_it_is_gone(self):
        party = {"party": [member("Ann", 15), member("Bob", 4)], "leader": "me"}
        self.step(**party)
        self.lead()
        self.raid.trip.look = Look("Bob", self.now, True)
        self.says("party", "Bob", "Greyclaw Kutus нема")
        out = self.steps(10, **party)
        self.assertEqual(self.commands(out, "raid_news")[0], {"raid": KUTUS, "state": GONE, "who": "Bob"})
        self.assertTrue(self.raid.trip.boss != KUTUS or any(map(RaidTalk.off, self.lines(out, "party"))) or not self.raid.trip.boss)

    def test_the_call_takes_the_members_to_the_boss(self):
        party = {"party": [member("Ann", leader=True)], "leader": "Ann"}
        self.step(**party)
        self.assertIsNot(self.finder.outing, self.raid)
        self.says("party", "Ann", "все, йдемо на рб Kutus")
        self.assertIs(self.finder.outing, self.raid, "a party that came to hunt goes to a boss")
        travel = self.commands(self.step(**party), "travel")
        self.assertEqual((travel[0]["raid"], travel[0]["place"]), (KUTUS, "Greyclaw Kutus"))
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "at"}, self.now)
        modes = self.commands(self.step(**party), "party_play")
        self.assertEqual((self.finder.state, modes[0]["raid"], modes[0]["leader"]), (PLAYING, KUTUS, "Ann"))
        over = {"raid": {"boss": KUTUS, "phase": "over", "why": "killed", "began": 5.0}}
        self.assertTrue(self.raid.share.hears("Ann", "мені б Dwarven Axe, якщо впаде", self.now))  # nobody has it: no waiting
        self.step(**party, **over)
        out = self.step(**party, **over)
        self.assertEqual(len(self.commands([c for x in out if not isinstance(x, dict) for c in x.then], "leave_party")), 1)

    def test_after_an_empty_place_the_members_wait_for_another_call(self):
        party = {"party": [member("Ann", leader=True)], "leader": "Ann"}
        self.step(**party)
        self.says("party", "Ann", "йдемо на Kutus")
        self.step(**party)
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "at"}, self.now)
        over = {"raid": {"boss": KUTUS, "phase": "over", "why": "absent", "began": 5.0}}
        self.steps(10, **party, **over)
        self.assertTrue(self.raid.still())
        self.says("party", "Ann", "тоді йдемо на Tirak, він по силах")
        self.assertEqual(self.commands(self.step(**party, **over), "travel")[0]["raid"], 4)


class RaidShareTest(unittest.TestCase):
    """What fell goes to who asked for it."""

    MAIL = {"id": 352, "name": "Scale Mail", "worth": 60000}

    def side(self, name, **traits):
        finder = SimpleNamespace(rng=random.Random(2), trait=lambda t: traits.get(t, 0.9), _attitude=lambda n: 0.0, _out=[], organizes=False,
                                 _status={"name": name, "adena": 200_000}, _command=lambda kind, why, ttl, **args: {"kind": kind, "args": args})
        return RaidShare(finder, RaidTalk(random.Random(2)))

    @staticmethod
    def said(side):
        out, side.finder._out = side.finder._out, []
        return [x.text for x in out if not isinstance(x, dict)], [x["args"] for x in out if isinstance(x, dict)]

    def test_every_line_is_understood(self):
        t, words = RaidTalk(random.Random(1)), {"who": "Ann", "item": "Scale Mail", "price": "35.5к"}
        self.assertTrue(all(t.wishes(x.format(**words)) for x in WORDS["item"]))
        self.assertEqual({t.hands(x.format(**words)) for x in WORDS["gives"]}, {("Ann", 0)})
        self.assertEqual({t.hands(x.format(**words)) for x in WORDS["sells"]}, {("Ann", 35500)})
        for x in (*WORDS["item"], *WORDS["thanks"], *WORDS["dear"], *WORDS["takes"], *WORDS["call"], *WORDS["alive"]):
            self.assertIsNone(t.hands(x.format(**words, boss="Kutus")), x)
        self.assertTrue(all(t.takes(x) and not t.too_dear(x) for x in WORDS["takes"]))
        self.assertTrue(all(t.too_dear(x) for x in WORDS["dear"]))

    def test_a_gift(self):
        ann, bob = self.side("Ann"), self.side("Bob")
        bob.own, ann.finder.rng = self.MAIL, SimpleNamespace(random=lambda: 0.1, uniform=lambda a, b: a)
        ann.hears("Bob", "якщо впаде Scale Mail, я б забрав", 1.0)
        ann.busy(10.0, [self.MAIL], {"Bob"})
        self.assertTrue(ann.busy(30.0, [self.MAIL], {"Bob"}))
        (line,), (give,) = self.said(ann)
        self.assertTrue(bob.hears("Ann", line, 31.0))
        (_,), (take,) = self.said(bob)
        self.assertEqual((give["player"], give["give"], give["take"]), ("Bob", take["take"], []))
        self.assertTrue(ann.busy(40.0, [self.MAIL], {"Bob"}))
        ann.dealt("Bob")
        bob.dealt("Ann")
        self.assertFalse(ann.busy(42.0, [self.MAIL], {"Bob"}) or bob.busy(42.0, [], {"Ann"}))

    def test_for_a_price(self):
        ann, bob = self.side("Ann", agreeableness=0.3, honesty=0.3, teamplay=0.3), self.side("Bob")
        bob.own, ann.finder.rng = self.MAIL, SimpleNamespace(random=lambda: 0.5, uniform=lambda a, b: a)
        ann.hears("Bob", "якщо впаде Scale Mail, я б забрав", 1.0)
        ann.busy(10.0, [self.MAIL], {"Bob"})
        ann.busy(30.0, [self.MAIL], {"Bob"})
        (line,), none = self.said(ann)
        self.assertEqual((none, RaidTalk.hands(line)), ([], ("Bob", 30000)))
        bob.hears("Ann", line, 31.0)
        (yes,), (pays,) = self.said(bob)
        self.assertTrue(ann.hears("Bob", yes, 32.0))
        _, (gives,) = self.said(ann)
        self.assertEqual((gives["give"], gives["take"]), (pays["take"], pays["give"]))
        poor = self.side("Bob")
        poor.own, poor.finder._status["adena"] = self.MAIL, 1000
        poor.hears("Ann", line, 31.0)
        self.assertTrue(RaidTalk.too_dear(self.said(poor)[0][0]))

    def test_who_wears_it_keeps_it(self):
        ann = self.side("Ann")
        ann.hears("Bob", "якщо впаде Scale Mail, я б забрав", 1.0)
        self.assertFalse(ann.busy(30.0, [{**self.MAIL, "wears": True}], {"Bob"}))
        self.assertFalse(ann.busy(30.0, [self.MAIL], {"Cid"}), "who asked has gone")


class RaidEveningTest(unittest.TestCase):
    """Agents among themselves."""

    def evening(self, people, seconds, **more):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        lacks = more.pop("lacks", ())
        world = RaidWorld(Path(folder.name), people, **more)
        world.lacks = set(lacks)
        world.run(seconds)
        return world

    def test_nine_go_and_win(self):
        classes = (4, 15, 15, 1, 7, 11, 45, 22, 35, 29)
        leads = lambda self, now: self._sets_out(now) if self.status["name"] == "Aga" and not self.trip.boss and self.finder.state != PLAYING else False
        from l2_agent.society.raid_outing import RaidOuting

        begins = RaidOuting.begins
        with mock.patch.object(RaidOuting, "begins", lambda self, now: begins(self, now) or not self.finder.organizes and leads(self, now)):
            w = self.evening([(f"Ag{chr(97 + i)}", c, 28) for i, c in enumerate(classes)], 2600, wish=0.9, seed=3, lacks=("Agd",))
        self.assertEqual([(why, len(who)) for _, _, why, who in w.raids][:1], [("killed", 9)], w.story())
        if any("Scale Mail" in x[4] and x[1] == "Agd" and x[2] == "party" for x in w.said):
            self.assertEqual(len([d for d in w.deals if "Agd" in d[:2]]), 1, w.story())
        self.assertFalse(w.up[next(i for i, up in w.up.items() if not up)])


if __name__ == "__main__":
    unittest.main()
