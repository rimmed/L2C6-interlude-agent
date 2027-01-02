"""
The agents' search for a party (``l2_agent.society``: ``ads``, ``party_wish``, ``party_talk``, ``party_finder``,
``party_life``, ``talk_guard``), and whole evenings of it in :mod:`tests.party_world`, without a server.

Run from ``l2_agent/``: ``python -m unittest tests.test_party_search``.
"""

import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.knowledge import find_place
from l2_agent.roles import party_role
from l2_agent.society.ads import GATHERS, SEEKS, Ad, AdMemory, AdReader, FADES_S
from l2_agent.society.party_contract import PartyContract
from l2_agent.society.party_finder import ALONE, CANCEL_S, GATHERING, PLAYING, PartyFinder, Say
from l2_agent.society.party_life import PartyLife
from l2_agent.society.party_talk import AGREE, ASK, BOTH, FACTS, OFFER, REFUSE, WHO, WORDS, PartyTalk
from l2_agent.society.party_wish import LOOKS_FROM, SAYS_YES_FROM, WORK_S, PartyWish
from l2_agent.society.router import QUESTION, SMALLTALK
from l2_agent.society.style import ukrainian
from l2_agent.society.talk_guard import MOST, TalkGuard
from l2_agent.talk.phrases import PHRASES
from tests.party_world import PLACES, World


def persona(**traits):
    base = dict.fromkeys(("teamplay", "social", "extraversion", "agreeableness", "openness"), 0.5)
    return SimpleNamespace(**{**base, **traits})


class AdTest(unittest.TestCase):
    """Party ads as the agents and the players write them."""

    def read(self, text):
        return AdReader().read("Somebody", text, 100.0)

    def test_who_seeks_a_party(self):
        for text, role in (("LFP 24 танк", "tank"), ("шукаю паті, 24 дд", "dps"), ("хіл 24 шукає паті в Gludin", "healer"),
                           ("візьміть у паті, 24 спойлер", "spoiler"), ("шукаю паті, 24 дд, можу в Windy Hill", "dps")):
            ad = self.read(text)
            self.assertEqual((ad.kind, ad.role, ad.level), (SEEKS, role, 24), text)

    def test_who_gathers_one(self):
        ad = self.read("збираю паті в Ruins of Agony 22-28, треба хіл і дд")
        self.assertEqual((ad.kind, ad.low, ad.high, ad.wanted, ad.place),
                         (GATHERS, 22, 28, {"healer", "dps"}, "Ruins of Agony"))
        self.assertTrue(ad.fits(25, "healer", 5))
        self.assertFalse(ad.fits(25, "tank", 5))
        self.assertFalse(ad.fits(35, "healer", 5))
        self.assertEqual(self.read("LF1M healer, 24").wanted, {"healer"})

    def test_other_lines_are_no_ads(self):
        for text in ("WTS шкури", "всім привіт", "треба соски", "де краще качатись на 24?"):
            self.assertIsNone(self.read(text), text)

    def test_the_clan_hears_the_ad_too(self):
        """2026-12-27: a shout reaches one region: a healer's clanmates hunted alone in others."""
        for clan, channels in (({}, ["shout"]), ({"name": "DawnRiders"}, ["shout", "clan"])):
            finder = PartyFinder(persona(), random.Random(1))
            finder.told({"level": 59, "class_id": 16, "party": [], "clan": clan}, "healer")
            finder._ask_in(-1.0)
            finder._advertise("LFP 59 хіл")
            self.assertEqual([o.channel for o in finder._out if isinstance(o, Say)][-len(channels):], channels)
        finder = PartyFinder(persona(), random.Random(1))
        finder.told({"name": "Me", "level": 58, "party": []}, "dps")
        self.assertTrue(finder.event({"kind": "chat", "channel": "clan", "name": "Kora",
                                      "text": "паті в Forsaken Plains, потрібен танк і дд, 54-64, пм"}, 10.0))
        self.assertEqual([ad.author for ad in finder._fitting(20.0)], ["Kora"])

    def test_no_party_while_the_clan_waits(self):
        """2026-12-28: the leader of a clan played 77 minutes with a stranger in the middle of the clan's quest."""
        for waits in ("", "quest"):
            finder = PartyFinder(persona(teamplay=1.0, extraversion=1.0), random.Random(1))
            finder.told({"name": "Me", "level": 58, "time": 10.0, "party": [], "clan_self": {"pressing": waits}}, "dps")
            finder.state = "seeking"
            finder._offered("Kora", 10.0)
            finder.step(10.0)
            self.assertEqual(finder.expects("Kora", 11.0), not waits)
            self.assertEqual(finder.should_accept(1.0, friend=True), not waits)
            self.assertEqual(finder.state, "alone" if waits else "seeking")

    def test_who_the_clan_waits_for_plays_by_itself(self):
        """2026-12-28: five members with a part of the clan's quest stood in town for an hour, nobody set them free."""
        for mode in ([], [{"kind": "party_play", "id": "p1", "args": {"leader": "Gone"}}]):
            finder = PartyFinder(persona(), random.Random(1))
            finder.told({"name": "Me", "level": 52, "time": 10.0, "party": [], "directives": mode,
                         "clan_self": {"pressing": "errand"}}, "dps")
            self.assertIn("free", [c["kind"] for c in finder.step(10.0) if isinstance(c, dict)])
        free = PartyFinder(persona(), random.Random(1))
        free.told({"name": "Me", "level": 52, "time": 10.0, "party": [], "directives": [{"kind": "free", "id": "p2"}],
                   "clan_self": {"pressing": "errand"}}, "dps")
        self.assertNotIn("free", [c["kind"] for c in free.step(10.0) if isinstance(c, dict)])  # it is free already

    def test_its_own_ads_are_understood(self):
        finder = PartyFinder(persona(), random.Random(1))
        for i in range(40):
            finder._ad_at = finder._lfp_at = -1e9
            ad = self.read(finder.gather_line({"level": 25}, ["healer", "tank"], "Windy Hill", 1000.0))
            self.assertEqual((ad.kind, ad.wanted, ad.low, ad.high, ad.place),
                             (GATHERS, {"healer", "tank"}, 20, 30, "Windy Hill"))
            ad = self.read(finder.lfp_line({"level": 25, "area": "Gludin"}, "healer", 1000.0))
            self.assertEqual((ad.kind, ad.role, ad.level), (SEEKS, "healer", 25))

    def test_ads_fade(self):
        memory = AdMemory()
        memory.heard(Ad("A", SEEKS, 0.0))
        memory.heard(Ad("B", SEEKS, 500.0))
        self.assertEqual([ad.author for ad in memory.recent(SEEKS, 600.0)], ["B", "A"])
        self.assertEqual([ad.author for ad in memory.recent(SEEKS, FADES_S + 100.0)], ["B"])


class TalkTest(unittest.TestCase):
    """Whispers and party lines."""

    def test_every_line_of_its_own_is_understood(self):
        talk = PartyTalk()
        means = {"ask": ASK, "offer": OFFER, "agree_invite": AGREE, "agree": AGREE, "who": WHO, "facts": FACTS, "full": REFUSE,
                 "not_fit": REFUSE, "no": REFUSE, "in_party": REFUSE}
        for key, lines in WORDS.items():
            for line in lines:
                text = line.format(level=25, role="хіл", place="Windy Hill", lack="банки", mate="Kora99", mate_level=27, mate_role="дд",
                                   leader="Lastviper", name="Late")
                self.assertEqual(talk.asks_for_both(text), (25, "healer", "Kora99", 27, "dps") if key == "ask_both" else None, text)
                self.assertEqual(talk.joins(text), "Lastviper" if key == "joins" else "", text)
                self.assertTrue(ukrainian(text), text)
                if key in means:
                    self.assertEqual(getattr(talk.read(text), "kind", None), means[key], text)
                if key in ("go", "here", "move", "empty", "thin", "busy"):
                    self.assertEqual(talk.goes_to(text), "Windy Hill", text)
                self.assertEqual(talk.asks_ready(text), key == "ready_ask", text)
                self.assertEqual(talk.is_ready(text), key in ("ready", "ready_less"), text)

    def test_a_slip_of_the_finger_changes_nothing(self):
        def slips(text: str):
            words = text.split(" ")
            for i, w in enumerate(words):
                if len(w) >= 5 and w.isalpha():  # as ChatStyle.render does it
                    for j in range(1, len(w) - 2):
                        yield " ".join([*words[:i], w[:j] + w[j + 1] + w[j] + w[j + 2:], *words[i + 1:]])

        talk = PartyTalk()
        for lines in WORDS.values():
            for line in lines:
                text = line.format(level=25, role="хіл", place="Fields", lack="банки", mate="Kora99", mate_level=27, mate_role="дд", leader="Lead", name="Late")
                meant = getattr(talk.read(text), "kind", None), talk.is_ready(text), talk.asks_ready(text)
                for slip in slips(text):
                    got = getattr(talk.read(slip), "kind", None), talk.is_ready(slip), talk.asks_ready(slip)
                    self.assertEqual(got, meant, slip)
                    if "Fields" in slip:
                        self.assertEqual(talk.goes_to(slip), talk.goes_to(text), slip)
        for text in ("шукаю паті, 25 хіл", "збираю паті 20-30, треба танк", "паті, потрібен хіл, 20-30, пм"):
            for slip in slips(text):
                self.assertEqual(AdReader().read("A", slip, 0.0), AdReader().read("A", text, 0.0), slip)

    def test_nobody_near_in_any_words(self):
        phrase = next(p for p in PHRASES if p.key == "nobody")
        for text in (*phrase.texts, "Мобів тут нема", "путсо тут"):
            self.assertTrue(PartyTalk.is_empty(text), text)
        for text in (t for p in PHRASES if p.key.startswith("left_") for t in p.texts):
            self.assertTrue(PartyTalk.is_empty(text), text)
        others = [t for p in PHRASES if p is not phrase and not p.key.startswith("left_") for t in p.texts]
        for text in (*others, "мобів нема?", "банок нема", "сиджу, поки респ", "мп мало, поїхали в місто"):
            self.assertFalse(PartyTalk.is_empty(text), text)

    def test_facts_come_with_the_question(self):
        move = PartyTalk().read("візьмеш у паті? 25 хіл")
        self.assertEqual((move.role, move.level), ("healer", 25))

    def test_a_place_with_a_slip_of_the_finger_is_found(self):
        self.assertEqual(find_place("Runis of Agony", PLACES)["place"], "Ruins of Agony")
        self.assertEqual(find_place("windy hill", PLACES)["place"], "Windy Hill")
        self.assertIsNone(find_place("Cruma Tower", PLACES))
        self.assertIsNone(find_place("", PLACES))


class WishTest(unittest.TestCase):
    """Who wants a party, and when."""

    def test_character_role_and_deaths_count(self):
        rng = random.Random(1)
        wish, alone = PartyWish(persona(teamplay=0.9), rng), PartyWish(persona(teamplay=0.1), rng)
        wish.whim = alone.whim = 0.0
        status = {"level": 25}
        self.assertGreater(wish.value(status, "dps", 0.0), alone.value(status, "dps", 0.0))
        self.assertGreater(alone.value(status, "healer", 0.0), alone.value(status, "dps", 0.0))
        before = alone.value(status, "dps", 10.0)
        alone.died(5.0)
        self.assertGreater(alone.value(status, "dps", 10.0), before)
        self.assertEqual(wish.value({"level": 5}, "healer", 0.0), 0.0)
        for class_id, looks in ((50, True), (3, False)):  # a shaman looks for a party first, a loner of a warrior does not
            alone = PartyWish(persona(teamplay=0.0, social=0.0), rng)
            alone.whim = 0.0
            self.assertEqual(alone.value({"level": 25, "class_id": class_id}, "dps", 0.0) >= LOOKS_FROM, looks)
        alone.rests_until = 100.0
        self.assertLess(alone.value({"level": 25, "class_id": 50}, "dps", 0.0), LOOKS_FROM, "not right after a party")
        in_store = wish.value({"level": 25, "store": {"kind": "sell"}}, "healer", 0.0)
        self.assertTrue(SAYS_YES_FROM <= in_store < LOOKS_FROM, "from its store it answers an ad, and writes none")
        busy = wish.value({"level": 25, "store": {"kind": "sell"}, "market": {"wares": 1.0}}, "dps", 0.0)
        self.assertLess(busy, SAYS_YES_FROM, "a crafter is there to sell")
        works = PartyWish(persona(teamplay=0.9), rng)
        works.whim = 0.0
        work = {"level": 45, "market": {"wares": 0.2, "work": True}}
        self.assertLess(works.value(work, "dps", 10.0), SAYS_YES_FROM, "goods first")
        self.assertGreater(works.value(work, "dps", 10.0 + WORK_S), SAYS_YES_FROM, "not all day long")
        fair = wish.value(status, "dps", 0.0)
        self.assertGreater(fair, SAYS_YES_FROM)
        self.assertLess(wish.value({"level": 25, "market": {"wares": 1.0}}, "dps", 0.0), SAYS_YES_FROM, "goods to sell first")
        no_shots = {"level": 25, "supplies": {"lacks": [{"what": "shots", "have": 0}]}}
        self.assertLess(wish.value(no_shots, "dps", 0.0), fair)


class GuardTest(unittest.TestCase):
    """Agents let a talk with each other run out."""

    def test_small_talk_ends(self):
        guard, said = TalkGuard(random.Random(1)), 0
        for i in range(50):
            if guard.allows("A", "B", SMALLTALK if i else QUESTION, float(i)):
                guard.answered("A", "B", float(i))
                said += 1
        self.assertEqual(said, 1)
        for i in range(50):
            if guard.allows("C", "D", QUESTION, float(i)):
                guard.answered("C", "D", float(i))
                said += 1
        self.assertLessEqual(said, 1 + MOST)


class FinderTest(unittest.TestCase):
    """One agent by itself, told what it sees."""

    def setUp(self):
        self.finder = PartyFinder(persona(teamplay=0.9), random.Random(3))
        self.status = {"name": "Me", "level": 25, "class_id": 4, "time": 0.0, "places": PLACES, "party": [],
                       "directives": [{"id": "x", "kind": "free", "args": {}}]}
        self.now, self.role = 1000.0, "tank"

    def turn(self, seconds=1.0, **status):
        self.now += seconds
        self.status.update(time=self.now, **status)
        self.finder.told(self.status, self.role)
        return self.finder.step(self.now)

    def hear(self, name, channel, text):
        return self.finder.event({"kind": "chat", "name": name, "channel": channel, "text": text}, self.now)

    def says(self, out):
        return [o for o in out if isinstance(o, Say)]

    def kinds(self, out):
        return [o["kind"] for o in out if not isinstance(o, Say)]

    def test_a_player_that_asks_is_asked_who_it_is_and_invited(self):
        self.turn()
        self.assertTrue(self.hear("Player", "whisper", "візьмеш в паті?"))
        line, = self.says(self.turn())
        self.assertEqual(PartyTalk().read(line.text).kind, WHO)
        self.assertTrue(self.hear("Player", "whisper", "24 хіл"))
        out = self.turn()
        self.assertEqual(PartyTalk().read(self.says(out)[0].text).kind, AGREE)
        self.assertNotIn("invite", self.kinds(out), "typed first")
        self.assertIn("invite", self.kinds(self.turn(10.0)))

    def test_a_player_far_off_in_level_is_refused(self):
        self.turn()
        self.hear("Player", "whisper", "візьмеш в паті? 45 хіл")
        out = self.turn()
        self.assertEqual(PartyTalk().read(self.says(out)[0].text).kind, REFUSE)
        self.assertNotIn("invite", self.kinds(self.turn(10.0)))

    def test_one_invitation_at_a_time_and_no_more_than_the_party_holds(self):
        self.turn()
        self.finder._begin_party(self.now)
        self.finder.size = 3
        for name in ("A", "B", "C"):
            self.hear(name, "whisper", "візьмеш у паті? 25 хіл")
        moves = [PartyTalk().read(s.text).kind for s in self.says(self.turn())]
        self.assertEqual(moves.count(AGREE), 2)
        self.assertEqual(moves.count(REFUSE), 1)
        self.assertEqual(self.kinds(self.turn(10.0)).count("invite"), 1)
        self.assertEqual(self.kinds(self.turn()).count("invite"), 0)
        self.finder.event({"kind": "invite_answer", "name": "A", "accepted": True}, self.now)
        self.assertEqual(self.kinds(self.turn()).count("invite"), 1)

    def test_other_whispers_are_left_to_the_others(self):
        self.turn()
        for text in ("привіт", "ні", "ок", "почім шкури?", "ти бот?"):
            self.assertFalse(self.hear("Player", "whisper", text), text)

    def test_ready_when_the_bag_was_looked_over_and_on_to_the_place(self):
        party = [{"name": "Lead", "class_id": 15, "level": 26, "leader": True, "distance": 100}]
        self.turn(party=party, party_leader="Lead")
        self.assertEqual(self.finder.state, GATHERING)
        self.assertTrue(self.hear("Lead", "party", "всі готові?"))
        prepare = next(o for o in self.turn() if not isinstance(o, Say) and o["kind"] == "prepare")
        self.finder.event({"kind": "directive_done", "id": prepare["id"], "note": "ready"}, self.now)
        self.assertTrue(PartyTalk.is_ready(self.says(self.turn())[0].text))
        self.assertTrue(self.hear("Lead", "party", "го, йдемо в Windy Hill"))
        travel = next(o for o in self.turn() if not isinstance(o, Say) and o["kind"] == "travel")
        self.assertEqual(travel["args"], {"place": "Windy Hill", "level": 26})
        self.finder.event({"kind": "directive_done", "id": travel["id"], "note": "at Windy Hill"}, self.now)
        self.assertEqual(self.finder.state, PLAYING)
        self.assertIn("lead", self.kinds(self.turn()), "the tank goes first")

    def gathering(self, in_town, leader="Lead"):
        party = [{"name": "Lead", "class_id": 2, "level": 26, "leader": leader == "Lead", "distance": None}]
        self.turn(party=party, party_leader=leader, supplies={"in_town": in_town, "lacks": []})
        self.assertEqual(self.finder.state, GATHERING)

    def test_waits_for_the_others_in_a_town(self):
        for leader in ("Lead", "me"):
            self.setUp()
            self.gathering(False, leader)
            self.assertNotIn("town", self.kinds(self.turn(10.0)), "they may set out at once")
            went = next(o for o in self.turn(30.0) if not isinstance(o, Say) and o["kind"] == "town")
            self.finder.event({"kind": "directive_done", "id": went["id"], "note": ""}, self.now)
            self.assertEqual(self.finder.state, GATHERING)
            self.assertNotIn("town", self.kinds(self.turn(60.0)), "once a party")

    def two(self, waited, name="Me"):
        """It leads a party of two that has waited so long and has read the ad of Kora."""
        self.role = "dps"
        self.turn(name=name, party=[{"name": "Heal", "class_id": 15, "level": 27, "distance": 100}], party_leader="me",
                  supplies={"in_town": True, "lacks": []})
        self.finder.size = 4
        self.hear("Kora", "shout", "збираю паті в Windy Hill 21-31, треба танк і дд")
        return [s for t in range(waited) for s in self.says(self.turn()) if s.channel != "shout"]

    def test_two_small_parties_become_one(self):
        """2026-12-28: 18 of 22 parties set out as two, with others for the same levels gathering beside them."""
        self.assertEqual(self.two(110), [])
        asks, = [s for t in range(20) for s in self.says(self.turn()) if s.channel == "whisper"]
        self.assertEqual((asks.to, asks.exact, PartyTalk.asks_for_both(asks.text)), ("Kora", True, (25, "dps", "Heal", 27, "healer")))
        self.hear("Kora", "whisper", "+, кидаю інвайт")
        tells, = self.says(self.turn())
        self.assertEqual((tells.channel, PartyTalk.joins(tells.text), tells.then[0]["kind"]), ("party", "Kora", "leave_party"))
        self.assertTrue(self.finder.expects("Kora", self.now + 60.0))
        self.turn(party=[], party_leader=None)
        self.assertTrue(self.finder.expects("Kora", self.now + 60.0))

    def test_two_that_nobody_takes_set_out(self):
        self.two(130)
        self.hear("Kora", "whisper", "сорі, вже повна")
        lines = [s.text for t in range(300) for s in self.says(self.turn())]
        self.assertTrue(any(PartyTalk.asks_ready(t) for t in lines))
        self.assertFalse(any(PartyTalk.asks_for_both(t) for t in lines), "asked once")

    def test_the_other_one_goes_along(self):
        self.gathering(True)
        self.assertTrue(self.hear("Lead", "party", "об'єднуємось з Kora, зараз прийде інвайт"))
        self.assertFalse(self.finder.expects("Lead", self.now))
        self.turn(party=[], party_leader=None)
        self.assertTrue(self.finder.expects("Kora", self.now + 60.0))

    def test_who_is_asked_takes_both(self):
        def asked(size=3, members=1, level=27, **status):
            self.setUp()
            party = [{"name": f"A{i}", "class_id": 11, "level": 26, "distance": 100} for i in range(members)]
            self.turn(party=party, party_leader="me", supplies={"in_town": True, "lacks": []}, **status)
            self.finder.size = size
            self.hear("Lead", "whisper", f"нас двоє: я 25 дд і Heal {level} хіл. візьмете обох?")
            out = self.turn()
            return PartyTalk().read(self.says(out)[0].text).kind, set(self.finder.promised), self.finder.size

        self.assertEqual(asked(), (AGREE, {"Lead", "Heal"}, 4))
        self.assertEqual(asked(members=3), (REFUSE, set(), 3))
        self.assertEqual(asked(level=38), (REFUSE, set(), 3))

    def test_both_ask_each_other(self):
        for name, stays in (("Anna", True), ("Zoya", False)):
            self.setUp()
            self.two(130, name)
            self.assertEqual(self.finder.talk.asked, BOTH)
            self.hear("Kora", "whisper", "нас двоє: я 26 дд і Bull 27 танк. візьмете обох?")
            self.turn()
            self.assertEqual((set(self.finder.promised), self.finder.talk is None), ({"Kora", "Bull"}, True) if stays else (set(), False))

    def test_who_is_in_a_town_stays(self):
        self.gathering(True)
        self.assertNotIn("town", self.kinds(self.turn(60.0)))

    def test_a_party_that_never_sets_out_is_given_up(self):
        self.gathering(True)
        self.assertEqual([s for s in self.says(self.turn(CANCEL_S - 60.0)) if s.then], [])
        bye, = self.says(self.turn(120.0))
        self.assertEqual([c["kind"] for c in bye.then], ["leave_party"])
        self.assertEqual(self.finder.state, ALONE)

    def test_the_leader_hears_of_another_healer(self):
        """2026-12-26: the healer named had left, the order to lead stayed the same and the party stood for good."""
        def leads(*names, healer=None):
            args = {} if healer is None else {"healer": healer}
            party = [{"name": n, "class_id": 15, "level": 25, "leader": False, "distance": 100} for n in names]
            party.append({"name": "Hitter", "class_id": 2, "level": 25, "leader": False, "distance": 100})
            out = self.turn(60.0, party=party, party_leader="me", directives=[{"id": "p1", "kind": "lead", "args": args}])
            return [o["args"] for o in out if not isinstance(o, Say) and o["kind"] == "lead"]
        self.finder.state, self.finder.since, self.finder.organizes = PLAYING, self.now, True
        self.assertEqual(leads("Ann", healer="Ann"), [])
        self.assertEqual(leads("Bea", "Ann", healer="Ann"), [], "the one it has already")
        self.assertEqual(leads("Bea", healer="Ann"), [{"healer": "Bea"}])
        self.assertEqual(leads(healer="Bea"), [{}], "none any more")
        self.assertEqual(leads(), [])

    def test_the_clans_quest_comes_before_the_party(self):
        party = [{"name": "Bran", "level": 25, "leader": True, "distance": 100}]
        self.assertEqual([s for s in self.says(self.turn(party=party, party_leader="Bran")) if s.then], [])
        said = self.says(self.turn(party=party, party_leader="Bran", clan_self={"pressing": "errand"}))
        self.assertEqual([c["kind"] for c in said[-1].then], ["leave_party"])
        self.assertIn("клан", said[-1].text)
        self.assertEqual(self.says(self.turn(party=party, party_leader="Bran")), [])  # one goodbye
        self.turn(party=[], party_leader="")
        self.assertEqual(self.finder.state, "alone")

    def test_one_goodbye_while_the_status_still_shows_the_party(self):
        # oldblade said it six times in ten seconds: the status is up to three seconds old, the logout takes longer
        party = [{"name": "Lead", "class_id": 15, "level": 26, "leader": True, "distance": 100}]
        self.turn(party=party, party_leader="Lead")
        self.finder.state, self.finder.leaving = PLAYING, True
        out = [o for _ in range(15) for o in self.turn()]
        self.assertEqual(len(self.says(out)), 1)
        self.assertEqual([c["kind"] for c in self.says(out)[0].then], ["leave_party"])
        self.assertEqual(self.finder.state, ALONE)

    def test_a_way_past_a_camp_makes_a_place_rare(self):
        self.status["places"] = [{"place": "Camp", "count": 300, "distance": 1000, "fierce": 7, "way": 7},
                                 {"place": "Hill", "count": 60, "distance": 1000, "fierce": 7, "way": 2}]
        self.turn()
        chosen = [self.finder._choose_place(self.now, 5) for _ in range(200)]
        self.assertGreater(chosen.count("Hill"), chosen.count("Camp"))
        self.assertIn("Camp", chosen)

    def test_a_small_party_takes_the_edge_and_easier_monsters(self):
        """2026-12-28: at levels 76-78 no place was for a party of up to five: they stood in a town for hours."""
        hard = {"place": "Springs", "count": 90, "crowd": 18, "fierce": 13, "pack": 1, "tough": 2.0, "under": 0}
        self.status.update(level=77, places=[hard])
        self.turn()
        self.assertEqual(self.finder._choose_place(self.now, 3), "")
        self.status["places"] = [hard, {**hard, "crowd": 5, "fierce": 2, "under": 4}]
        self.assertEqual(self.finder._choose_place(self.now, 3), "Springs")
        self.assertEqual(self.finder._choose_place(self.now, 1), "", "too tough for one")

    def test_the_deadly_place_is_rare_where_a_death_costs_hours(self):
        self.status.update(level=77, places=[{"place": n, "count": 60, "distance": 0, "fierce": f, "pack": 1, "tough": 1.0}
                                             for n, f in (("Calm", 0), ("Camp", 2))])
        self.turn()
        chosen = [self.finder._choose_place(self.now, 2) for _ in range(200)]
        self.assertEqual(chosen.count("Camp"), 0, "more than two stand")
        chosen = [self.finder._choose_place(self.now, 3) for _ in range(200)]
        self.assertGreater(chosen.count("Calm"), chosen.count("Camp"))

    def test_no_place_for_them_in_a_town_and_each_goes_by_itself(self):
        party = [{"name": "Heal", "class_id": 15, "level": 77, "leader": False, "distance": 100}]
        self.status.update(level=77, places=[{"place": "Springs", "count": 90, "crowd": 30}])
        self.turn(party=party, party_leader="me", supplies={"in_town": True})
        f = self.finder
        f.since, f._asked_ready, f._ready = self.now - 500.0, self.now, {"Heal"}
        said = self.says(self.turn())
        self.assertEqual([c["kind"] for c in said[-1].then], ["leave_party"])
        self.assertEqual(f.state, ALONE)

    def test_a_party_does_not_stand_in_a_town_for_ever(self):
        from l2_agent.society.party_finder import STANDS_S
        party = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": 100}]
        for town, stays in ((True, False), (False, True)):
            self.setUp()
            self.turn(party=party, party_leader="Lead", supplies={"in_town": town})
            self.finder.state = PLAYING
            for _ in range(int(STANDS_S / 10) + 3):
                self.turn(10.0)
            self.assertEqual(self.finder.state == PLAYING, stays)

    def test_two_deaths_on_the_way_and_the_leader_looks_elsewhere(self):
        from l2_agent.society.party_finder import Trip
        for what, hard in (("travel", True), ("prepare", False)):
            self.finder.life.moved()
            for _ in range(2):
                self.finder.trip = Trip("t", what, self.now, {})
                self.finder.event({"kind": "died"}, self.now)
            self.assertEqual(self.finder.life.too_hard(self.now), hard)

    def test_who_died_on_the_way_does_not_go_there_alone_again(self):
        from l2_agent.mind.rally import AHEAD, NOBODY
        party = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": 30000}]
        self.turn(party=party, party_leader="Lead")
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]

        def travel():
            self.finder._out = []
            self.finder._travel(self.now)
            return self.finder._out[-1]

        first = travel()
        self.assertEqual((first["args"]["leader"], first["args"].get("alone", True)), ("Lead", True))
        self.finder.event({"kind": "died"}, self.now)
        again = travel()
        self.assertFalse(again["args"]["alone"])
        self.finder.event({"kind": "directive_failed", "id": again["id"], "note": AHEAD}, self.now)
        self.assertEqual((self.finder.state, self.finder.talk_words.asks_to_fetch(self.says(self.finder._out)[-1].text)), (PLAYING, True))
        self.finder._gates, again = 0, travel()
        self.finder.event({"kind": "directive_failed", "id": again["id"], "note": NOBODY}, self.now)
        self.assertEqual([c["kind"] for c in self.says(self.finder._out)[0].then], ["leave_party"])
        self.assertEqual(self.finder.state, ALONE)

    def test_alone_at_the_gatekeeper_it_asks_to_be_fetched_and_waits(self):
        """2026-12-31: 65 members came to the exit after their party had gone on, and walked after it by themselves."""
        from l2_agent.mind.rally import AHEAD
        from l2_agent.society.party_finder import AT_GATE_S
        far = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": 7000}]
        for comes in (True, False):
            self.setUp()
            self.turn(party=far, party_leader="Lead")
            f = self.finder
            f.state, f.place, f._out = PLAYING, PLACES[0]["place"], []
            f._travel(self.now)
            f._out = []
            f.event({"kind": "directive_failed", "id": f.trip.id, "note": AHEAD}, self.now)
            said = self.says(f._out)
            self.assertTrue(f.talk_words.asks_to_fetch(said[0].text), said)
            f._out = []
            waited = 0.0
            while f.trip is None and waited < 400:
                out = self.turn(5.0, party=[{**far[0], "distance": 300}] if comes and waited > 40 else far)
                self.assertNotIn("go_to", self.kinds(out), "not after them alone")
                waited += 5.0
            self.assertEqual(f.trip.what, "travel")
            self.assertTrue(waited < 60 if comes else waited >= AT_GATE_S)
            f._out = []
            f.event({"kind": "directive_failed", "id": f.trip.id, "note": AHEAD}, self.now)
            self.assertEqual([c["kind"] for c in self.says(f._out)[0].then], ["leave_party"], "not for ever")

    def test_the_leader_goes_back_for_the_one_at_the_gatekeeper(self):
        from l2_agent.society.party_talk import WORDS
        party = [{"name": "Late", "class_id": 4, "level": 26, "distance": 7000}, {"name": "Heal", "class_id": 15, "level": 26, "distance": 200}]
        self.turn(party=party, party_leader="me")
        f = self.finder
        f.state, f.place, f.trip = PLAYING, PLACES[0]["place"], None
        for line in WORDS["at_gate"]:
            f._out, f.trip, f._fetch_at = [], None, -1e9
            f._party_line("Late", line, self.now)
            self.assertEqual((f.trip.what, f.trip.args), ("fetch", {"player": "Late"}))
        f.trip = None
        self.assertFalse(f._fetch("Late", self.now + 60), "not again and again")
        for line in (*WORDS["where"], *WORDS["back_soon"], "заберу дроп"):
            self.assertFalse(f.talk_words.asks_to_fetch(line), line)
        self.status["party"] = [{**party[0], "distance": 90000}]
        self.assertFalse(f._fetch("Late", self.now + 5000), "from another town it comes by itself")
        f._start("go_to", self.now, "", "fetch", player="Late")
        f.event({"kind": "directive_done", "id": f.trip.id, "note": ""}, self.now)
        self.assertEqual(f.trip.what, "travel")

    def test_the_leader_without_company_looks_elsewhere(self):
        from l2_agent.mind.rally import AHEAD, NOBODY, WITH
        party = [{"name": "Tank", "class_id": 4, "level": 26, "distance": 100}]
        self.turn(party=party, party_leader="me")
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
        self.finder._travel(self.now)
        self.finder.event({"kind": "directive_failed", "id": self.finder.trip.id, "note": NOBODY}, self.now)
        self.assertEqual((self.finder.place, self.finder.trip.what), (PLACES[0]["place"], "return"), "it calls them once more first")
        for note, kind, place in ((AHEAD, "directive_failed", False), (f"{WITH} Tank", "directive_done", True)):
            self.setUp()
            self.turn(party=party, party_leader="me")
            self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
            self.finder._travel(self.now)
            self.finder.event({"kind": kind, "id": self.finder.trip.id, "note": note}, self.now)
            self.assertEqual(self.finder.place == PLACES[0]["place"], place)
            if place:  # behind the tank, still far from the place: it does not call them there at once
                far = [{**p, "distance": 12000} for p in PLACES]
                self.assertNotIn("prepare", self.kinds(self.turn(party=party, party_leader="me", places=far)))

    def test_the_leader_takes_its_party_back_to_the_place(self):
        near = [{**PLACES[0], "distance": 500}, {**PLACES[1], "distance": 20000}]
        far = [{**PLACES[0], "distance": 40000}, {**PLACES[1], "distance": 20000}]
        party = [{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}]

        def begin(places, play):
            self.setUp()
            self.turn(party=party, party_leader="me", places=near, play="fight")
            self.finder.state, self.finder.place, self.finder.trip = PLAYING, PLACES[0]["place"], None
            self.finder.size = 2
            return [o for _ in range(80) for o in self.turn(places=places, play=play)]

        out = begin(near, "fight")
        self.assertFalse({"travel", "prepare"} & set(self.kinds(out)))
        out = begin(far, "looks for a monster")  # it came to life in a town, the healer beside it
        self.assertIn("prepare", self.kinds(out))
        self.assertEqual(PartyTalk().goes_to(self.says(out)[0].text), PLACES[0]["place"])
        out = begin(near, "looks for a monster")  # nothing left in the middle of the place: another one
        travel = next(o for o in out if not isinstance(o, Say) and o["kind"] == "travel")
        self.assertEqual(travel["args"]["place"], PLACES[1]["place"])

    def test_a_leader_that_waits_for_monsters_again_and_again_goes_elsewhere(self):
        """2026-12-30: parties stayed on crowded grounds for up to 40 minutes, no single wait lasted a whole minute."""
        near = [{**PLACES[0], "distance": 500}, {**PLACES[1], "distance": 20000}]
        party = [{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}]
        far = "the monsters are far off"

        def hunts(waits, play=far, looks=330):
            """Rounds of 40 s, ``waits`` of the 20 looks in one without a fight."""
            self.setUp()
            self.turn(party=party, party_leader="me", places=near, play="fight")
            self.finder.state, self.finder.place, self.finder.trip = PLAYING, PLACES[0]["place"], None
            self.finder.size = 2
            return [o for i in range(looks) for o in self.turn(2.0, play=play if i % 20 < waits else "fight")
                    if not isinstance(o, Say) and o["kind"] == "travel"]

        self.assertEqual(hunts(4), [], "a wait now and then is a hunt as any other")
        self.assertEqual(hunts(12, "rest"), [], "a rest is no lack of monsters")
        self.assertEqual(hunts(12, looks=200), [], "not after a few minutes")
        first = hunts(12)[0]["args"]
        self.assertEqual((first["place"], first["elsewhere"]), (PLACES[0]["place"], True), "another spot of the place first")
        self.finder.event({"kind": "directive_failed", "id": self.finder.trip.id, "note": "no other spot"}, self.now)
        self.assertEqual(self.finder.trip.args["place"], PLACES[1]["place"], "none: another place")

    def test_who_came_second_goes_to_another_spot(self):
        """2026-12-30: three parties stood within 500 of each other in the Ruins of Agony."""
        near = [{**PLACES[0], "distance": 500}, {**PLACES[1], "distance": 20000}]
        party = [{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}]

        def begin(**more):
            self.setUp()
            self.turn(party=party, party_leader="me", places=near, play="fight", spot_held=False)
            self.finder.state, self.finder.place, self.finder.trip, self.finder.size = PLAYING, PLACES[0]["place"], None, 2
            return self.turn(spot_held=True, **more)

        def journeys(out):
            return [(o["args"]["place"], o["args"].get("elsewhere", False)) for o in out
                    if not isinstance(o, Say) and o["kind"] == "travel"]

        out = begin()
        self.assertEqual(journeys(out), [(PLACES[0]["place"], True)])
        self.assertIn(self.says(out)[-1].text, WORDS["aside"])
        self.assertEqual(PartyTalk().goes_to(self.says(out)[-1].text), "", "the others only follow")

        def arrives():
            self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "at it"}, self.now)

        arrives()
        self.assertEqual(journeys(o for _ in range(100) for o in self.turn(5.0)), [], "a pause first")
        self.assertEqual(journeys(o for _ in range(25) for o in self.turn(5.0)), [(PLACES[0]["place"], True)])
        arrives()
        self.assertEqual(journeys(o for _ in range(130) for o in self.turn(5.0)), [(PLACES[1]["place"], False)], "then away")
        self.assertEqual(journeys(begin(monsters=[{"attacks_me": True}])), [], "not out of a fight")

    def test_a_place_with_all_its_spots_taken_is_chosen_less(self):
        self.turn(places=[{**PLACES[0], "distance": 100}, {**PLACES[0], "place": "Springs", "distance": 100, "taken": True}])
        chosen = [self.finder._choose_place(self.now, 3) for _ in range(300)]
        self.assertTrue(10 < chosen.count("Springs") < 120, chosen.count("Springs"))

    def test_looks_for_monsters_are_counted_only_while_it_plays(self):
        life = PartyLife(persona(), random.Random(1))
        life.begin(0.0)
        status = {"play": "the monsters are far off"}
        self.assertFalse(any(life.thin(status, 100.0 * i) for i in range(1, 30)), "trips between the looks")
        self.assertTrue(any(life.thin(status, 3000.0 + 10.0 * i) for i in range(70)))
        life.moved_on(3700.0)
        self.assertFalse(any(life.thin(status, 3700.0 + 10.0 * i) for i in range(50)), "a new place, a new count")

    def test_a_command_the_dead_could_not_take_is_given_again(self):
        """2026-12-29: turned down with "dead", it was waited for: the leader stood in Gludin, its member in Swampland."""
        party = [{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}]
        self.turn(party=party, party_leader="me")
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
        self.finder._prepare(self.now, "return")
        refused = self.finder.trip
        self.finder._out.clear()
        self.finder.event({"kind": "ack", "command_id": "another", "ok": False, "error": "dead"}, self.now)
        self.assertIs(self.finder.trip, refused)
        self.finder.event({"kind": "ack", "command_id": refused.id, "ok": True, "what": "prepare"}, self.now)
        self.assertIs(self.finder.trip, refused)
        self.finder.event({"kind": "ack", "command_id": refused.id, "ok": False, "error": "dead"}, self.now)
        self.assertEqual(self.kinds(self.turn(dead=True)), [], "not while it lies there")
        again = next(o for o in self.turn(dead=False) if not isinstance(o, Say))
        self.assertEqual((again["kind"], again["args"], self.finder.trip.what), ("prepare", {"trip": True}, "return"))
        self.finder.event({"kind": "directive_done", "id": again["id"], "note": "ready"}, self.now)
        self.assertEqual(self.finder.trip.what, "travel", "and on to the place")

    def test_a_command_that_is_wrong_is_not_waited_for(self):
        self.turn(party=[{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}], party_leader="me")
        self.finder.state = PLAYING
        self.finder._start("resupply", self.now, "out of supplies")
        self.finder.event({"kind": "ack", "command_id": self.finder.trip.id, "ok": False, "error": "no such thing"}, self.now)
        self.assertIsNone(self.finder.trip)

    def organizes(self, off, leader="me", seconds=400, **status):
        """What the organizer does while the tank Bull leads the fight, ``off`` from the middle of the place."""
        party = [{"name": "Bull", "class_id": 4, "level": 26, "distance": 100, "leader": leader == "Bull"}]
        near = [{**PLACES[0], "distance": off}, {**PLACES[1], "distance": 20000}]
        self.setUp()
        self.role = "dps"
        self.status.update(party=party, party_leader=leader, places=near, play="by Bull", position=[0, 0, 0], class_id=1)
        self.finder.state, self.finder.place, self.finder.size = PLAYING, PLACES[0]["place"], 2
        self.finder.life.begin(self.now)
        self.turn()
        out = []
        for t in range(seconds):
            if t == 30 and status.get("word"):
                self.hear("Bull", "party", status["word"])
            if t == 60 and status.get("walks"):
                self.status["position"] = [900, 0, 0]
            out += [(t, o) for o in self.turn(play="fight" if status.get("fights") and t % 100 == 60 else "by Bull")]
            if any(not isinstance(o, Say) and o["kind"] == "travel" for _, o in out):
                break
        return out

    def travels(self, **kw):
        """(when, where) it goes."""
        return next(((t, o["args"]["place"]) for t, o in self.organizes(**kw)
                     if not isinstance(o, Say) and o["kind"] == "travel"), None)

    def test_the_organizer_hears_that_nobody_is_near(self):
        """The tank stood and said «пусто тут», the organizer beside it for twenty minutes saw only its own state."""
        when, where = self.travels(off=500, word="пусто тут")
        self.assertEqual(where, PLACES[1]["place"])
        self.assertLess(when, 120)
        out = self.organizes(off=500, word="пусто тут")
        self.assertEqual([PartyTalk().goes_to(s.text) for _, s in out if isinstance(s, Say)], [PLACES[1]["place"]])
        self.assertEqual(self.travels(off=5000, word="поруч нікого")[1], PLACES[0]["place"], "first to its middle")

    def test_the_organizer_sees_that_they_stand(self):
        when, where = self.travels(off=500)
        self.assertEqual(where, PLACES[1]["place"])
        self.assertGreater(when, 200)
        self.assertIsNone(self.travels(off=500, fights=True))
        self.assertIsNone(self.travels(off=500, seconds=280, word="стій, чекай тут"), "told to wait")
        self.assertIsNone(self.travels(off=500, seconds=280, word="поруч нікого", walks=True), "the tank went on")

    def test_a_member_that_stands_goes_along_to_the_middle(self):
        for word, goes in ((f"го, йдемо в {PLACES[0]['place']}", True), (None, False)):
            self.assertEqual(self.travels(off=5000, leader="Bull", word=word) is not None, goes)
        self.assertIsNone(self.travels(off=500, leader="Bull", word=f"го, йдемо в {PLACES[0]['place']}"), "it is there")

    def test_a_member_in_a_town_follows_the_word_to_the_same_place(self):
        party = [{"name": "Lead", "class_id": 15, "level": 26, "leader": True, "distance": 100}]
        self.turn(party=party, party_leader="Lead", places=[{**PLACES[0], "distance": 40000}])
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
        self.assertTrue(self.hear("Lead", "party", f"го, йдемо в {PLACES[0]['place']}"))
        self.assertIn("travel", self.kinds(self.turn()))

    def test_a_member_that_went_shopping_alone_comes_back(self):
        """Its leader stood at the place and waited for the healer, the healer in the town waited for the leader."""
        away = [{**PLACES[0], "distance": 39000}]
        party = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": 39392}]
        self.turn(party=party, party_leader="Lead", places=away)
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
        plays = {"id": "m", "kind": "party_play", "args": {"leader": "Lead"}}
        for _ in range(6):  # still at the trader's
            self.assertNotIn("travel", self.kinds(self.turn(10.0, directives=[plays, {"id": "s", "kind": "shop", "args": {}}])))
        kinds = [k for _ in range(6) for k in self.kinds(self.turn(10.0, directives=[plays]))]
        self.assertEqual(kinds.count("travel"), 1)

    def test_a_member_near_its_leader_stays(self):
        party = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": 300}]
        self.turn(party=party, party_leader="Lead", places=[{**PLACES[0], "distance": 39000}])
        self.finder.state, self.finder.place = PLAYING, PLACES[0]["place"]
        self.assertNotIn("travel", [k for _ in range(9) for k in self.kinds(self.turn(10.0))])

    def test_what_is_short_is_said(self):
        self.turn(party=[{"name": "Lead", "class_id": 15, "level": 26, "leader": True, "distance": 100}], party_leader="Lead")
        self.hear("Lead", "party", "готові?")
        prepare = next(o for o in self.turn() if not isinstance(o, Say) and o["kind"] == "prepare")
        self.finder.event({"kind": "directive_failed", "id": prepare["id"], "note": "short of healing 2/11"}, self.now)
        self.assertIn("банки", self.says(self.turn())[0].text)

    def lacking(self, in_town, *what):
        return {"in_town": in_town, "ready": not what, "lacks": [{"what": w, "have": 0, "need": 100, "stops": True} for w in what]}

    def test_the_leader_buys_shots_before_it_hunts(self):
        """2026-12-27: two leaders without shots and with 150 000-280 000 adena led their parties on for an hour."""
        party = [{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}]

        def begin():
            self.setUp()
            self.now = 100000.0
            self.turn(party=party, party_leader="me")
            self.finder.state, self.finder.place, self.finder.trip = PLAYING, PLACES[0]["place"], None

        begin()
        out = self.turn(supplies=self.lacking(False, "shots"))
        self.assertEqual(self.kinds(out), ["resupply"])
        self.assertRegex(self.says(out)[0].text, "соск|сосок")
        trip = self.finder.trip.id
        self.finder.event({"kind": "directive_failed", "id": trip, "note": "did not get to a town"}, self.now)
        self.assertNotIn("resupply", self.kinds(self.turn(100.0)))
        self.finder.trip = None
        self.assertIn("resupply", self.kinds(self.turn(200.0)), "a trip in vain is soon tried again")
        begin()  # a death took it to a town
        self.assertEqual(self.kinds(self.turn(supplies=self.lacking(True, "shots"))), ["prepare"])
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "ready"}, self.now)
        self.assertEqual(self.kinds(self.turn(supplies=self.lacking(True))), ["travel"])
        begin()  # no merchant has shots, but it heard where players sell them
        nowhere = {"in_town": False, "ready": False, "lacks": [{"what": "shots", "have": 0, "need": 100, "stops": False}]}
        self.assertNotIn("resupply", self.kinds(self.turn(supplies={**nowhere, "sold_in": ""})))
        begin()
        self.assertEqual(self.kinds(self.turn(supplies={**nowhere, "sold_in": "Dion"})), ["resupply"])
        begin()  # nor any news of a seller: it looks for one, unless another one has gone
        self.assertEqual(self.kinds(self.turn(supplies={**nowhere, "look_in": "Dion"})), ["resupply"])
        begin()
        self.hear("Heal", "party", "соски закінчились, збігаю в місто")
        self.assertNotIn("resupply", self.kinds(self.turn(supplies={**nowhere, "look_in": "Dion"})))
        self.finder.trip = None
        self.assertIn("resupply", self.kinds(self.turn(1000.0, supplies={**nowhere, "look_in": "Dion"})))
        begin()
        self.hear("Heal", "party", "банки закінчились, збігаю в місто")
        self.assertEqual(self.kinds(self.turn(supplies={**nowhere, "look_in": "Dion"})), ["resupply"])
        begin()
        fight = [{"attacks_me": True}]
        self.assertNotIn("resupply", self.kinds(self.turn(supplies=self.lacking(False, "shots"), monsters=fight)))

    def test_no_party_leaves_without_the_leaders_shots(self):
        self.turn(party=[{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}], party_leader="me",
                  supplies=self.lacking(True, "shots"))
        self.finder.size, self.finder.place = 2, PLACES[0]["place"]
        done = []
        for _ in range(8):
            done += self.kinds(self.turn())
            if self.finder.trip is not None and self.finder.trip.what != "travel":
                self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "ready"}, self.now)
            self.finder._ready = {"Heal"}
        self.assertEqual([k for k in done if k != "hold"], ["prepare", "prepare", "prepare", "travel"], "no shop for ever")

    def test_who_lost_the_party_goes_back_to_it(self):
        party = [{"name": "Lead", "class_id": 15, "level": 26, "leader": True, "distance": None}]
        self.turn(party=party, party_leader="Lead")
        self.finder.state, self.finder.place = PLAYING, "Windy Hill"
        kinds = []
        for _ in range(12):
            kinds += self.kinds(self.turn(10.0))
        self.assertIn("prepare", kinds)
        self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "ready"}, self.now)
        self.assertIn("travel", self.kinds(self.turn()))


    def test_who_has_the_quest_of_its_class_open_leaves_for_it(self):
        lead = [{"name": "Lead", "class_id": 4, "level": 20, "leader": True, "distance": 100}]
        for quest, after, leaves in ((False, 4000.0, False), (True, 1000.0, False), (True, 4000.0, True)):
            with self.subTest(quest=quest, after=after):
                self.setUp()
                self.role = "dps"
                self.turn(party=lead, party_leader="Lead", class_id=18, class_quest=quest)
                self.finder.life.stays_s, self.finder.state = 1e9, PLAYING
                out = self.turn(after, party=lead)
                self.assertEqual("leave_party" in [c["kind"] for s in self.says(out) for c in s.then], leaves)

    def test_the_quest_of_its_class_comes_before_a_new_party(self):
        wish = PartyWish(persona(teamplay=1.0, social=1.0), random.Random(1))
        status = {"level": 20, "class_id": 18}
        self.assertGreater(wish.value(status, "tank", 0.0), LOOKS_FROM)
        self.assertLess(wish.value({**status, "class_quest": True}, "tank", 0.0), SAYS_YES_FROM)

    def test_a_leader_out_hunting_is_followed_soon_however_far(self):
        """2026-12-30: a healer waited five minutes for a leader far off, who stood and waited for its healer."""
        for in_town, far, goes in ((False, 12000, True), (True, 12000, False), (False, 360000, False)):
            with self.subTest(in_town=in_town, far=far):
                self.setUp()
                self.role = "dps"
                lead = [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": far, "in_town": in_town}]
                self.turn(party=lead, party_leader="Lead", class_id=11, went={"place": "Windy Hill", "distance": 200})
                self.finder.state, self.finder.place = PLAYING, "Windy Hill"
                self.status["directives"] = [{"id": "x", "kind": "party_play", "args": {"leader": "Lead", "role": "dps"}}]
                self.turn(party=lead)
                self.assertEqual("go_to" in self.kinds(self.turn(120.0)), goes)

    def test_the_leader_goes_by_the_level_it_has_now(self):
        """The others take its present level for the ground; a level more since it chose the place and they stood apart."""
        self.turn(party=[{"name": "Heal", "class_id": 15, "level": 26, "distance": 100}], party_leader="me", level=27)
        self.finder.size, self.finder.place, self.finder.place_level = 2, PLACES[0]["place"], 26
        for _ in range(8):
            for o in self.turn():
                if not isinstance(o, Say) and o["kind"] == "travel":
                    self.assertEqual(o["args"]["level"], 27)
                    return
            if self.finder.trip is not None:
                self.finder.event({"kind": "directive_done", "id": self.finder.trip.id, "note": "ready"}, self.now)
            self.finder._ready = {"Heal"}
        self.fail("it did not set out")

    def test_it_goes_to_the_one_it_follows_who_hunts_elsewhere(self):
        """2026-12-29: each at its own ground of the same place, 8000 apart, for up to 49 minutes."""
        def lead(distance):
            return [{"name": "Lead", "class_id": 4, "level": 26, "leader": True, "distance": distance}]

        self.role = "dps"
        self.turn(party=lead(100), party_leader="Lead", class_id=11, went={"place": "Windy Hill", "distance": 200})
        self.finder.state, self.finder.place = PLAYING, "Windy Hill"
        self.status["directives"] = [{"id": "x", "kind": "party_play", "args": {"leader": "Lead", "role": "dps"}}]
        went = 0
        for distance, before, after in ((3500, 400.0, None), (7600, 60.0, 60.0), (12000, 250.0, 100.0)):
            with self.subTest(distance=distance):
                self.finder.trip = None
                self.turn(party=lead(100))
                self.turn(party=lead(distance))
                self.assertNotIn("go_to", self.kinds(self.turn(before)))
                if after is None:
                    continue
                out = self.turn(after)
                self.assertEqual([o["args"] for o in out if not isinstance(o, Say) and o["kind"] == "go_to"], [{"player": "Lead"}])
                went += 1
        self.assertEqual(went, 2)
        for _ in range(3):  # and never gets there
            self.finder.event({"kind": "directive_failed", "id": self.finder.trip.id, "note": "at"}, self.now) if self.finder.trip else None
            self.turn()
            out = self.turn(400.0)
        self.assertEqual(self.finder.state, ALONE)
        self.assertIn("leave_party", [c["kind"] for s in self.says(out) for c in s.then])


class EveningTest(unittest.TestCase):
    """Agents that know of each other only by the chat."""

    def evening(self, people, minutes, seed=1):
        with tempfile.TemporaryDirectory() as d:
            world = World(Path(d), people, seed)
            world.run(1.0, 1.0)
            for link in world.society.links:  # all of them team players
                link.talker.persona.motives.update(teamplay=0.9, social=0.8)
            world.run(minutes * 60.0)
            return world

    def test_three_find_each_other_and_go_hunting(self):
        world = self.evening([("Tankor", 4, 25), ("Hilera", 15, 26), ("Magus", 11, 24)], 45)
        self.assertTrue(any(len(party) == 3 for _, party in world.formed), world.said)
        party = max((p for _, p in world.formed), key=len)
        self.assertEqual(len(set(party)), 3)
        self.assertTrue(any(PartyTalk.asks_ready(line[4]) for line in world.said))
        self.assertGreaterEqual(sum(1 for s in world.said if s[2] == "party" and PartyTalk.is_ready(s[4])), 2)

    def test_two_pairs_play_together(self):
        """Their leaders have read each other's ads: nobody sets out as two."""
        with tempfile.TemporaryDirectory() as d:
            world = World(Path(d), [("Tankor", 4, 25), ("Hilera", 15, 26), ("Magus", 11, 24), ("Orka", 45, 25)], 2)
            world.parties = [["Tankor", "Hilera"], ["Magus", "Orka"]]
            world.run(1.0, 1.0)
            for link in world.society.links:
                link.finder.size = 4
            world.run(900.0)
        self.assertEqual({len(p) for p in world.parties}, {4}, world.said)

    def test_levels_far_apart_do_not_play_together(self):
        world = self.evening([("Tankor", 4, 20), ("Hilera", 15, 34)], 40)
        self.assertEqual(world.formed, [])

    def test_no_party_grows_over_its_size(self):
        people = [(f"Agent{c}", (4, 15, 11, 7)[i % 4], 25) for i, c in enumerate("abcdefghijklmn")]
        world = self.evening(people, 20, seed=5)
        self.assertLessEqual(max(len(p) for _, p in world.formed), 5)
        self.assertGreaterEqual(len({n for _, p in world.formed for n in p}), 8)


class ContractTest(unittest.TestCase):
    """Who goes first and who is missing."""

    def test_the_tank_goes_first(self):
        c = PartyContract(leader="H", roles={"H": "healer", "T": "tank", "D": "dps"})
        self.assertEqual(c.puller, "T")
        self.assertEqual(c.wants(5), ["support", "dps"])
        self.assertEqual(PartyContract(leader="D", roles={"D": "dps"}).wants(4), ["healer", "tank", "dps"])
        self.assertEqual(PartyContract(leader="D", roles={"D": "dps"}).puller, "D")

    def test_not_the_healer_who_gathered_the_party(self):
        """2026-12-25: two clerics who led were told to pull and waited for the healer, themselves, for good."""
        self.assertEqual(PartyContract(leader="H", roles={"H": "healer", "W": "dps", "A": "dps"}).puller, "A")
        self.assertEqual(PartyContract(leader="H", roles={"H": "healer", "S": "support"}).puller, "S")
        self.assertEqual(PartyContract(leader="S", roles={"S": "support", "D": "spoiler"}).puller, "D")
        self.assertEqual(PartyContract(leader="S", roles={"S": "support", "H": "healer"}).puller, "S")

    def test_a_big_party_wants_a_support(self):
        self.assertEqual(PartyContract(leader="D", roles={"D": "dps"}).wants(5), ["healer", "tank", "support", "dps"])
        self.assertEqual(PartyContract(leader="D", roles={"D": "dps", "S": "support"}).wants(5), ["healer", "tank", "dps"])


class RoleTest(unittest.TestCase):
    def test_what_a_class_calls_itself(self):
        for class_id, role in ((116, "support"), (115, "support"), (52, "support"), (51, "support"), (50, "support"),
                               (100, "support"), (107, "support"), (21, "support"), (34, "support"), (98, "healer"), (97, "healer"),
                               (105, "healer"), (112, "healer"), (90, "tank"), (91, "tank"), (99, "tank"), (106, "tank"),
                               (117, "spoiler"), (101, "dps"), (93, "dps"), (110, "dps"), (103, "dps"), (88, "dps")):
            self.assertEqual(party_role(class_id), role, class_id)

    def test_its_ads(self):
        for text, kind in (("LFP 76 саппорт", SEEKS), ("шукаю паті, 76 бафер", SEEKS), ("LFP 76 support", SEEKS)):
            ad = AdReader().read("A", text, 0.0)
            self.assertEqual((ad.kind, ad.role), (kind, "support"), text)
        ad = AdReader().read("A", "збираю паті 71-81, треба саппорт і дд", 0.0)
        self.assertEqual(ad.wanted, {"support", "dps"})
        self.assertTrue(AdReader().read("A", "LFM дд 71-81", 0.0).fits(76, "support", 5))
        self.assertFalse(AdReader().read("A", "LFM хіл 71-81", 0.0).fits(76, "support", 5))

    def test_it_fights_as_it_did(self):
        finder = PartyFinder(persona(), random.Random(3))
        status = {"name": "Me", "level": 76, "class_id": 116, "time": 1000.0, "party_leader": "Lead", "directives": [],
                  "party": [{"name": "Lead", "class_id": 90, "level": 76, "leader": True, "distance": 100}]}
        finder.told(status, "support")
        finder.state = PLAYING
        mode = next(o for o in finder.step(1000.0) if not isinstance(o, Say) and o["kind"] == "party_play")
        self.assertEqual(mode["args"]["role"], "dps")


if __name__ == "__main__":
    unittest.main()
