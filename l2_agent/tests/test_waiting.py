"""
Why a leader does not pull (``mind/waiting.py``) and the shots of a party (``mind/supplies.py``).

Run from ``l2_agent/``: ``python -m unittest tests.test_waiting``.
"""

import time
import unittest

from l2_agent.mind.supplies import NAMES
from tests.test_party_play import HEALER, attack, make

SHOT = 1464


def says(s, text, at, name="Healer"):
    s.chat.append({"time": at, "channel": "party", "object_id": HEALER, "name": name, "text": text, "own": False})


def lead(class_id=5):
    s, play = make(way="lead")
    s.char.class_id, s.chat = class_id, []
    s.items_of = lambda item: []
    play.said = []
    play.say = play.said.append
    return s, play


class WaitingTest(unittest.TestCase):
    def test_one_reason_at_a_time(self):
        now = time.time()
        s, play = lead()
        self.assertIsNone(play.waiting.why(now))
        healer = s.party.members[HEALER]
        healer["cur_mp"] = 10
        self.assertIsNone(play.waiting.why(now), "a tank does not wait for the healer's MP")
        s.char.class_id = 2  # a gladiator does
        self.assertEqual(play.waiting.why(now), "healer_mp")
        healer["cur_hp"] = 0
        self.assertEqual(play.waiting.why(now), "healer_dead")
        s.char.cur_hp = 300
        self.assertEqual(play.waiting.why(now), "hp")

    def test_go_lifts_all_but_stop_and_little_hp(self):
        now = time.time()
        s, play = lead()
        s.party.members[HEALER]["cur_hp"] = 0
        s.char.cur_hp = 600
        says(s, "веди", now + 1)
        self.assertIsNone(play.waiting.why(now + 1))
        s.char.cur_hp = 450
        self.assertEqual(play.waiting.why(now + 1), "hp")
        s.char.cur_hp = 1000
        says(s, "стій", now + 2)
        self.assertEqual(play.waiting.why(now + 200), "stop", "until the next «веди»")
        says(s, "чому стоїш, веди?", now + 201)
        says(s, "healer, стій", now + 202)
        says(s, "го, веди", now + 203)
        self.assertIsNone(play.waiting.why(now + 203))
        self.assertEqual(play.waiting.why(now + 400), "healer_dead", "the word is two minutes old")
        s.party.members[HEALER]["cur_hp"] = 500
        says(s, "після цих мобів сідаємо на реген, мало мп", now + 401)
        self.assertEqual(play.waiting.why(now + 401), "stop")
        says(s, "веди", now + 402)
        self.assertIsNone(play.waiting.why(now + 402))

    def test_nothing_new_while_the_healer_sits(self):
        now = time.time()
        s, play = lead(class_id=33)
        s.mob(11, 500, 0)
        s.players_sitting.add(HEALER)
        play.tick(now)
        self.assertEqual((play.pull, play.waiting.why(now)), (0, "healer_sits"))
        play.listen(attack(11, HEALER), now)
        self.assertIn(11, play.wanted(now), "what attacks the party is fought")
        play.on_party.clear()
        s.players_sitting.clear()
        play.tick(now + 1)
        self.assertEqual(play.pull, 11)
        s, play = lead(class_id=33)
        s.mob(11, 500, 0)
        s.players_sitting.add(HEALER)
        says(s, "веди", now + 1)
        play.tick(now + 1)
        self.assertEqual(play.pull, 11)

    def test_sitting_down_after_the_word_counts(self):
        now = time.time()
        s, play = lead(class_id=33)
        s.players_sitting.add(HEALER)
        self.assertEqual(play.waiting.why(now), "healer_sits")
        says(s, "я все, веди далі", now + 1)
        self.assertIsNone(play.waiting.why(now + 1))
        self.assertFalse(play.waiting.further(now + 1), "go on leading, not: to the next room")
        s.players_sitting.clear()
        self.assertIsNone(play.waiting.why(now + 5))
        s.players_sitting.add(HEALER)
        self.assertEqual(play.waiting.why(now + 30), "healer_sits")

    def test_a_tank_behind_a_player_asks_to_begin(self):
        now = time.time()
        s, play = make(way="follow")
        s.char.class_id, s.chat, play.said = 33, [], []
        play.say = play.said.append
        s.mob(11, 500, 0)
        for i in range(60):
            play.tick(now + i)
        self.assertEqual(len(play.said), 1, play.said)
        self.assertIn("веди", play.said[0])

    def test_the_go_makes_it_pull(self):
        now = time.time()
        s, play = lead()
        s.party.members[HEALER]["cur_hp"] = 0
        s.mob(11, 500, 0)
        play.tick(now)
        self.assertEqual(play.pull, 0)
        says(s, "веди", now + 1)
        play.tick(now + 1)
        self.assertEqual(play.pull, 11)

    def test_says_why_once_after_ten_seconds(self):
        now = time.time()
        s, play = lead()
        says(s, "стій", now + 0.1)
        for t in range(1, 60):
            play.tick(now + t)
            self.assertEqual(len(play.said), int(t >= 11), t)
        self.assertIn("веди", play.said[0])


class SuppliesTest(unittest.TestCase):
    def _party(self, count, per_minute, name="Me"):
        s, play = lead()
        s.conn = type("Conn", (), {"character_name": name})
        s.count = count
        s.item_count = lambda item: s.count if item == SHOT else 0
        play.supplies.deals = []
        play.supplies.deal = lambda *a: play.supplies.deals.append(a)
        now = time.time()
        for _ in range(31):  # five minutes
            play.supplies.share(now, quiet=True)
            now += 10
            s.count -= per_minute // 6
        return s, play, now

    def test_rate_and_minutes(self):
        s, play, _ = self._party(5000, 60)
        self.assertAlmostEqual(play.supplies.rate(SHOT), 60, delta=1)
        self.assertAlmostEqual(play.supplies.minutes_left(SHOT), s.count / 60, delta=1)
        self.assertEqual(play.supplies.used(), SHOT)
        self.assertEqual(play.said, [])
        s.count += 1000
        play.supplies.share(time.time() + 330, quiet=True)
        self.assertGreater(play.supplies.rate(SHOT), 40, "what came in is not taken off")

    def test_asks_before_the_end_and_takes_what_is_offered(self):
        s, play, now = self._party(850, 60)
        self.assertEqual(len(play.said), 1)
        self.assertIn(NAMES[SHOT], play.said[0])
        says(s, "Me, тримай 600", now)
        play.supplies.share(now + 1, quiet=False)
        self.assertEqual(play.supplies.deals, [], "not in the fight")
        self.assertEqual(play.waiting.why(now + 1), "trade")
        play.supplies.share(now + 5, quiet=True)
        self.assertEqual(play.supplies.deals, [("Healer", {}, {SHOT: 600})])
        self.assertIsNone(play.waiting.why(now + 5))

    def test_gives_what_it_can_spare(self):
        s, play, now = self._party(5000, 60)
        says(s, "соски C на 8 хв, поділиться хтось?", now)
        play.supplies.share(now, quiet=True)
        play.supplies.share(now + 1, quiet=True)
        (who, give, take), = play.supplies.deals
        self.assertEqual((who, take), ("Healer", {}))
        self.assertEqual(play.said, [f"Healer, тримай {give[SHOT]}"])
        self.assertLessEqual(give[SHOT], (s.count - 900) / 2)
        s, play, now = self._party(1300, 60)  # has none to spare
        says(s, "соски C на 8 хв, поділиться хтось?", now)
        play.supplies.share(now, quiet=True)
        self.assertEqual((play.said, play.supplies.deals), ([], []))


if __name__ == "__main__":
    unittest.main()
