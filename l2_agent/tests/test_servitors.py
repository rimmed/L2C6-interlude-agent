"""
The servitors a character keeps out (``servitors.py``, ``mind/servitor.py``) and how the party stands up for them.

Run from ``l2_agent/``: ``python -m unittest tests.test_servitors``.
"""

import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from l2_agent import servitors
from l2_agent.mind.servitor import ServitorKeeper
from l2_client import packets
from tests.test_party_play import HEALER, ME, attack, make

KAI, KAT, MEW, REANIMATED, CORRUPTED = 1276, 1111, 1225, 1129, 1154
C, D = servitors.CRYSTAL_C, servitors.CRYSTAL_D
SKILLS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats/skills"
PET = 500
CAST_S = 14.0


def summoner(skills=((KAI, 3), (KAT, 7), (MEW, 7)), bag=None, class_id=14, way="follow"):
    s, play = make(way=way, role="dps")
    s.char.class_id, s.chat, s.char.pet = class_id, [], None
    s.char.skills = [{"id": k, "level": v} for k, v in skills]
    s.char.cur_mp = s.char.max_mp = 2000
    s.encoder._known_skills = {k for k, _ in skills}
    s.bag = {C: 100, D: 100} if bag is None else bag
    s.item_count = lambda item: s.bag.get(item, 0)
    s.items_of = lambda item: []
    s.servitors = {}
    play.said = []
    play.say = lambda text, holds=None: play.said.append(text)
    return s, play


def casts(s):
    return [k for k in servitors.OWN if packets.build_use_skill(k) in s.sent]


def server(s, tick, now, seconds, step=0.5, works=True):
    """Ticks for ``seconds`` against a server that brings the servitor; the skills cast and the clock."""
    out, end = [], now + seconds
    due = getattr(s, "due", 0.0)
    while now < end:
        s.sent.clear()
        tick(now)
        for skill in casts(s):
            out.append((skill, now))
            if works:
                due = now + CAST_S
                s.world.cast_until = due
        if due and now >= due:
            s.char.pet, due = {"object_id": PET, "npc_id": 14209, "dead": False, "level": 50}, 0.0
        s.due = due
        now += step
    return out, now


class TableTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        if not SKILLS.exists():
            self.skipTest("no datapack")
        found = {}
        for path in sorted(SKILLS.glob("*.xml")):
            for m in re.finditer(r'<skill id="(\d+)".*?</skill>', path.read_text(encoding="utf-8"), re.S):
                if int(m[1]) not in servitors.OWN:
                    continue
                body = m[0]
                effect = body[body.index("<effects>"):body.index("</effects>")]

                def values(tag, text, default=None):
                    hit = re.search(rf"<{tag}>(.*?)</{tag}>", text)
                    if hit is None:
                        return default
                    if hit[1].startswith("#"):
                        return re.search(rf'<table name="{hit[1]}">(.*?)<', body)[1].split()  # noqa: B023
                    return [hit[1]]

                numbers = lambda v: tuple(map(int, v or ()))
                item = values("consumeItemId", effect)
                upkeep = numbers(values("consumeItemCount", effect)) if item else ()
                own = servitors.OWN[int(m[1])]
                found[own.skill] = servitors.Servitor(
                    own.skill, int(values("itemConsumeId", body)[0]), numbers(values("itemConsumeCount", body)), upkeep,
                    values("targetType", body) == ["CORPSE_MOB"], float(values("expMultiplier", effect, ["1"])[0]))
                if item:
                    self.assertEqual(int(item[0]), own.item)
                self.assertEqual(int(values("lifeTime", effect)[-1]), servitors.LIFE_S)
        self.assertEqual(found, servitors.OWN)

    def test_what_an_hour_costs(self):
        self.assertEqual(servitors.OWN[KAI].hourly(3), 1 + 15)
        self.assertEqual(servitors.OWN[MEW].hourly(7), 1)


class UpkeepTest(unittest.TestCase):
    def test_the_best_one_once_and_again_after_its_death(self):
        s, play = summoner()
        cast, now = server(s, play.tick, time.time(), 60)
        self.assertEqual([k for k, _ in cast], [KAI])
        s.char.pet["dead"] = True
        cast, now = server(s, play.tick, now, 60)
        self.assertEqual([k for k, _ in cast], [KAI])
        s.char.pet = None  # its hour is over
        self.assertEqual([k for k, _ in server(s, play.tick, now, 60)[0]], [KAI])

    def test_a_wizard_calls_one_only_for_a_quest(self):
        s, _ = summoner(skills=((KAT, 4),), class_id=11)
        keeper = ServitorKeeper.of(s)
        tick = lambda now: keeper.tick(now, calm=True)  # noqa: E731
        cast, now = server(s, tick, time.time(), 30)
        self.assertEqual(cast, [])
        keeper.duty = True
        self.assertEqual([k for k, _ in server(s, tick, now, 60)[0]], [KAT])

    def test_not_right_after_login(self):
        s, play = summoner()
        self.assertEqual(server(s, play.tick, time.time(), 6)[0], [], "the server may bring back the old one")

    def test_another_one_without_the_crystals(self):
        s, play = summoner(bag={D: 50})
        self.assertEqual([k for k, _ in server(s, play.tick, time.time(), 60)[0]], [KAT])
        s, play = summoner(bag={})
        self.assertEqual(server(s, play.tick, time.time(), 60)[0], [])
        self.assertEqual(play.said, ["нема кристалів C, сумона не буде"])

    def test_says_that_they_run_short(self):
        s, play = summoner(bag={C: 8})
        server(s, play.tick, time.time(), 60)
        self.assertEqual(play.said, ["кристалів C на сумона лишилось хв на 30"])

    def test_not_in_a_fight_but_the_cast_goes_on_through_one_of_the_others(self):
        s, play = summoner()
        s.mob(11, 300, 0)
        keeper = ServitorKeeper.of(s)
        now = time.time()
        for i in range(30):
            self.assertFalse(keeper.tick(now + i, calm=False))
        self.assertEqual(casts(s), [])
        now += 30
        self.assertTrue(keeper.tick(now, calm=True))
        s.world.cast_until = now + CAST_S
        self.assertTrue(keeper.tick(now + 2, calm=False), "the tank fights: the cast goes on")
        s.char.radar.entries[11]["attacking_me_until"] = now + 9
        self.assertFalse(keeper.tick(now + 3, calm=False), "a monster on the character")

    def test_a_cast_that_brings_nothing_is_not_repeated_forever(self):
        s, play = summoner()
        self.assertLessEqual(len(server(s, play.tick, time.time(), 180, works=False)[0]), 6)

    def test_not_without_the_mp(self):
        s, play = summoner()
        s.char.cur_mp = 5
        self.assertEqual(server(s, play.tick, time.time(), 30)[0], [])

    def test_other_classes_do_without(self):
        for class_id in (11, 12, 6, 57):
            s, play = summoner(((KAT, 4), (MEW, 4), (283, 1)), class_id=class_id)
            self.assertEqual(server(s, play.tick, time.time(), 30)[0], [], class_id)

    def test_the_shots_are_loaded_once_for_each_servitor(self):
        s, play = summoner(bag={C: 100, servitors.BEAST_SOULSHOT: 500})
        shots, keeper, now = packets.build_auto_soulshot(servitors.BEAST_SOULSHOT, True), ServitorKeeper.of(s), time.time()
        keeper.tick(now, False)
        self.assertNotIn(shots, s.sent)
        s.char.pet = {"object_id": PET, "npc_id": 14209, "dead": False}
        for i in range(20):
            keeper.tick(now + i, False)
        self.assertEqual(s.sent.count(shots), 1)
        s.char.pet = {"object_id": PET + 1, "npc_id": 14209, "dead": False}
        keeper.tick(now + 21, False)
        self.assertEqual(s.sent.count(shots), 2)

    def test_the_call_comes_before_the_next_pull(self):
        """2026-12-27: the next pull began while the last cast was not yet over; 15 kills without a servitor."""
        s, play = summoner(way="lead")
        s.mob(11, 300, 0)
        now = time.time()
        keeper = s.servitor_keeper  # of the play's module: a reload in another test makes a new class
        keeper._began = now - 60
        s.world.cast_until = now + 0.5  # the end of the cast that killed the last one
        play.tick(now)
        self.assertEqual((play.pull, casts(s)), (0, []))
        play.tick(now + 0.6)
        self.assertEqual((play.pull, casts(s)), (0, [KAI]))

    def test_a_pull_does_not_wait_for_a_call_that_cannot_be(self):
        for lacks in ("mp", "crystals", "out", "class", "refused"):
            with self.subTest(lacks):
                s, play = summoner(way="lead", bag={} if lacks == "crystals" else None, class_id=12 if lacks == "class" else 14)
                s.mob(11, 300, 0)
                now, keeper = time.time(), ServitorKeeper.of(s)
                keeper._began = now - 60
                if lacks == "mp":
                    s.char.cur_mp = 5
                elif lacks == "out":
                    s.char.pet = {"object_id": PET, "npc_id": 14209, "dead": False, "ends_at": now + 1000}
                elif lacks == "refused":
                    keeper._retry_at = now + 60
                self.assertTrue(keeper.ready(now))

    def test_a_pull_waits_a_few_seconds_at_most(self):
        s, _ = summoner(way="lead")
        now, keeper = time.time(), ServitorKeeper.of(s)
        keeper._began = now - 60
        self.assertEqual([keeper.ready(now + i) for i in (0, 2, 5, 6, 30)], [False, False, True, True, True])

    def test_an_old_one_is_replaced_in_a_calm_moment(self):
        s, play = summoner()
        now, keeper, away = time.time(), ServitorKeeper.of(s), packets.build_request_action_use(52)
        keeper._began = now - 60
        s.char.pet = {"object_id": PET, "npc_id": 14209, "dead": False, "ends_at": now + 300}
        self.assertFalse(keeper.tick(now, calm=True))
        self.assertNotIn(away, s.sent)
        now += 250
        self.assertFalse(keeper.tick(now, calm=False), "not in a fight")
        self.assertTrue(keeper.tick(now + 1, calm=True))
        self.assertEqual(s.sent.count(away), 1)
        s.char.pet = None
        self.assertTrue(keeper.tick(now + 1.5, calm=True))
        self.assertEqual(casts(s), [KAI])

    def test_an_old_one_stays_when_no_new_one_can_come(self):
        away = packets.build_request_action_use(52)
        for lacks in ("mp", "crystals", "the server refuses"):
            with self.subTest(lacks):
                s, _ = summoner(bag={} if lacks == "crystals" else None)
                now, keeper = time.time(), ServitorKeeper.of(s)
                keeper._began = now - 60
                s.char.pet = {"object_id": PET, "npc_id": 14209, "dead": False, "ends_at": now + 50}
                if lacks == "mp":
                    s.char.cur_mp = 5
                for i in range(40):
                    keeper.tick(now + i, calm=True)
                self.assertEqual(s.sent.count(away), 1 if lacks == "the server refuses" else 0)

    def test_the_model_never_calls_one_in_a_party(self):
        s, play = summoner()
        play._mp_budget()
        self.assertLessEqual({KAI, KAT, MEW}, s.encoder.excluded_skills)


class CorpseTest(unittest.TestCase):
    def necromancer(self, *falls):
        s, _ = summoner(((REANIMATED, 1), (CORRUPTED, 2)), class_id=13)
        keeper, now = ServitorKeeper.of(s), time.time()
        for i in range(20):
            keeper.tick(now + i / 2, True)
        self.assertEqual(s.sent, [], "no corpse")
        for oid, x, attackable in falls:
            s.npcs[oid] = SimpleNamespace(npc_id=20001, dead=True, attackable=attackable, x=x, y=0)
        return s, keeper, now + 10

    def test_the_nearest_corpse_is_the_target(self):
        s, keeper, now = self.necromancer((21, 400, True), (22, 100, True), (23, 50, False))
        self.assertTrue(keeper.tick(now, True))
        self.assertEqual(s.sent, [packets.build_action(22, *s.position), packets.build_use_skill(REANIMATED)])

    def test_not_one_that_is_gone_before_the_character_is_there(self):
        s, keeper, now = self.necromancer((21, 2000, True))
        self.assertFalse(keeper.tick(now, True))
        s, keeper, now = self.necromancer((21, 100, True))
        keeper.tick(now, False)
        self.assertFalse(keeper.tick(now + 6, True), "it lay there for too long")


class DefenceTest(unittest.TestCase):
    def test_a_monster_on_a_servitor_is_on_its_owner(self):
        s, play = make(way="lead", role="tank")
        s.char.pet, s.servitors = None, {PET: "Healer", PET + 1: "Somebody"}
        for oid in (PET, PET + 1):
            s.npcs[oid] = SimpleNamespace(npc_id=14209, dead=False, attackable=False)
        now = time.time()
        s.mob(11, 100, 0)
        s.mob(12, 100, 50)
        play.listen(attack(12, PET + 1), now)
        self.assertEqual(play.fight.seen.on_us, {}, "a stranger's")
        play.listen(attack(11, PET), now)
        self.assertEqual(play.fight.seen.on_us[11][0], HEALER)
        self.assertEqual(play.threats(now), [11])

    def test_its_blows_are_its_owners(self):
        s, play = make(way="follow", role="dps")
        s.char.pet, s.servitors = {"object_id": PET, "dead": False}, {}
        now = time.time()
        s.mob(11, 100, 0)
        play.listen(attack(PET, 11), now)
        self.assertIn(ME, play.fight.seen.hit[11])
        play.listen(attack(HEALER, PET), now)
        self.assertNotIn(PET, play.fight.seen.hit)


if __name__ == "__main__":
    unittest.main()
