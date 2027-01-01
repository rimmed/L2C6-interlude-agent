"""
Who founds a clan, who joins one and who stays alone; what a member and a leader decide. No game in these: the
persona's leanings, the clan memory and the rules on top of them.

    python -m unittest tests.test_clan_choice
"""

import random
import tempfile
import unittest
from pathlib import Path

from l2_agent.clan.calendar import ClanCalendar, Duty
from l2_agent.clan.charter import KINDS, ClanCharter, clan_name
from l2_agent.clan.choice import SETTLES_S, ClanChoice
from l2_agent.clan.leader import ACADEMY, DEPUTY, MEMBER, OFFICER, TRUSTED, ClanLeader
from l2_agent.clan.leaning import OPEN, SEEKER, SOLO, ClanLeaning
from l2_agent.clan.memory import CREATE_WAIT_S, JOIN_WAIT_S, ClanMemory
from l2_agent.clan.state import ClanMember, ClanState
from l2_agent.persona import MOTIVES, TRAITS, Persona
from l2_agent.store import file_record
from l2_client import packets

DAY = 86400.0


def persona(**values) -> Persona:
    """A persona of the middle, with the named traits and motives set."""
    return Persona({t: values.get(t, 0.5) for t in TRAITS}, {m: values.get(m, 0.5) for m in MOTIVES})


def memory(folder: str, agent: str = "Aldric") -> ClanMemory:
    return ClanMemory(agent, file_record(Path(folder) / f"{agent}.json"))


def clan(level=1, members=(), units=()) -> ClanState:
    state = ClanState(clan_id=7, name="Wolves", leader="Aldric", level=level)
    for name, unit, online in members:
        state.members[name.lower()] = ClanMember(name, 30, 0, unit, online)
    state.units = {unit: {"name": "u", "leader": ""} for unit in units}
    return state


class LeaningTest(unittest.TestCase):
    """The three leanings of a persona and what they make of it."""

    def test_kinds(self):
        loner = ClanLeaning.of(persona(social=0.1, teamplay=0.1, extraversion=0.2))
        joiner = ClanLeaning.of(persona(social=0.9, teamplay=0.9, extraversion=0.8))
        self.assertEqual((loner.kind, ClanLeaning.of(persona()).kind, joiner.kind), (SOLO, OPEN, SEEKER))

    def test_founder_needs_both(self):
        boss = ClanLeaning.of(persona(status=0.95, extraversion=0.9, conscientiousness=0.8, teamplay=0.8, social=0.7))
        self.assertTrue(boss.founder and boss.officer)
        proud_loner = ClanLeaning.of(persona(status=0.95, conscientiousness=0.9, risk=0.9, social=0.05, teamplay=0.05,
                                             extraversion=0.3))
        self.assertFalse(proud_loner.founder)

    def test_shares_among_drawn_personas(self):
        """The shares the plan promised: about a quarter alone, a quarter seeking, few founders."""
        drawn = [ClanLeaning.of(Persona.draw(f"p{i}")) for i in range(1500)]
        share = lambda test: sum(1 for x in drawn if test(x)) / len(drawn)  # noqa: E731
        self.assertTrue(0.15 < share(lambda x: x.kind == SOLO) < 0.35)
        self.assertTrue(0.15 < share(lambda x: x.kind == SEEKER) < 0.35)
        self.assertTrue(0.02 < share(lambda x: x.founder) < 0.10)


class MemoryTest(unittest.TestCase):
    """What a player remembers of clans, kept in its file."""

    def test_kept_on_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            m = memory(folder)
            m.heard_ad("Wolves", "Mira", 20, 100.0)
            m.joined("Wolves", 200.0)
            m.gave(5000, 300.0)
            m.save()
            again = memory(folder)
            self.assertEqual((again.clans["Wolves"].recruiter, again.clans["Wolves"].min_level), ("Mira", 20))
            self.assertEqual((again.current["clan"], again.current["given"]), ("Wolves", 5000))

    def test_leaving_costs_a_day_and_an_opinion(self):
        with tempfile.TemporaryDirectory() as folder:
            m = memory(folder)
            m.joined("Wolves", 0.0)
            m.left("expelled", 1000.0)
            self.assertFalse(m.can_join(1000.0 + JOIN_WAIT_S - 1))
            self.assertTrue(m.can_join(1000.0 + JOIN_WAIT_S + 1))
            self.assertTrue(m.was_in("Wolves") and m.opinion("Wolves") <= -0.5)
            self.assertTrue(m.can_create(1001.0))  # only a leader whose clan is gone waits to found another

    def test_dissolved_leader_waits_to_found(self):
        with tempfile.TemporaryDirectory() as folder:
            m = memory(folder)
            m.joined("Wolves", 0.0)
            m.left("dissolved", 1000.0, leader=True)
            self.assertFalse(m.can_create(1000.0 + CREATE_WAIT_S - 1))

    def test_quiet_clan(self):
        with tempfile.TemporaryDirectory() as folder:
            m = memory(folder)
            self.assertEqual(m.watch(0, 100.0), 0.0)
            self.assertEqual(m.watch(0, 700.0), 600.0)
            self.assertEqual(m.watch(2, 800.0), 0.0)


class ChoiceTest(unittest.TestCase):
    """A player decides: take an invitation, ask, leave, give."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def choice(self, who: Persona) -> ClanChoice:
        return ClanChoice(ClanLeaning.of(who), memory(self.folder.name), random.Random(3))

    def test_invitation(self):
        loner = self.choice(persona(social=0.1, teamplay=0.1, extraversion=0.2))
        joiner = self.choice(persona(social=0.9, teamplay=0.9, extraversion=0.8))
        self.assertLess(loner.accept_chance("Wolves", 0.0), 0.1)
        self.assertGreater(joiner.accept_chance("Wolves", 0.0), 0.7)
        self.assertGreater(loner.accept_chance("Wolves", 0.5), loner.accept_chance("Wolves", 0.0))  # a friend asks
        self.assertEqual(loner.accept_chance("Wolves", 0.0, expected=True), 1.0)  # it asked for it itself

    def test_never_a_clan_it_hates_nor_within_the_waiting_time(self):
        joiner = self.choice(persona(social=0.9, teamplay=0.9, extraversion=0.8))
        joiner.memory.clan("Wolves").opinion = -0.5
        self.assertEqual(joiner.accept_chance("Wolves", 0.9), 0.0)
        joiner.memory.join_after = float("inf")
        self.assertEqual(joiner.accept_chance("Hawks", 0.9, expected=True), 0.0)

    def test_seeker_answers_a_fresh_ad_once(self):
        now = 1.7e9
        seeker = self.choice(persona(social=0.9, teamplay=0.9, extraversion=0.8))
        self.assertIsNone(seeker.asks(25, now))  # no ad heard
        seeker.memory.heard_ad("Wolves", "Mira", 30, now)
        self.assertIsNone(seeker.asks(25, now + 1))  # too low for it
        seeker.memory.heard_ad("Hawks", "Kael", 20, now)
        self.assertEqual(seeker.asks(25, now + 2), "Hawks")
        self.assertIsNone(seeker.asks(25, now + 100))  # not again so soon
        loner = self.choice(persona(social=0.1, teamplay=0.1, extraversion=0.2))
        loner.memory.heard_ad("Hawks", "Kael", 20, now)
        self.assertIsNone(loner.asks(25, now + 2))

    def test_leaves_a_dead_clan_later_when_loyal(self):
        loyal = self.choice(persona(agreeableness=0.9, conscientiousness=0.9, stability=0.9, honesty=0.9))
        fickle = ClanChoice(ClanLeaning(0.5, 0.5, 0.1), loyal.memory, random.Random(1))
        loyal.memory.joined("Wolves", 0.0)
        now = SETTLES_S + 30 * 3600.0
        self.assertIsNone(loyal.leaves(30 * 3600.0, 0.0, now))
        self.assertEqual(fickle.leaves(30 * 3600.0, 0.0, now), "quiet")
        self.assertEqual(loyal.leaves(0.0, -0.9, now), "angry")
        self.assertIsNone(fickle.leaves(30 * 3600.0, -0.9, 60.0))  # a new member gives the clan a chance

    def test_gift(self):
        member = self.choice(persona(agreeableness=0.8, conscientiousness=0.8, social=0.8, teamplay=0.8))
        self.assertEqual(member.gift(500000, 50000, 1e6), 0)  # in no clan
        member.memory.joined("Wolves", 0.0)
        gift = member.gift(500000, 50000, 1e6)
        self.assertTrue(5000 <= gift <= 60000 and gift % 1000 == 0)
        self.assertEqual(member.gift(40000, 50000, 1e6), 0)  # nothing to spare
        self.assertGreater(member.gift(67_000_000, 50000, 1e6), 3_000_000)
        self.assertLessEqual(member.gift(67_000_000, 50000, 1e6, level=60), 300_000, "what an hour's hunt brings")
        self.assertEqual(member.gift(500000, 50000, 1e6, level=60), gift, "the poor give as before")
        member.memory.gave(gift, 1e6)
        self.assertEqual(member.gift(500000, 50000, 1e6 + 60.0), 0)  # not twice in a row


class CharterTest(unittest.TestCase):
    """The purpose and the rules a founder gives its clan."""

    def test_draw_and_keep(self):
        charter = ClanCharter.draw(persona(status=0.95), 30, random.Random(1))
        self.assertIn(charter.kind, KINDS)
        self.assertTrue(10 <= charter.min_level <= 30)
        self.assertEqual(ClanCharter.load(charter.dump()), charter)
        self.assertEqual(ClanCharter.load({"kind": "trade", "unknown": 1}).kind, "trade")

    def test_takes(self):
        charter = ClanCharter("progress", 25, academy=True)
        self.assertTrue(charter.takes(25) and charter.takes(None))
        self.assertFalse(charter.takes(20))
        self.assertTrue(charter.takes(20, academy_open=True))

    def test_names_the_server_takes(self):
        rng, taken = random.Random(5), set()
        for _ in range(40):
            name = clan_name(rng, taken)
            self.assertTrue(name.isalnum() and name.isascii() and 2 <= len(name) <= 16, name)
            self.assertNotIn(name.lower(), {t.lower() for t in taken})
            taken.add(name)


class LeaderTest(unittest.TestCase):
    """A leader decides: whom to take, which rank, who goes, what next."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = memory(folder.name)
        self.leader = ClanLeader(ClanLeaning(0.7, 0.8, 0.5), self.memory, ClanCharter("progress", 25), random.Random(2))

    def test_unit_for_a_candidate(self):
        state = clan(level=5, members=[("Aldric", 0, True)], units=[packets.PLEDGE_ACADEMY])
        self.assertEqual(self.leader.unit_for(state, 45, 0.0), packets.PLEDGE_MAIN)
        self.assertEqual(self.leader.unit_for(state, 30, 0.0), packets.PLEDGE_ACADEMY)  # below 40: it graduates later
        self.assertEqual(self.leader.unit_for(clan(level=4), 30, 0.0), packets.PLEDGE_MAIN)
        self.assertEqual(self.leader.unit_for(state, 18, 0.0), packets.PLEDGE_ACADEMY)
        self.assertEqual(self.leader.unit_for(state, 18, 0.5), packets.PLEDGE_MAIN)  # a friend is taken as it is
        self.assertIsNone(self.leader.unit_for(state, 30, -0.5))  # not somebody it cannot stand
        self.assertIsNone(self.leader.unit_for(clan(level=1), 18, 0.0))  # no academy yet

    def test_a_young_player_asks_a_clan_with_an_academy(self):
        now = 1e6
        choice = ClanChoice(ClanLeaning(0.7, 0.2, 0.5), self.memory, random.Random(1))
        self.memory.heard_ad("Hawks", "Bran", 40, now)
        self.assertIsNone(choice.asks(30, now + 1))
        self.memory.heard_ad("Hawks", "Bran", 40, now + 2, academy=True)
        self.assertEqual(choice.asks(30, now + 3), "Hawks")

    def test_full_clan(self):
        full = clan(level=0, members=[(f"m{i}", 0, True) for i in range(10)])
        self.assertIsNone(self.leader.unit_for(full, 30, 0.0))

    def test_ranks(self):
        now = 30 * DAY
        self.assertEqual(self.leader.rank_for(now - 3600.0, 0.9, now), MEMBER)
        self.assertEqual(self.leader.rank_for(now - 3 * DAY, 0.2, now), TRUSTED)
        self.assertEqual(self.leader.rank_for(now - 8 * DAY, 0.35, now), OFFICER)
        self.assertEqual(self.leader.rank_for(now - 8 * DAY, 0.6, now, deputy_free=True), DEPUTY)
        self.assertEqual(self.leader.rank_for(now - 8 * DAY, 0.6, now, academy=True), ACADEMY)

    def test_expels_the_gone_and_the_enemy(self):
        state = clan(members=[("Aldric", 0, True), ("Mira", 0, False), ("Kael", 0, True), ("Odo", 0, False)])
        now = 100 * DAY
        self.memory.members_seen = {"Mira": now - 60 * DAY, "Odo": now - DAY}
        gone = dict(self.leader.expels(state, {"Kael": -0.8}, now, "Aldric"))
        self.assertEqual(gone, {"Mira": "gone", "Kael": "quarrel"})

    def test_goal(self):
        state = clan(level=1, members=[("Aldric", 0, True)])
        self.assertEqual(self.leader.goal(state, {"adena": 1}, privileges_set=False), "ranks")
        self.assertEqual(self.leader.goal(state, {}, True), "level_up")
        self.assertEqual(self.leader.goal(state, {"adena": 100}, True), "recruit")
        self.leader.steer(recruit=False, min_level=40)
        self.assertEqual((self.leader.charter.min_level, self.memory.charter["min_level"]), (40, 40))
        self.assertEqual(self.leader.goal(state, {"adena": 100}, True), "save")
        self.leader.steer(goal="hall")
        self.assertEqual(self.leader.goal(state, {"adena": 100}, True), "hall")


class CalendarTest(unittest.TestCase):
    """The gatherings of a clan and who comes."""

    def test_due(self):
        calendar = ClanCalendar(ClanLeaning(0.6, 0.5, 0.9))
        calendar.add(Duty("siege", 10000.0, "Giran Castle", "Aldric"))
        self.assertIsNone(calendar.due(5000.0, 0.1))
        self.assertEqual(calendar.due(9500.0, 0.1).kind, "siege")
        self.assertIsNone(calendar.due(10000.0 + 3 * 3600.0, 0.1))
        with self.assertRaises(ValueError):
            calendar.add(Duty("picnic", 1.0))

    def test_the_fickle_skip_a_meeting(self):
        fickle, loyal = ClanCalendar(ClanLeaning(0.4, 0.5, 0.1)), ClanCalendar(ClanLeaning(0.6, 0.5, 0.9))
        meeting = Duty("meeting", 100.0)
        self.assertFalse(fickle.comes(meeting, 0.3))
        self.assertTrue(loyal.comes(meeting, 0.3))


if __name__ == "__main__":
    unittest.main()
