"""
Whom a player thinks its party can beat, what it remembers, and which boss it would go to.

Run from ``l2_agent/``: ``python -m unittest tests.test_raid_choice``.
"""

import unittest
from types import SimpleNamespace

from l2_agent.persona import Mood, Persona
from l2_agent.raid.book import boss
from l2_agent.raid.choice import RaidChoice
from l2_agent.raid.desk import MISSED_S, RaidDesk
from l2_agent.raid.judge import RaidJudge, usual
from l2_agent.raid.memory import ALIVE, GONE, KILLED, UNKNOWN, RaidMemory
from l2_agent.raid.wish import RaidWish
from l2_agent.roles import role_of
from l2_agent.tactics.facts.party import Seat
from l2_agent.testing.books import books_for_module

KUTUS, CROWL, MOLRANG = 25001, 25149, 25076
HOUR = 3600.0


def setUpModule():
    books_for_module()


def player(**values):
    base = Persona({t: 0.5 for t in ("extraversion", "agreeableness", "conscientiousness", "stability", "openness", "honesty", "risk")},
                   {m: 0.5 for m in ("progress", "economy", "pvp", "status", "social", "teamplay", "exploration")})
    for name, value in values.items():
        (base.traits if name in base.traits else base.motives)[name] = value
    return base


class Clock:
    def __init__(self, now=1e6):
        self.now = now

    def __call__(self):
        return self.now


class Kept:
    """A record that keeps what was saved last."""

    def __init__(self):
        self.data = None

    def load(self):
        return self.data

    def save(self, data):
        self.data = data


class RaidMemoryTest(unittest.TestCase):
    def setUp(self):
        self.clock, self.kept = Clock(), Kept()
        self.memory, self.kutus = RaidMemory(self.kept, self.clock), boss(KUTUS)

    def test_how_likely_it_stands_there(self):
        up, m = lambda: self.memory.up(self.kutus), self.memory
        self.assertEqual(up(), UNKNOWN)
        m.saw(KUTUS, ALIVE)
        self.assertEqual(up(), 1.0)
        self.clock.now += 8 * HOUR
        self.assertTrue(UNKNOWN < up() < 0.8)
        m.saw(KUTUS, KILLED)
        self.clock.now += self.kutus.respawn[0] - 60
        self.assertEqual(up(), 0.0, "not back before its least time")
        self.clock.now += self.kutus.respawn[1]
        self.assertEqual(up(), UNKNOWN)

    def test_what_others_tell_counts_less(self):
        self.memory.saw(KUTUS, KILLED, "Ann")
        self.assertGreater(self.memory.up(self.kutus), 0.0)
        self.memory.saw(KUTUS, ALIVE)
        self.assertFalse(self.memory.saw(KUTUS, KILLED, "Ann"), "it saw it itself a moment ago")
        self.assertEqual(self.memory.sights[KUTUS].state, ALIVE)

    def test_a_fight_lost_makes_careful_and_it_is_kept(self):
        self.memory.went(KUTUS, "beaten", 0.8, 9, 6, 0.5)
        self.assertGreater(self.memory.factor, 1.1)
        self.assertEqual(self.memory.lost(KUTUS), 1)
        again = RaidMemory(self.kept, self.clock)
        self.assertEqual((again.factor, again.last_trip), (self.memory.factor, self.clock.now))
        for _ in range(3):
            again.went(KUTUS, "killed", 0.95, 9, 0, 0.0)
        self.assertLess(again.factor, 1.0)
        self.assertEqual(again.lost(KUTUS), 0)


class RaidJudgeTest(unittest.TestCase):
    def judge(self, **values):
        return RaidJudge(player(**values), RaidMemory(clock=Clock()))

    def test_the_trips_that_were_made(self):
        judge, party = self.judge(), usual(29)
        self.assertTrue(judge.of(party, boss(KUTUS)).fits)
        judge._around[CROWL] = 6  # the Veelan Bugbears about it: lost on 2026-12-31
        self.assertFalse(judge.of(party, boss(CROWL)).fits)
        self.assertGreater(judge.of(party, boss(MOLRANG)).strain, judge.of(party, boss(KUTUS)).strain)

    def test_who_is_missing(self):
        judge, kutus = self.judge(), boss(KUTUS)
        hitters = [Seat(c, 28) for c in (1, 9, 45, 35)]
        self.assertEqual(judge.of([*hitters, Seat(15, 28)], kutus).missing, "tank")
        self.assertIn(judge.of([*hitters, Seat(4, 28)], kutus).missing, ("healer", "dps"))
        full = judge.of(usual(28), kutus)
        self.assertEqual((full.fits, full.missing), (True, ""))

    def test_a_careful_one_wants_more_in_hand(self):
        self.assertLess(self.judge(risk=0.1).dares, self.judge(risk=0.9).dares)

    def test_too_high_for_the_boss(self):
        self.assertFalse(self.judge().of(usual(boss(KUTUS).level + 9), boss(KUTUS)).fits, "the raid curse")

    def test_the_player_is_one_of_the_party(self):
        for class_id in (4, 15, 54, 9, 50):
            party = usual(29, class_id)
            self.assertEqual(len(party), 9)
            self.assertIn(class_id, [s.class_id for s in party])
            self.assertEqual(sum(role_of(s.class_id) == "healer" for s in party), 2)


class RaidChoiceTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.memory = RaidMemory(clock=self.clock)

    def choice(self, prize=lambda b: 0.0, at=(0, 0, 0), **values):
        persona = player(**values)
        prizes = SimpleNamespace(items=lambda b, level: [SimpleNamespace(
            name="Sword", chance=0.5, worth=prize(b), wears=False)])
        return RaidChoice(persona, self.memory, RaidJudge(persona, self.memory), prizes, lambda: at)

    def test_only_who_can_be_beaten_tempts(self):
        found = self.choice().all(28, 4)
        self.assertGreater(len(found), 10)
        self.assertTrue(all((t.score > 0) == (t.verdict.fits and t.up > 0) for t in found))
        self.assertTrue(any(t.score > 0 for t in found))

    def test_prize_and_road_and_news(self):
        score = lambda c: next(t.score for t in c.all(28, 4) if t.boss.npc_id == KUTUS)
        plain = score(self.choice())
        self.assertGreater(score(self.choice(lambda b: 1e6)), plain)
        self.assertGreater(score(self.choice(at=(boss(KUTUS).spot.x, boss(KUTUS).spot.y, 0))), plain)
        self.memory.saw(KUTUS, KILLED)
        self.assertEqual(score(self.choice()), 0.0)

    def test_the_wish_is_the_players(self):
        wish = lambda **v: RaidWish(p := player(**v), Mood(p, clock=self.clock, started=self.clock.now), self.memory).value(25)
        self.assertGreater(wish(teamplay=0.9, status=0.9), wish(teamplay=0.1, status=0.1) + 0.3)
        fresh = wish()
        self.assertAlmostEqual(fresh, 0.5, delta=0.02)
        self.memory.went(KUTUS, "killed", 0.8, 9, 0, 0.0)
        self.assertLess(wish(), fresh - 0.2)
        self.assertEqual(RaidWish(player(), None, self.memory).value(19), 0.0)


class RaidDeskTest(unittest.TestCase):
    """What a character notices on its own."""

    def setUp(self):
        self.clock, self.memory, self.noted = Clock(), None, []
        self.memory = RaidMemory(clock=self.clock)
        char = SimpleNamespace(level=28, class_id=4, max_hp=1500, max_mp=500, radar=SimpleNamespace(entries={}))
        self.s = SimpleNamespace(char=char, world=SimpleNamespace(ready=True, _ignored_entries={}, char=char), npcs={}, party=None,
                                 position=(0, 0, 0), knowledge=SimpleNamespace(item=lambda i: {"name": f"thing {i}"}), raid=None,
                                 item_count=lambda i: self.bag.get(i, 0))
        self.bag = {}
        persona = player()
        self.desk = RaidDesk(self.s, persona, Mood(persona, clock=self.clock), self.memory,
                             SimpleNamespace(value=lambda item_id: 1000.0), note=self.noted.append, clock=self.clock)

    def pass_time(self, seconds):
        for _ in range(int(seconds // 3)):
            self.clock.now += 3.0
            self.desk.tick(self.clock.now)

    def test_the_status(self):
        status = self.desk.status()
        self.assertTrue(0.3 < status["wish"] < 0.7)
        kutus = next(b for b in status["bosses"] if b["id"] == KUTUS)
        self.assertEqual((kutus["name"], kutus["level"], kutus["fits"]), ("Greyclaw Kutus", 23, True))
        self.assertNotIn("party", kutus)
        self.s.party = SimpleNamespace(members={7: {"class_id": 15, "level": 27}})
        fits, _, missing = next(b for b in self.desk.status()["bosses"] if b["id"] == KUTUS)["party"]
        self.assertFalse(fits)
        self.assertTrue(missing)
        self.s.char.level = 15
        self.assertEqual(self.desk.status(), {})

    def test_it_sees_a_boss_and_an_empty_place(self):
        self.desk.list()
        self.s.npcs[5] = SimpleNamespace(dead=False)
        self.s.world._ignored_entries[5] = {"npc_id": KUTUS}
        self.s.position = (boss(KUTUS).spot.x, boss(KUTUS).spot.y, 0)
        self.pass_time(MISSED_S + 10)
        self.assertEqual(self.memory.sights[KUTUS].state, ALIVE)
        self.s.world._ignored_entries.clear()
        self.pass_time(MISSED_S + 10)
        self.assertEqual(self.memory.sights[KUTUS].state, GONE)

    def test_it_remembers_the_trip(self):
        trip = self.s.raid = SimpleNamespace(boss=boss(KUTUS), fights=True, on=True, why="", party=9, deaths=1, _hp_left=0.0,
                                             forecast=lambda: SimpleNamespace(strain=0.97))
        self.pass_time(6)
        trip.fights, trip.on, trip.why = False, False, "killed"
        self.pass_time(6)
        self.assertEqual([(t.boss, t.result, t.strain) for t in self.memory.trips], [(KUTUS, "killed", 0.97)])
        self.assertEqual((self.noted, self.memory.sights[KUTUS].state), (["raid_killed"], KILLED))
        self.assertGreater(self.s.raid_limit, 1.0, "what it has won it dares again")
        self.assertNotIn("spoils", self.desk.status())
        self.bag[trip.boss.drops[0].item_id] = 1
        self.assertEqual([i["id"] for i in self.desk.status()["spoils"]], [trip.boss.drops[0].item_id])
        self.clock.now += 600
        self.assertNotIn("spoils", self.desk.status())


if __name__ == "__main__":
    unittest.main()
