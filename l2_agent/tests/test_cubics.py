"""
The cubics a character keeps out (``cubics.py``, ``mind/cubics.py``).

Run from ``l2_agent/``: ``python -m unittest tests.test_cubics``.
"""

import re
import time
import unittest
from pathlib import Path

from l2_agent import cubics
from l2_agent.mind.party_play import AGGRESSION, AURA_OF_HATE, PartyPlay
from l2_client import packets
from tests.test_party_play import HEALER, ME, attack, make

PHANTOM, VAMPIRIC, STORM, LIFE = 33, 22, 10, 67
SKILLS = Path(__file__).parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats/skills"
CAST_S = 6.0


def knight(skills=((AGGRESSION, 28), (AURA_OF_HATE, 9), (PHANTOM, 2), (VAMPIRIC, 1), (143, 1)), crystals=100, way="lead",
           class_id=33, role="tank"):
    s, play = make(way=way, role=role)
    s.char.class_id, s.chat = class_id, []
    s.char.skills = [{"id": k, "level": v} for k, v in skills]
    s.char.cur_mp = s.char.max_mp = 700
    s.char.cubics = []
    s.encoder._known_skills = {k for k, _ in skills}
    s.items_of = lambda item: []
    s.crystals = crystals
    s.item_count = lambda item: s.crystals if item == 1458 else 0
    play.said = []
    play.say = play.said.append
    return s, play


def server(s, play, now, seconds, step=0.5):
    """Ticks for ``seconds`` against a server that does the casts; the skills cast, with their time, and the clock."""
    cast, busy = [], getattr(s, "busy", None)
    levels = {k["id"]: k["level"] for k in s.char.skills}
    end = now + seconds
    while now < end:
        s.sent.clear()
        play.tick(now)
        for skill, cubic in cubics.OWN.items():
            if packets.build_use_skill(skill) in s.sent:
                assert busy is None
                cast.append((skill, now))
                busy = (skill, now + CAST_S)
                s.world.cast_until = now + CAST_S
        if busy and now >= busy[1]:
            cubic = cubics.OWN[busy[0]]
            s.crystals -= cubic.count(levels[busy[0]])
            s.char.cubics = [*dict.fromkeys([*s.char.cubics, cubic.cubic])]
            busy = None
        s.busy = busy
        now += step
    return cast, now


class TableTest(unittest.TestCase):
    def test_the_table_is_the_datapack(self):
        if not SKILLS.exists():
            self.skipTest("no datapack")
        found = {}
        for path in sorted(SKILLS.glob("*.xml")):
            for m in re.finditer(r'<skill id="(\d+)".*?</skill>', path.read_text(encoding="utf-8"), re.S):
                body = m[0]
                if 'name="SummonCubic"' not in body or "<targetType>SELF" not in body or "itemConsumeId" not in body:
                    continue
                value = lambda tag: re.search(rf"<{tag}>(.*?)</{tag}>", body)[1]  # noqa: E731, B023
                counts = value("itemConsumeCount")
                if counts.startswith("#"):
                    counts = re.search(rf'<table name="{counts}">(.*?)<', body)[1]
                self.assertEqual(float(value("cubicDuration")), cubics.LASTS_S)
                skill = int(m[1])
                found[skill] = cubics.Cubic(skill, int(value("cubicId")), int(value("itemConsumeId")),
                                            tuple(map(int, counts.split())))
        self.assertEqual(found, cubics.OWN)

    def test_by_the_effect(self):
        for skill in (*cubics.OWN, 1328, 1329, 1330):
            self.assertTrue(cubics.summons(skill), skill)
        for skill in (AGGRESSION, 110, 70, 143):
            self.assertFalse(cubics.summons(skill), skill)


class UpkeepTest(unittest.TestCase):
    def test_both_before_the_first_pull_then_again_before_the_end(self):
        s, play = knight()
        t0 = time.time()
        s.mob(11, 500, 0)
        cast, now = server(s, play, t0, 12)
        self.assertEqual([c[0] for c in cast], [PHANTOM, VAMPIRIC])
        self.assertEqual(play.pull, 0, "the pull waits for the second one")
        _, now = server(s, play, now, 4)
        self.assertEqual(play.pull, 11)
        self.assertEqual(s.crystals, 91)
        play.pull = 0
        s.npcs.clear()
        s.char.radar.entries.clear()
        s.world._ignored_entries.clear()
        cast, _ = server(s, play, now, 900)
        self.assertEqual([c[0] for c in cast], [PHANTOM, VAMPIRIC], "once more, not again and again")
        self.assertTrue(all(780 < at - t0 < 880 for _, at in cast), cast)

    def test_not_in_a_fight(self):
        s, play = knight()
        now = time.time()
        s.mob(11, 100, 0)
        for target in (ME, HEALER):
            play.listen(attack(11, target), now)
            self.assertEqual(server(s, play, now, 1)[0], [], target)
            play.on_party.clear()
        play.fight.seen.hit[11] = {2: now}
        self.assertEqual(server(s, play, now, 1)[0], [])
        play.fight.seen.hit.clear()
        play.pull = 11
        self.assertEqual(server(s, play, now, 1)[0], [])
        play.pull, s.world.sitting = 0, True
        self.assertFalse(play._calm(now))
        s.world.sitting = False
        self.assertTrue(play._calm(now))

    def test_alone_only_before_a_hunt(self):
        s, play = knight()
        now = time.time()
        s.party.members.clear()
        self.assertFalse(play._calm(now), "alone at the gate it saves the crystals")
        s.mob(11, 500, 0)
        self.assertTrue(play._calm(now))
        self.assertEqual([c[0] for c in server(s, play, now, 12)[0]], [PHANTOM, VAMPIRIC])
        self.assertEqual(play.pull, 0, "the pull waits for them")
        play.pull, play.way = 0, "hold"
        self.assertFalse(play._calm(now), "told to stand: the monsters near it are not to be hunted")

    def test_a_fight_takes_over_from_the_cast(self):
        s, play = knight()
        now = time.time()
        server(s, play, now, 1)
        s.mob(11, 100, 0)
        play.listen(attack(11, HEALER), now + 1)
        s.sent.clear()
        play.tick(now + 1)
        self.assertNotEqual(play.note, "summons a cubic")

    def test_no_more_than_it_may_hold(self):
        s, play = knight(((AGGRESSION, 28), (PHANTOM, 2), (VAMPIRIC, 1)))  # no Cubic Mastery
        cast, now = server(s, play, time.time(), 60)
        self.assertEqual([c[0] for c in cast], [PHANTOM])
        s, play = knight()
        s.char.cubics = [3, 7]  # two of another player's
        self.assertEqual(server(s, play, time.time(), 60)[0], [])
        s.char.cubics = [3]
        self.assertEqual([c[0] for c in server(s, play, time.time(), 60)[0]], [PHANTOM])

    def test_other_classes(self):
        s, play = knight(((AGGRESSION, 28), (STORM, 3), (LIFE, 1), (143, 1)), class_id=20)  # Temple Knight
        self.assertEqual({c[0] for c in server(s, play, time.time(), 60)[0]}, {STORM, LIFE})
        s, play = knight(((1281, 1),), way="follow", class_id=28, role="dps")
        self.assertEqual([c[0] for c in server(s, play, time.time(), 60)[0]], [1281])
        s, play = knight(((AGGRESSION, 28),), class_id=5)
        self.assertEqual(server(s, play, time.time(), 60)[0], [])

    def test_without_crystals(self):
        s, play = knight(crystals=4)
        cast, now = server(s, play, time.time(), 60)
        self.assertEqual([c[0] for c in cast], [PHANTOM])
        self.assertEqual(len([t for t in play.said if "нема кристалів D" in t]), 1, play.said)
        again = PartyPlay(s, play.fighter, None, "lead", role="tank", tuning=dict(play.tuning))  # another word: a new play
        again.say = lambda text, holds=None: play.said.append(text)
        again.preparation.cubics.tick(now, True)
        self.assertEqual(len([t for t in play.said if "нема кристалів D" in t]), 1, "not with each word of the party")
        s.crystals = 200
        self.assertEqual([c[0] for c in server(s, play, now, 30)[0]], [VAMPIRIC])
        self.assertGreater(play.preparation.cubics.minutes_left(1458), 180)

    def test_none_left_is_told_once(self):
        s, play = knight(crystals=4)
        cast, now = server(s, play, time.time(), 60)
        play.preparation.cubics._said = {k: at - 7200.0 for k, at in play.preparation.cubics._said.items()}
        play.preparation.cubics.tick(now, True)
        self.assertEqual(len([t for t in play.said if "нема кристалів D" in t]), 1, play.said)

    def test_a_cast_that_brings_nothing_is_not_repeated_forever(self):
        s, play = knight()
        now, sent = time.time(), 0
        for i in range(240):  # two minutes, the server refuses
            s.sent.clear()
            play.tick(now + i / 2)
            sent += packets.build_use_skill(PHANTOM) in s.sent
        self.assertLess(sent, 7)
        s, play = knight()  # the first cast is lost: the pull waits for the next try
        s.mob(11, 500, 0)
        play.tick(now)
        sent = 0
        for i in range(1, 10):
            s.sent.clear()
            play.tick(now + i / 2)
            sent += packets.build_use_skill(PHANTOM) in s.sent
        self.assertEqual((sent, play.pull), (1, 0))

    def test_waits_a_little_for_its_mp(self):
        s, play = knight()
        s.items_of = lambda item: [{"object_id": 77}] if item == 728 else []
        s.mob(11, 500, 0)
        s.char.cur_mp = 10
        now = time.time()
        play.tick(now)
        self.assertEqual((s.sent, play.pull), ([packets.build_use_item(77)], 0))
        s.char.cur_mp = 60
        play.tick(now + 5)
        self.assertIn(packets.build_use_skill(PHANTOM), s.sent)
        s, play = knight()  # no potion and no MP: the party does not stand for it
        s.mob(11, 500, 0)
        s.char.cur_mp = 10
        for i in range(25):
            play.tick(now + i)
        self.assertEqual(play.pull, 11)

    def test_the_model_never_casts_them(self):
        for share in (1.0, 0.3):
            s, play = knight(class_id=20, role="dps", way="follow")
            s.char.cur_mp = 700 * share
            play._mp_budget()
            self.assertLessEqual({PHANTOM, VAMPIRIC}, s.encoder.excluded_skills)
        s, play = knight()
        play._mp_budget()
        self.assertLessEqual({PHANTOM, VAMPIRIC}, s.encoder.excluded_skills)


if __name__ == "__main__":
    unittest.main()
