"""The buff reminder of the society: when, to whom, how often, and the thanks."""

import random
import unittest
from unittest import mock
from types import SimpleNamespace

from l2_agent.mind.chat import Chatter
from l2_agent.mind.mind import Mind
from l2_agent.persona import Persona
from l2_agent.society import buffs
from l2_agent.society.buffs import AGAIN_S, AGENT_EVERY_S, BUFFS, DANCES, GONE_S, SONGS, THANKS, BuffReminder

MIGHT, SHIELD = 1068, 1040


def status(buffs, party=True, play="looks for a monster", attacked=False, name="Bramwell", more=()):
    members = [{"name": "Seliora", "class_id": 15}, {"name": "Borvik", "class_id": 54}] if party else \
        [{"name": "Borvik", "class_id": 54}]
    members = members + list(more)
    return {"name": name, "party": members, "play": play, "target": None, "dead": False,
            "monsters": [{"name": "Lith Guard", "attacks_me": attacked}],
            "buffs": [{"id": i, "left": left} for i, left in buffs.items()]}


def asks(text, kind=BUFFS, short="Sel"):
    return any(text == a.format(short=short) for a in kind.ask + kind.fell)


class Reminder(BuffReminder):
    """One whose words are typed at once; a look as if GONE_S had passed since the buff fell."""

    def line(self, name, status, now):
        text = super().line(name, status, now - GONE_S) or super().line(name, status, now)
        if text and text not in THANKS:
            self.typed(name, text)
            self.said(name, text)
        return text


class BuffReminderTest(unittest.TestCase):
    def setUp(self):
        self.r = Reminder(random.Random(1))

    @mock.patch.object(buffs, "THANKS_CHANCE", 1.0)
    def test_a_fallen_buff_is_asked_for_and_thanked(self):
        self.assertIsNone(self.r.line("Bramwell", status({MIGHT: 900, SHIELD: 900}), 0.0))
        self.assertTrue(asks(self.r.line("Bramwell", status({SHIELD: 600}), 300.0)))
        self.assertIsNone(self.r.line("Bramwell", status({SHIELD: 590}), 310.0))  # once
        self.assertIn(self.r.line("Bramwell", status({MIGHT: 1200, SHIELD: 1200}), 330.0), THANKS)

    def test_one_that_ends_soon(self):
        self.r.line("Bramwell", status({MIGHT: 900}), 0.0)
        self.assertTrue(asks(self.r.line("Bramwell", status({MIGHT: 20}), 880.0)))

    def test_not_in_a_fight(self):
        self.r.line("Bramwell", status({MIGHT: 900}), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({}, play="fight"), 300.0))
        self.assertIsNone(self.r.line("Bramwell", status({}, attacked=True), 301.0))
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 302.0)))

    def test_no_buffer_no_asking(self):
        self.r.line("Bramwell", status({MIGHT: 900}, party=False), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({}, party=False), 300.0))

    def test_one_agent_per_buffer_and_not_too_often(self):
        for name in ("Bramwell", "Borvik"):
            self.r.line(name, status({MIGHT: 900}, name=name), 0.0)
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 300.0)))
        self.assertIsNone(self.r.line("Borvik", status({}, name="Borvik"), 310.0))  # the buffer was just told
        self.assertIsNone(self.r.line("Bramwell", status({}), 300.0 + AGENT_EVERY_S + 1))  # unanswered: waits longer
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 300.0 + AGAIN_S + 1)))

    def test_own_buffs_are_not_asked_for(self):
        self.r.line("Bramwell", status({2035: 900}), 0.0)  # a potion
        self.assertIsNone(self.r.line("Bramwell", status({}), 300.0))

    def test_songs_and_dances_to_their_givers(self):
        more = [{"name": "Lirael", "class_id": 21}, {"name": "Tanvi", "class_id": 34}]
        song, dance = 268, 271  # Song of Wind, Dance of the Warrior
        self.r.line("Bramwell", status({MIGHT: 900, song: 100, dance: 100}, more=more), 0.0)
        said = [self.r.line("Bramwell", status({MIGHT: 800}, more=more), 100.0)]
        self.assertTrue(asks(said[0], SONGS, "Lir"), said)
        said.append(self.r.line("Bramwell", status({MIGHT: 790}, more=more), 110.0))
        self.assertTrue(asks(said[1], DANCES, "Tan"), said)  # another kind, another giver

    def test_no_singer_no_songs(self):
        self.r.line("Bramwell", status({264: 100}), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({}), 200.0))

    CHANTS = (1002, 1009, 1006, 1007, 1309, 1252, 1251, 1310, 1253, 1308)

    def rebuffed(self, r, name="Bramwell", without=1, left=60, **more):
        """Ten chants, then all but the last ``without`` given again at 1140; what is said of it and when."""
        r.line(name, status(dict.fromkeys(self.CHANTS, 1200), name=name), 0.0)
        for t in range(1140, 1230):
            buffs = {i: 1200 - (t - 1140) for i in self.CHANTS[:-without]}
            buffs.update({i: left - (t - 1140) for i in self.CHANTS[-without:] if left - (t - 1140) > 0})
            text = r.line(name, status(buffs, name=name, **more), float(t))
            if text:
                r.typed(name, text)
                self.asked = r.wanted(name)
                yield t, text

    def test_the_one_left_out_is_named_once(self):
        r = BuffReminder(random.Random(1))
        said = list(self.rebuffed(r))
        self.assertEqual(len(said), 1, said)
        self.assertIn("Predator", said[0][1])
        self.assertTrue(1145 <= said[0][0] <= 1156, said)
        self.assertGreater(self.asked["1308"], 40, "with the old one still on: dropped when it is given again")
        self.assertEqual(list(self.rebuffed(r, name="Borvik")), [], "one of the party has said it")

    def test_two_left_out(self):
        (_, text), = self.rebuffed(BuffReminder(random.Random(2)), without=2)
        self.assertIn("Rage", text)
        self.assertIn("Predator", text)

    def test_no_hint(self):
        self.assertEqual(list(self.rebuffed(BuffReminder(random.Random(1), hints=False))), [])
        self.assertEqual(list(self.rebuffed(BuffReminder(random.Random(1)), play="fight")), [])
        self.assertEqual([t for _, t in self.rebuffed(BuffReminder(random.Random(1)), without=3) if "Predator" in t], [])

    def test_what_the_last_round_went_without_is_not_asked_for(self):
        """2026-12-25 09:46: nine chants of ten were given again, "баф спав" was said of the tenth."""
        chants = [1002, 1009, 1006, 1007, 1309, 1252, 1251, 1310, 1253, 1308]
        self.r.hints = False
        self.r.line("Bramwell", status(dict.fromkeys(chants, 1200)), 0.0)
        old = {**dict.fromkeys(chants[:-1], 1180), 1308: 35}
        self.assertIsNone(self.r.line("Bramwell", status(old), 1165.0))
        self.assertIsNone(self.r.line("Bramwell", status({**old, 1308: 26}), 1174.0))
        self.assertIsNone(self.r.line("Bramwell", status(dict.fromkeys(chants[:-1], 1100)), 1250.0))
        self.assertTrue(asks(self.r.line("Bramwell", status({}), 2400.0)), "all of them fell")

    def test_a_round_cut_short_is_asked_for(self):
        chants = [1002, 1009, 1006, 1007, 1309, 1252]
        self.r.line("Bramwell", status(dict.fromkeys(chants, 1200)), 0.0)
        self.assertTrue(asks(self.r.line("Bramwell", status(dict.fromkeys(chants[:2], 1200)), 700.0)))

    def test_the_first_of_a_round_to_end(self):
        self.r.line("Bramwell", status({MIGHT: 1200}), 0.0)
        self.r.line("Bramwell", status({MIGHT: 1185, SHIELD: 1200}), 15.0)
        self.assertTrue(asks(self.r.line("Bramwell", status({MIGHT: 20, SHIELD: 35}), 1180.0)))

    def test_one_that_ends_soon_has_not_fallen(self):
        for seed in range(30):
            r = Reminder(random.Random(seed))
            r.line("Bramwell", status({MIGHT: 900}), 0.0)
            self.assertNotIn(r.line("Bramwell", status({MIGHT: 20}), 880.0), BUFFS.fell)

    def test_off_for_a_moment(self):
        r = BuffReminder(random.Random(1))
        r.line("Bramwell", status({MIGHT: 900}), 0.0)
        self.assertIsNone(r.line("Bramwell", status({}), 10.0))
        self.assertIsNone(r.line("Bramwell", status({MIGHT: 1200}), 11.0))
        self.assertIsNone(r.line("Bramwell", status({}), 20.0))
        self.assertTrue(asks(r.line("Bramwell", status({}), 20.0 + GONE_S)))

    def test_no_thanks_for_what_was_not_said(self):
        r = BuffReminder(random.Random(1))
        r.line("Bramwell", status({MIGHT: 900}), 0.0)
        r.line("Bramwell", status({}), 10.0)
        self.assertTrue(r.line("Bramwell", status({}), 15.0))
        self.assertEqual(r.wanted("Bramwell"), {str(MIGHT): 30})
        self.assertIsNone(r.line("Bramwell", status({MIGHT: 1200}), 18.0))

    def test_the_dead_are_not_asked(self):
        def fallen(hp):
            s = status({} if hp is not None else {MIGHT: 900})
            s["party"][0]["hp"] = hp
            return s
        self.r.line("Bramwell", fallen(None), 0.0)
        self.assertIsNone(self.r.line("Bramwell", fallen(0), 100.0))
        self.assertTrue(asks(self.r.line("Bramwell", fallen(40), 200.0)))


class EarlyTest(unittest.TestCase):
    """2026-12-26: a mage asked four times in an hour, each time for one that was off, and got it in its fight."""

    ELDER = (1035, 1040, 1078, 1087, 1204, 1257, 1259)

    def setUp(self):
        self.r = Reminder(random.Random(1))

    def rounds(self, most=2400, step=5, every=5, busy=lambda t: False, rebuffs=True, name="Bramwell"):
        """Seven buffs given one after the other; the elder gives all again half a minute after it is asked."""
        given, told, said = {b: n * every for n, b in enumerate(self.ELDER)}, None, []
        for t in range(0, most, step):
            if told is not None and rebuffs and t >= told + 30:
                given.update({b: t for b in self.ELDER})
                told = None
            on = {b: 1200 - (t - at) for b, at in given.items() if 0 <= t - at < 1200}
            text = self.r.line(name, status(on, name=name, play="pulls Formor" if busy(t) else "holds its spot"), float(t))
            if text and text not in THANKS:
                said.append((t, text, len(on)))
                told = t
        return said

    def test_one_line_for_all_before_the_first_is_off(self):
        said = self.rounds()
        self.assertEqual(len(said), 2, said)  # one for each twenty minutes
        for _, text, on in said:
            self.assertEqual(on, len(self.ELDER), "all on still")
            self.assertIn(text, [a.format(short="Sel") for a in buffs.EARLY_ALL])

    def test_round_after_round_it_asks_in_time(self):
        self.assertEqual([on for _, _, on in self.rounds(most=9600)], [len(self.ELDER)] * 8)

    def test_not_repeated_when_nobody_answers(self):
        said = self.rounds(most=1300, rebuffs=False)
        self.assertEqual(len(said), 1, said)

    def test_a_few_are_named(self):
        self.r.line("Bramwell", status({MIGHT: 1200, SHIELD: 1200}), 0.0)
        text = self.r.line("Bramwell", status({MIGHT: 100, SHIELD: 130}), 1100.0)
        self.assertIn("Shield, Might", text)
        self.assertEqual(set(self.r.wanted("Bramwell")), {str(MIGHT), str(SHIELD)})

    def test_not_while_it_or_the_party_fights(self):
        self.r.line("Bramwell", status({MIGHT: 1200}), 0.0)
        wounded = status({MIGHT: 100})
        wounded["monsters"][0]["hp"] = 60  # another one's fight
        for n, s in enumerate((wounded, status({MIGHT: 100}, play="pulls Formor"), status({MIGHT: 100}, attacked=True))):
            self.assertIsNone(self.r.line("Bramwell", s, 1100.0 + n))
        self.assertTrue(self.r.line("Bramwell", status({MIGHT: 90}), 1110.0))

    def test_what_lasts_two_minutes_is_not_asked_for_early(self):
        more = [{"name": "Lirael", "class_id": 21}]
        self.r.line("Bramwell", status({268: 120}, more=more), 0.0)
        self.assertIsNone(self.r.line("Bramwell", status({268: 100}, more=more), 20.0))

    def test_the_one_the_support_left_out_is_its_choice(self):
        self.r.hints = False
        self.r.line("Bramwell", status(dict.fromkeys(self.ELDER, 1200)), 0.0)
        again = {**dict.fromkeys(self.ELDER[1:], 1180), self.ELDER[0]: 100}
        self.assertIsNone(self.r.line("Bramwell", status(again), 1100.0))


class TypedTest(unittest.TestCase):
    """A line is dropped when the buff is on again by the time it is typed."""

    def test_dropped(self):
        sent = []
        chatter = Chatter(SimpleNamespace(send=sent.append), Persona.draw("Arti"), random.Random(1))
        on = [False]
        chatter.say("party", "баф спав", now=0.0, holds=lambda: not on[0])
        chatter.say("party", "го", now=0.0)
        on[0] = True
        chatter.tick(60.0)
        self.assertEqual(len(sent), 1)

    def test_the_time_left_of_a_rebuff_of_the_same_length(self):
        mind = Mind.__new__(Mind)
        mind.session = SimpleNamespace(char=SimpleNamespace(buffs=[{"skill_id": MIGHT, "duration": 120}]))
        self.assertEqual(mind._buffs(0.0)[0]["left"], 120)
        self.assertEqual(mind._buffs(110.0)[0]["left"], 10)
        self.assertTrue(mind._misses({MIGHT: 30}, 110.0))
        mind.session.char.buffs = [{"skill_id": MIGHT, "duration": 120}]  # given again
        self.assertEqual(mind._buffs(111.0)[0]["left"], 120)
        self.assertFalse(mind._misses({MIGHT: 30}, 111.0))
        self.assertTrue(mind._misses({MIGHT: 30, SHIELD: 30}, 111.0))


if __name__ == "__main__":
    unittest.main()
