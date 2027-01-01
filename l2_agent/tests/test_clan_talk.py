"""
The clan talk of the agents: the words of recruiting and what a reader makes of them, and one agent's side of it
(:class:`~l2_agent.society.clan_talk.ClanTalk`): ads, requests, invitations, goodbyes, ranks.

    python -m unittest tests.test_clan_talk
"""

import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent.clan.memory import ClanMemory
from l2_agent.clan.recruit import AD, ASK, NO, OFFER, SEEK, YES, Recruiter, read, read_need, read_put
from l2_agent.market.places import MARKETS
from l2_agent.mind.port import append_line
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.society.clan_talk import ClanTalk
from l2_agent.society.party_finder import Say
from l2_agent.society.society import Society, _same_clan
from l2_agent.society.style import ukrainian
from l2_agent.store import file_record
from l2_client import packets

NOW = 1.7e9
GIRAN = [MARKETS["Giran"].x, MARKETS["Giran"].y, MARKETS["Giran"].z]


def persona(**values) -> Persona:
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


JOINER = dict(social=0.9, teamplay=0.9, extraversion=0.8)
LONER = dict(social=0.1, teamplay=0.1, extraversion=0.2)
BOSS = dict(status=0.95, extraversion=0.9, conscientiousness=0.8, teamplay=0.8, social=0.7)


def status(name, level=25, clan=None, clan_self=None, players=(), position=None, at=NOW, **more) -> dict:
    return {"name": name, "level": level, "class_id": 0, "time": at, "clan": clan, "position": position or GIRAN,
            "clan_self": {"can_join": True, **(clan_self or {})},
            "players": [{"name": p, "clan": in_clan, "distance": 100} for p, in_clan in players], **more}


WOLVES = {"id": 7, "name": "Wolves", "leader": "Aldric", "level": 1, "reputation": 0, "members": 3, "online": 2,
          "ally": ""}


def leader_self(**more) -> dict:
    return {"leader": True, "may_invite": True, "may_expel": True, "room": 5, "since": NOW - 86400.0, "recruits": True,
            "charter": {"kind": "progress", "min_level": 20, "academy": True, "wants_hall": False}, "units": {},
            "members": [], **more}


class WordsTest(unittest.TestCase):
    """Every line the agents write is read back as what it means, and is Ukrainian."""

    def setUp(self):
        self.words = Recruiter(random.Random(1))

    def test_ads(self):
        for template in (*Recruiter.ADS, *Recruiter.ADS_ACADEMY):
            said = read(template.format(clan="IronGuard", level=20))
            self.assertEqual((said.kind, said.clan, said.level), (AD, "IronGuard", 20), template)
        self.assertTrue(read(self.words.ad("IronGuard", 20, academy=True)).academy)

    def test_requests(self):
        for template in Recruiter.SEEKS:
            said = read(template.format(level=24, role="хіл"))
            self.assertEqual((said.kind, said.level), (SEEK, 24), template)
        for template in Recruiter.ASKS:
            said = read(template.format(level=24, role="хіл"), whisper=True)
            self.assertEqual((said.kind, said.level), (ASK, 24), template)
        for template in Recruiter.OFFERS:
            said = read(template.format(clan="IronGuard"), whisper=True)
            self.assertEqual((said.kind, said.clan), (OFFER, "IronGuard"), template)

    def test_answers(self):
        for kind in ("TAKES", "TAKES_AT", "TAKES_ACADEMY", "GLAD"):
            for template in getattr(Recruiter, kind):
                said = read(template.format(town="Giran", level=20, role="хіл"), whisper=True, answer=True)
                self.assertEqual(said and said.kind, YES, template)
        for kind in ("NO_LEVEL", "NO_ROOM", "NO_THANKS"):
            for template in getattr(Recruiter, kind):
                said = read(template.format(level=20), whisper=True, answer=True)
                self.assertEqual(said and said.kind, NO, template)

    def test_players_lines(self):
        self.assertEqual(read("klan Wolves nabyraje 30+").clan, "Wolves")  # translit
        self.assertEqual(read("vizmit v klan 31 tank").kind, SEEK)
        self.assertEqual(read("КЛАН Hawks шукає активних 40+").level, 40)

    def test_other_lines_are_not_about_clans(self):
        for line in ("продам меч", "збираю паті в Ruins of Agony 22-28", "хто в клані головний?", "привіт", "+"):
            self.assertIsNone(read(line), line)
            self.assertIsNone(read(line, whisper=True), line)

    def test_all_lines_are_ukrainian(self):
        for kind in (k for k in dir(Recruiter) if k.isupper()):
            for template in getattr(Recruiter, kind):
                self.assertTrue(ukrainian(template), template)


class TalkTest(unittest.TestCase):
    """One agent in the clan talk: the way in, the answers, the leader's part."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.attitudes: dict[str, dict[str, float]] = {}

    def talk(self, name: str, who: dict, seed: int = 1) -> ClanTalk:
        talk = ClanTalk(persona(**who), random.Random(seed),
                        ClanMemory(name, file_record(Path(self.folder.name) / f"{name}.heard.json")))
        talk.persona_name = name
        self.attitudes[name] = {}
        return talk

    def tell(self, talk: ClanTalk, state: dict) -> None:
        talk.told(state, lambda other: self.attitudes[state["name"]].get(other, 0.0))

    @staticmethod
    def chat(speaker: str, text: str, channel: str = "shout") -> dict:
        return {"kind": "chat", "name": speaker, "channel": channel, "text": text}

    @staticmethod
    def split(out: list) -> tuple[list[Say], list[dict]]:
        says = [o for o in out if isinstance(o, Say)]
        commands = [o for o in out if not isinstance(o, Say)] + [c for s in says for c in s.then]
        return says, commands

    def test_another_character_of_the_player_does_not_greet_the_clan(self):
        """2027-01-01: two characters a minute old said hello in the clan of the main one."""
        for name, greets in (("Mira", True), ("Neri", False)):
            said = []
            for seed in range(30):
                talk = self.talk("Mira", JOINER, seed)
                self.tell(talk, status("Mira", 25, WOLVES, {"leader": False}))
                talk.event({"kind": "agent_started", "account": "x", "name": name}, NOW)
                said += [s for s in self.split(talk.step(NOW + 60.0))[0] if s.channel == "clan"]
            self.assertEqual(bool(said), greets, name)

    def test_ad_request_promise_invitation(self):
        """The whole way in: an ad, a whisper, "беремо", the invitation when they meet, the yes."""
        boss, seeker = self.talk("Aldric", BOSS), self.talk("Mira", JOINER)
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self()))
        self.tell(seeker, status("Mira", 25, position=[0, 0, 0]))
        says, _ = self.split(boss.step(NOW))
        ad = next(s for s in says if s.channel == "shout")
        self.assertEqual(read(ad.text).clan, "Wolves")
        # the seeker reads the ad and whispers the recruiter
        self.assertTrue(seeker.event(self.chat("Aldric", ad.text), NOW + 1))
        says, _ = self.split(seeker.step(NOW + 2))
        ask = next(s for s in says if s.channel == "whisper")
        self.assertEqual((ask.to, read(ask.text, whisper=True).kind), ("Aldric", ASK))
        # the recruiter takes it and waits at the market; the seeker goes there
        self.assertTrue(boss.event(self.chat("Mira", ask.text, "whisper"), NOW + 5))
        says, commands = self.split(boss.step(NOW + 6))
        yes = next(s for s in says if s.to == "Mira")
        self.assertEqual(read(yes.text, whisper=True, answer=True).kind, YES)
        self.assertEqual([c["kind"] for c in commands], ["to_market"])
        self.assertTrue(seeker.event(self.chat("Aldric", yes.text, "whisper"), NOW + 8))
        says, commands = self.split(seeker.step(NOW + 9))
        self.assertEqual([(c["kind"], c["args"]["town"]) for c in commands], [("to_market", "Giran")])
        # they meet: the invitation, once in a while, and the answer before the server takes it back
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(), players=[("Mira", False)], at=NOW + 60))
        _, commands = self.split(boss.step(NOW + 60))
        self.assertEqual(commands, [{"kind": "clan_invite", "args": {"player": "Mira", "unit": packets.PLEDGE_MAIN},
                                     "why": "promised Mira a place"}])
        self.assertEqual(self.split(boss.step(NOW + 61))[1], [])
        seeker.event({"kind": "clan_invite", "name": "Aldric", "clan": "Wolves"}, NOW + 62)
        self.tell(seeker, status("Mira", 25, clan_self={"invite": {"clan": "Wolves", "by": 1}}, at=NOW + 62))
        self.assertEqual(self.split(seeker.step(NOW + 63))[1], [])  # it reads the window first
        _, commands = self.split(seeker.step(NOW + 71))
        self.assertEqual((commands[0]["kind"], commands[0]["args"]), ("clan_answer", {"accept": True}))

    def test_invitation_before_the_words(self):
        """It asked, and the invitation comes before "беремо" is typed: yes (seen live 2026-12-27)."""
        seeker = self.talk("Mira", JOINER)
        self.tell(seeker, status("Mira", 25))
        seeker.event(self.chat("Aldric", "Клан Wolves набирає людей 10+, пишіть в пм"), NOW)
        seeker.step(NOW + 1)
        self.assertEqual(seeker.waiting["Aldric"].what, "ask")
        seeker.choice.accepts = lambda clan, attitude, expected=False: expected
        self.tell(seeker, status("Mira", 25, clan_self={"invite": {"clan": "Wolves", "by": 1}}, at=NOW + 3))
        seeker.event({"kind": "clan_invite", "name": "Aldric", "clan": "Wolves"}, NOW + 3)
        _, commands = self.split(seeker.step(NOW + 13))
        self.assertEqual((commands[0]["kind"], commands[0]["args"]), ("clan_answer", {"accept": True}))

    def test_one_invitation_at_a_time_after_the_words(self):
        """The server drops an invitation while another is open: one after the other, and not before the promise."""
        boss = self.talk("Aldric", BOSS)
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(), players=[("Mira", False), ("Pip", False)]))
        for name in ("Mira", "Pip"):
            boss.event(self.chat(name, "візьміть в клан, 30 маг", "whisper"), NOW)
        when = {}
        for t in range(1, 40):
            self.tell(boss, status("Aldric", 40, WOLVES, leader_self(), players=[("Mira", False), ("Pip", False)],
                                   at=NOW + t))
            for c in self.split(boss.step(NOW + t))[1]:
                if c["kind"] == "clan_invite":
                    when.setdefault(c["args"]["player"], t)
        self.assertEqual(sorted(when), ["Mira", "Pip"])
        self.assertGreaterEqual(min(when.values()), 10)
        self.assertGreaterEqual(abs(when["Mira"] - when["Pip"]), 17)

    def test_loner_declines_a_stranger_politely(self):
        loner = self.talk("Odo", LONER)
        self.tell(loner, status("Odo", clan_self={"invite": {"clan": "Wolves", "by": 1}}))
        loner.event({"kind": "clan_invite", "name": "Aldric", "clan": "Wolves"}, NOW)
        says, commands = self.split(loner.step(NOW + 10))
        self.assertEqual(commands[0]["args"], {"accept": False})
        self.assertEqual((says[0].to, read(says[0].text, whisper=True, answer=True).kind), ("Aldric", NO))
        self.tell(loner, status("Odo", at=NOW + 5000))
        self.assertEqual(loner.step(NOW + 5000), [])  # and it never looks for a clan itself

    def test_no_place_below_the_clans_level(self):
        boss = self.talk("Aldric", BOSS)
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self()))
        boss.event(self.chat("Pip", "візьміть в клан, 12 маг", "whisper"), NOW)
        says, commands = self.split(boss.step(NOW + 1))
        refusal = next(s for s in says if s.to == "Pip")
        self.assertIn("20", refusal.text)
        self.assertEqual(read(refusal.text, whisper=True, answer=True).kind, NO)
        self.assertNotIn("Pip", boss.promised)

    def test_low_level_goes_to_the_academy(self):
        boss = self.talk("Aldric", BOSS)
        me = leader_self(units={str(packets.PLEDGE_ACADEMY): 20})
        self.tell(boss, status("Aldric", 60, {**WOLVES, "level": 5}, me))
        boss.event(self.chat("Pip", "візьміть в клан, 12 маг", "whisper"), NOW)
        boss.step(NOW + 1)
        self.assertEqual(boss.promised["Pip"][0], packets.PLEDGE_ACADEMY)

    def test_who_says_yes_to_a_call_goes_by_its_level(self):
        """Nobody's level is seen from outside: a yes names it, or the recruiter asks."""
        def boss_calling(units):
            boss = self.talk("Aldric", BOSS)
            me = leader_self(units=units)
            self.tell(boss, status("Aldric", 60, {**WOLVES, "level": 5}, me, players=[("Pip", False)]))
            boss._call("Pip", NOW)
            boss.step(NOW)
            return boss

        academy = {str(packets.PLEDGE_ACADEMY): 20}
        boss = boss_calling(academy)
        boss.event(self.chat("Pip", "о, давай! я 32 дд", "whisper"), NOW + 5)
        self.assertEqual(boss.promised["Pip"][0], packets.PLEDGE_ACADEMY)
        boss = boss_calling(academy)
        boss.event(self.chat("Pip", "так, хочу. 45 дд", "whisper"), NOW + 5)
        self.assertEqual(boss.promised["Pip"][0], packets.PLEDGE_MAIN)
        boss = boss_calling(academy)
        boss.event(self.chat("Pip", "давай", "whisper"), NOW + 5)
        self.assertNotIn("Pip", boss.promised)
        self.assertIn("рівень", self.split(boss.step(NOW + 6))[0][-1].text)
        self.assertTrue(boss.event(self.chat("Pip", "33", "whisper"), NOW + 15))
        self.assertEqual(boss.promised["Pip"][0], packets.PLEDGE_ACADEMY)
        boss = boss_calling({})  # no academy: a yes is enough
        boss.event(self.chat("Pip", "давай", "whisper"), NOW + 5)
        self.assertEqual(boss.promised["Pip"][0], packets.PLEDGE_MAIN)

    def test_leader_of_an_alliance_invites_a_clan_it_knows(self):
        boss = self.talk("Aldric", BOSS)
        me = leader_self(ally_leads=True, recruits=False)
        allied = {**WOLVES, "level": 5, "ally": "Dawn"}
        self.tell(boss, status("Aldric", 60, allied, me, players=[("Bran", True)]))
        self.assertNotIn("ally_invite", [c["kind"] for c in self.split(boss.step(NOW))[1]])
        boss.event(self.chat("Bran", "Набір у клан Hawks, 20+, пм", "shout"), NOW + 1)
        says, commands = self.split(boss.step(NOW + 2))
        self.assertIn(("ally_invite", {"player": "Bran"}), [(c["kind"], c["args"]) for c in commands])
        self.assertTrue(any(s.to == "Bran" and "Dawn" in s.text for s in says))
        self.assertNotIn("ally_invite", [c["kind"] for c in self.split(boss.step(NOW + 30))[1]])

    def test_member_without_the_right_does_not_recruit(self):
        member = self.talk("Kael", BOSS)
        self.tell(member, status("Kael", 30, WOLVES, {"leader": False, "may_invite": False, "room": 5}))
        self.assertFalse(member.event(self.chat("Pip", "візьміть в клан, 30 маг", "whisper"), NOW))
        self.assertEqual(member.step(NOW + 1), [])

    def test_officer_names_the_level_of_the_clans_ad(self):
        """A member with the right to invite writes no ad until it heard the clan's, then names the same level."""
        officer = self.talk("Kael", BOSS)
        self.assertTrue(officer.leaning.officer)
        own = {"leader": False, "may_invite": True, "room": 5, "recruits": True}
        self.tell(officer, status("Kael", 30, WOLVES, own))
        for minute in range(0, 600, 10):
            self.tell(officer, status("Kael", 30, WOLVES, own, at=NOW + 60 * minute))
            self.assertEqual([s for s in self.split(officer.step(NOW + 60 * minute))[0] if s.channel == "shout"], [])
        later = NOW + 36000
        self.tell(officer, status("Kael", 30, WOLVES, own, at=later))
        officer.event(self.chat("Aldric", Recruiter(random.Random(2)).ad("Wolves", 29)), later)
        self.assertEqual(self.split(officer.step(later + 1))[0], [])  # the leader has just called
        ads = []
        for minute in range(10, 600, 10):
            self.tell(officer, status("Kael", 30, WOLVES, own, at=later + 60 * minute))
            ads += [s for s in self.split(officer.step(later + 60 * minute))[0] if s.channel == "shout"]
        self.assertTrue(ads)
        self.assertEqual({read(s.text).level for s in ads}, {29})

    def test_leader_calls_the_clan_and_a_member_takes_the_call(self):
        boss, member = self.talk("Aldric", BOSS), self.talk("Mira", JOINER)
        wolves = {**WOLVES, "online": 3}
        call = {"kind": "adena", "amount": 1850000, "level": 2, "item": 0}
        self.tell(boss, status("Aldric", 40, wolves, leader_self(call=call, recruits=False)))
        says, _ = self.split(boss.step(NOW))
        line = next(s for s in says if s.channel == "clan")
        self.assertEqual(read_need(line.text), {**call, "amount": 1900000})  # as players write it: 1.9кк
        self.assertEqual([s for s in self.split(boss.step(NOW + 600))[0] if s.channel == "clan"], [])  # not again soon
        self.tell(member, status("Mira", 30, wolves, {"leader": False}))
        self.assertTrue(member.event(self.chat("Aldric", line.text, "clan"), NOW + 1))
        says, commands = self.split(member.step(NOW + 2))
        self.assertEqual([(c["kind"], c["args"]) for c in commands], [("clan_call", {**call, "amount": 1900000})])
        self.assertTrue(all(s.channel == "clan" for s in says))
        # a call of somebody who is not the leader, and other words of the leader, are no call
        self.assertFalse(member.event(self.chat("Kael", line.text, "clan"), NOW + 3))
        self.assertFalse(member.event(self.chat("Aldric", "всім привіт", "clan"), NOW + 4))
        # the thing for the third level
        item = {"kind": "item", "amount": 1, "level": 3, "item": 1419}
        self.tell(boss, status("Aldric", 40, wolves, leader_self(call=item, recruits=False), at=NOW + 10))
        line = next(s for s in self.split(boss.step(NOW + 10))[0] if s.channel == "clan")
        self.assertEqual(read_need(line.text), item)
        # who joins after the call hears it too, before the three hours are over
        boss.event({"kind": "clan_changed", "joined": ["Newt"], "left": []}, NOW + 20)
        self.split(boss.step(NOW + 21))
        self.tell(boss, {**boss._status, "time": NOW + 1000})
        self.assertTrue([s for s in self.split(boss.step(NOW + 1000))[0] if read_need(s.text)])
        # nobody else online: the leader does not talk to itself
        alone = self.talk("Bran", BOSS)
        self.tell(alone, status("Bran", 40, {**WOLVES, "leader": "Bran", "online": 1}, leader_self(call=call, recruits=False)))
        self.assertEqual([s for s in self.split(alone.step(NOW))[0] if s.channel == "clan"], [])

    def test_a_clan_without_a_warehouse_collects_by_trade(self):
        boss, member = self.talk("Aldric", BOSS), self.talk("Mira", JOINER)
        young = {**WOLVES, "level": 0, "online": 3}
        call = {"kind": "adena", "amount": 350000, "level": 1, "item": 0}
        self.tell(boss, status("Aldric", 30, young, leader_self(call=call, recruits=False)))
        line = next(s for s in self.split(boss.step(NOW))[0] if s.channel == "clan")
        self.assertIn("трейд", line.text)
        self.assertNotIn("склад клану", line.text)
        self.assertEqual(read_need(line.text), call)
        for text in Recruiter.NEEDS_ADENA_HAND:
            said = text.format(level=1, amount="350к")
            self.assertEqual(read_need(said), call, said)
            self.assertFalse(read_put(said), said)
        # the member sees the leader: it opens a trade, puts the adena in when the leader took it, and notes its gift
        self.tell(member, status("Mira", 30, young, {"leader": False, "hand": 40000}, players=[("Aldric", "Wolves")]))
        _, commands = self.split(member.step(NOW + 5))
        self.assertEqual([(c["kind"], c["args"]) for c in commands], [("trade_open", {"player": "Aldric"})])
        self.assertEqual(self.split(member.step(NOW + 30))[1], [])  # one offer at a time
        member.event({"kind": "trade_changed", "own": [], "player": "Stranger"}, NOW + 7)  # a deal on the market
        self.assertEqual(self.split(member.step(NOW + 30))[1], [])
        member.event({"kind": "trade_changed", "own": [], "player": "Aldric"}, NOW + 8)
        _, commands = self.split(member.step(NOW + 31))
        self.assertEqual([(c["kind"], c["args"]) for c in commands],
                         [("trade_add", {"item_id": 57, "count": 40000}), ("trade_confirm", {})])
        member.event({"kind": "trade_done", "done": True}, NOW + 32)  # both pressed OK: only now it is given
        self.assertEqual([c["args"] for c in self.split(member.step(NOW + 33))[1]], [{"step": "handed", "adena": 40000}])
        self.tell(member, status("Mira", 30, young, {"leader": False, "hand": 40000}, players=[("Aldric", "Wolves")],
                                 at=NOW + 126))
        self.assertEqual(self.split(member.step(NOW + 126))[1], [])  # the status does not know of the gift yet
        # a trade that did not open is offered again soon, one that was broken off is no gift
        again = self.talk("Mira", JOINER)
        self.tell(again, status("Mira", 30, young, {"leader": False, "hand": 40000}, players=[("Aldric", "Wolves")]))
        self.assertEqual(len(self.split(again.step(NOW))[1]), 1)
        again.event({"kind": "directive_failed", "what": "trade_open"}, NOW + 10)
        again.event({"kind": "trade_changed", "own": [], "player": "Aldric"}, NOW + 11)
        self.assertEqual(self.split(again.step(NOW + 12))[1], [])
        self.assertEqual([c["kind"] for c in self.split(again.step(NOW + 56))[1]], ["trade_open"])
        again.event({"kind": "trade_changed", "own": [], "player": "Aldric"}, NOW + 57)
        again.step(NOW + 57)
        again.event({"kind": "trade_done", "done": False}, NOW + 58)
        self.assertEqual(self.split(again.step(NOW + 59))[1], [])
        # no leader in sight, or a fight: no trade
        far = self.talk("Kael", JOINER)
        self.tell(far, status("Kael", 30, young, {"leader": False, "hand": 40000}))
        self.assertEqual(self.split(far.step(NOW + 5))[1], [])
        self.tell(far, status("Kael", 30, young, {"leader": False, "hand": 40000}, players=[("Aldric", "Wolves")],
                              play="fight"))
        self.assertEqual(self.split(far.step(NOW + 6))[1], [])

    def test_a_member_asks_where_the_leader_is_and_they_meet_on_the_market(self):
        """2026-12-28: the leader called and went hunting, and no member saw it again."""
        boss, member = self.talk("Aldric", BOSS), self.talk("Mira", JOINER)
        young = {**WOLVES, "level": 0, "online": 3}
        call = {"kind": "adena", "amount": 350000, "level": 1, "item": 0}
        gives = {"leader": False, "hand": 40000, "leader_online": True}
        people = [{"name": "Aldric"}, {"name": "Mira"}]
        self.tell(member, status("Mira", 30, young, gives, position=[0, 0, 0]))
        self.assertEqual(member.step(NOW), [])  # from the wilds it does not ask
        self.tell(member, status("Mira", 30, young, gives))
        ask, = self.split(member.step(NOW + 1))[0]
        self.assertEqual((ask.channel, ask.to), ("whisper", "Aldric"))
        self.assertEqual(member.step(NOW + 60), [])  # once
        # the leader is out hunting: it goes to town, and writes when it is there
        self.tell(boss, status("Aldric", 30, young, leader_self(call=call, recruits=False, members=people), position=[0, 0, 0]))
        self.assertFalse(boss.event(self.chat("Stranger", ask.text, "whisper"), NOW + 2))
        self.assertTrue(boss.event(self.chat("Mira", ask.text, "whisper"), NOW + 2))
        says, commands = self.split(boss.step(NOW + 3))
        going = next(s for s in says if s.to == "Mira")
        self.assertEqual([c["kind"] for c in commands], ["to_market", "take_break"])
        self.assertTrue(member.event(self.chat("Aldric", going.text, "whisper"), NOW + 4))
        self.assertEqual([c["kind"] for c in self.split(member.step(NOW + 5))[1]], ["take_break"])  # no town named yet: it waits
        self.tell(boss, status("Aldric", 30, young, leader_self(call=call, recruits=False, members=people)))
        says, commands = self.split(boss.step(NOW + 6))
        here = next(s for s in says if s.to == "Mira")
        self.assertEqual([c["kind"] for c in commands], ["to_market", "take_break"])
        self.assertEqual([s for s in boss.step(NOW + 7) if isinstance(s, Say) and s.to], [])
        self.assertTrue(member.event(self.chat("Aldric", here.text, "whisper"), NOW + 8))
        _, commands = self.split(member.step(NOW + 9))
        self.assertEqual([(c["kind"], c["args"]) for c in commands],
                         [("to_market", {"town": "Giran"}), ("take_break", {"min": 1.0})])
        # a leader in a party puts it off: nobody waits for it
        for text in Recruiter.HAND_LATER:
            self.assertTrue(member.event(self.chat("Aldric", text, "whisper"), NOW + 10))
            self.assertEqual(member.step(NOW + 11), [])

    def test_the_words_about_handing_over_are_read(self):
        from l2_agent.clan.recruit import read_hand
        from l2_agent.market.places import town_in
        from l2_agent.society.router import skeleton
        for text in Recruiter.HAND_WHERE:
            self.assertTrue(read_hand(text), text)
        for text in Recruiter.HAND_HERE:
            self.assertEqual(town_in(skeleton(text.format(town="Giran"))), "Giran", text)
        for text in (*Recruiter.HAND_GOING, *Recruiter.HAND_LATER, *Recruiter.HAND_HERE, *Recruiter.NEEDS_ADENA_HAND):
            self.assertFalse(read_hand(text), text)
        for text in (*Recruiter.HAND_GOING, *Recruiter.HAND_LATER):
            self.assertFalse(town_in(skeleton(text)), text)

    def test_member_tells_of_its_gift_and_the_leader_goes_to_look(self):
        boss, member = self.talk("Aldric", BOSS), self.talk("Mira", JOINER)
        wolves = {**WOLVES, "online": 3}
        for gift, words in (({"adena": 541000, "item": 0, "at": NOW - 5}, "541к"),
                            ({"adena": 0, "item": 1419, "at": NOW + 5}, "Blood Mark")):
            self.tell(member, status("Mira", 30, wolves, {"leader": False, "gift": gift}, at=NOW + 10))
            line = next(s for s in self.split(member.step(NOW + 10))[0] if s.channel == "clan")
            self.assertIn(words, line.text)
            self.assertIsNone(read_need(line.text))
            self.assertEqual(self.split(member.step(NOW + 11))[0], [])  # once
            self.tell(boss, status("Aldric", 40, wolves, leader_self(recruits=False), at=NOW + 10))
            self.assertTrue(boss.event(self.chat("Mira", line.text, "clan"), NOW + 12))
            says, commands = self.split(boss.step(NOW + 13))
            self.assertIn("clan_put", [c["kind"] for c in commands])
            self.assertTrue(any("Mira" in s.text for s in says))
        for text in (*Recruiter.WILL_GIVE, *Recruiter.WILL_HUNT, *Recruiter.THANKS):
            self.assertFalse(read_put(text), text)

    def test_friend_without_a_clan_is_called(self):
        boss = self.talk("Aldric", BOSS)
        self.attitudes["Aldric"] = {"Seliora": 0.6, "Stranger": 0.0}
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(),
                               players=[("Seliora", False), ("Stranger", False), ("Rival", True)]))
        says, _ = self.split(boss.step(NOW))
        call = next(s for s in says if s.channel == "whisper")
        self.assertEqual((call.to, read(call.text, whisper=True).kind), ("Seliora", OFFER))
        # the same goes for a real player: "давай" promises it a place
        self.assertTrue(boss.event(self.chat("Seliora", "о, давай!", "whisper"), NOW + 5))
        self.assertIn("Seliora", boss.promised)

    def test_stranger_in_town_is_called_by_one_of_the_clan(self):
        boss = self.talk("Aldric", BOSS)
        near = [("Stranger", False), ("Trader", False), ("Rival", True)]
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(), players=near, shops=[{"name": "Trader"}]))
        calls = [s.to for t in range(0, 1300, 20) for s in self.steps(boss, near, NOW + t) if s.channel == "whisper"]
        self.assertEqual(calls, ["Stranger"])  # once, and nobody that sits in a store
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(), players=near, position=[0, 0, 0]))
        self.assertEqual([s for s in self.split(boss.step(NOW + 5000))[0] if s.channel == "whisper"], [])  # no town

    def steps(self, talk, near, now) -> list:
        self.tell(talk, status("Aldric", 40, WOLVES, leader_self(), players=near, shops=[{"name": "Trader"}], at=now))
        return self.split(talk.step(now))[0]

    def test_a_seeker_is_called_by_the_leader_not_by_the_whole_clan(self):
        me = {**leader_self(leader=False), "members": [{"name": "Aldric", "online": True}]}
        heard = self.chat("Seeker", "шукаю клан, 30 хіл", "shout")
        for online, calls in ((True, 0), (False, 1)):
            me["members"][0]["online"] = online
            officer = self.talk("Bran", BOSS, seed=3)
            self.tell(officer, status("Bran", 40, WOLVES, me))
            officer.event(heard, NOW)
            self.assertEqual(len([s for s in self.split(officer.step(NOW + 1))[0] if s.to == "Seeker"]), calls)

    def test_called_player_answers_by_its_nature(self):
        joiner, loner = self.talk("Mira", JOINER), self.talk("Odo", LONER, seed=4)
        for talk, name in ((joiner, "Mira"), (loner, "Odo")):
            self.tell(talk, status(name))
            self.assertTrue(talk.event(self.chat("Aldric", "привіт, не хочеш до нас у клан Wolves?", "whisper"), NOW))
        self.assertEqual(read(self.split(joiner.step(NOW + 1))[0][0].text, whisper=True, answer=True).kind, YES)
        self.assertEqual(read(self.split(loner.step(NOW + 1))[0][0].text, whisper=True, answer=True).kind, NO)
        self.assertIn("Wolves", joiner.expected)

    def test_hello_welcome_and_goodbye(self):
        member = self.talk("Mira", JOINER)
        me = {"leader": False, "may_invite": False, "room": 5, "since": NOW - 5 * 86400.0, "quiet_s": 0}
        self.tell(member, status("Mira", 25, WOLVES, me))
        member.event({"kind": "clan_joined", **WOLVES}, NOW)
        says, _ = self.split(member.step(NOW + 1))
        self.assertEqual([s.channel for s in says], ["clan"])
        # a clan where nobody has been for a week: a goodbye, then it leaves
        self.tell(member, status("Mira", 25, WOLVES, {**me, "quiet_s": 7 * 86400.0}, at=NOW + 1000))
        says, commands = self.split(member.step(NOW + 1000))
        self.assertEqual(says[0].channel, "clan")
        self.assertEqual((commands[0]["kind"], commands[0]["args"]), ("clan_leave", {"reason": "quiet"}))
        self.tell(member, status("Mira", 25, WOLVES, {**me, "quiet_s": 7 * 86400.0}, at=NOW + 2000))
        self.assertEqual(member.step(NOW + 2000), [])  # said once

    def test_leader_gives_ranks_and_lets_the_gone_go(self):
        boss = self.talk("Aldric", BOSS)
        self.attitudes["Aldric"] = {"Mira": 0.4, "Kael": -0.8}
        members = [{"name": "Aldric", "level": 40, "online": True, "grade": 0, "unit": 0, "seen": NOW},
                   {"name": "Mira", "level": 30, "online": True, "grade": 0, "unit": 0, "seen": NOW},
                   {"name": "Kael", "level": 30, "online": True, "grade": 0, "unit": 0, "seen": NOW},
                   {"name": "Odo", "level": 30, "online": False, "grade": 0, "unit": 0, "seen": NOW - 90 * 86400.0}]
        boss.first_seen = {"Mira": NOW - 10 * 86400.0, "Kael": NOW, "Odo": NOW}
        self.tell(boss, status("Aldric", 40, WOLVES, leader_self(room=0, members=members, recruits=False),
                               position=[0, 0, 0]))
        _, commands = self.split(boss.step(NOW))
        by_kind = {c["kind"]: c["args"] for c in commands}
        self.assertEqual(by_kind["clan_rank"]["player"], "Mira")
        self.assertIn(by_kind["clan_rank"]["grade"], (1, 2))
        self.assertIn(by_kind["clan_expel"]["player"], ("Kael", "Odo"))

    def test_alliance_invitation(self):
        boss = self.talk("Aldric", BOSS)
        self.tell(boss, status("Aldric", 60, WOLVES, leader_self(recruits=False)))
        boss.event({"kind": "ally_invite", "name": "Rhea", "ally": "Dawn"}, NOW)
        _, commands = self.split(boss.step(NOW + 10))
        self.assertIn({"kind": "ally_answer", "args": {"accept": True}, "why": "alliance of Rhea"}, commands)

    def test_stale_status_says_nothing(self):
        boss = self.talk("Aldric", BOSS)
        self.tell(boss, {**status("Aldric", 40, WOLVES, leader_self()), "time": NOW - 600.0})
        self.assertEqual(boss.step(NOW), [])


class SocietyTest(unittest.TestCase):
    """The society carries the clan talk: from the mind's files of two agents to the commands it writes them."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.now = NOW
        for name, who in (("Aldric", BOSS), ("Mira", JOINER)):
            (self.root / "mind" / name).mkdir(parents=True)
            (self.root / "mind" / name / "events.jsonl").write_text("")
            (self.root / "persona").mkdir(exist_ok=True)
            who = persona(**who)
            (self.root / "persona" / f"{name}.json").write_text(json.dumps({"traits": who.traits, "motives": who.motives}))
        self.write("Aldric", status("Aldric", 40, WOLVES, leader_self()))
        self.write("Mira", status("Mira", 25, position=[0, 0, 0]))
        self.society = Society(["Aldric", "Mira"], rng=random.Random(1), root=self.root / "mind",
                               social_dir=self.root / "social", persona_dir=self.root / "persona", clans=True,
                               clan_dir=self.root / "clan")

    def write(self, name: str, state: dict) -> None:
        (self.root / "mind" / name / "status.json").write_text(json.dumps({**state, "account": name}))

    def event(self, agent: str, /, **fields) -> None:
        append_line(self.root / "mind" / agent / "events.jsonl", {"id": 1, "time": self.now, **fields})

    def run_for(self, seconds: int) -> None:
        for _ in range(seconds):
            self.now += 1.0
            for name in ("Aldric", "Mira"):
                state = json.loads((self.root / "mind" / name / "status.json").read_text())
                self.write(name, {**state, "time": self.now})
            self.society.step(self.now)

    def commands(self, name: str) -> list[dict]:
        path = self.root / "mind" / name / "commands.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def test_ad_and_request_go_through_the_society(self):
        self.run_for(15)
        ad = next(c for c in self.commands("Aldric") if c["kind"] == "say")
        self.assertEqual((ad["args"]["channel"], read(ad["args"]["text"]).clan), ("shout", "Wolves"))
        self.event("Mira", kind="chat", name="Aldric", channel="shout", text=ad["args"]["text"])
        self.run_for(15)
        ask = next(c for c in self.commands("Mira") if c["kind"] == "say")
        self.assertEqual((ask["args"]["channel"], ask["args"]["to"]), ("whisper", "Aldric"))
        self.event("Aldric", kind="chat", name="Mira", channel="whisper", text=ask["args"]["text"])
        self.run_for(15)
        kinds = [c["kind"] for c in self.commands("Aldric")]
        self.assertEqual(kinds.count("say"), 2)  # the ad and "беремо"
        self.assertIn("Mira", self.society.links[0].clan_talk.promised)

    def test_who_waits_for_a_first_directive_is_set_free(self):
        """2026-12-27: after three hours offline 19 of 19 clan members stood in \"hold\" for good."""
        def waits(id_):
            state = json.loads((self.root / "mind" / "Mira" / "status.json").read_text())
            self.write("Mira", {**state, "directives": [{"id": id_, "kind": "hold", "args": {}}]})

        def freed():
            return sum(c["kind"] == "free" for c in self.commands("Mira"))

        waits("c17")  # a player told it to wait
        self.run_for(5)
        self.assertEqual(freed(), 0)
        waits("default")
        self.run_for(20)
        self.assertEqual(freed(), 1)
        self.assertEqual([c for c in self.commands("Aldric") if c["kind"] == "free"], [])

    def test_a_word_of_several_lines_is_said_to_the_end(self):
        """2026-12-27: of the leader's four lines about the herbs the clan read three."""
        self.run_for(1)
        talk = self.society.links[0].clan_talk
        for i in range(6):
            talk._say("clan", f"line {i}")
        self.run_for(40)
        said = [c["args"]["text"] for c in self.commands("Aldric") if c["kind"] == "say" and c["args"]["channel"] == "clan"]
        self.assertEqual([text for text in said if text.startswith("line")], [f"line {i}" for i in range(6)])

    def test_clan_chat_reaches_only_the_clan(self):
        self.assertTrue(_same_clan(*self.fellows(WOLVES, WOLVES)))
        self.assertFalse(_same_clan(*self.fellows(WOLVES, {**WOLVES, "name": "Hawks"})))
        self.assertFalse(_same_clan(*self.fellows(None, None)))

    @staticmethod
    def fellows(one, other):
        return SimpleNamespace(status={"clan": one}), SimpleNamespace(status={"clan": other})


if __name__ == "__main__":
    unittest.main()
