"""
Why a leader does not pull (``mind/waiting.py``) and the shots of a party (``mind/supplies.py``).

Run from ``l2_agent/``: ``python -m unittest tests.test_waiting``.
"""

import time
import unittest

from l2_agent.mind.errand import FOR_EACH, PartyErrand
from l2_agent.mind.supplies import NAMES
from l2_agent.mind.waiting import stops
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

    def test_a_healer_that_left_for_good_is_not_waited_for(self):
        """2026-12-26: leaders stood up to 106 minutes for a healer that had left the party."""
        now = time.time()
        s, play = lead()
        healer = s.party.members.pop(HEALER)
        self.assertEqual(play.waiting.why(now), "healer_missing", "it may come in a moment")
        self.assertEqual(play.waiting.why(now + 290), "healer_missing")
        self.assertIsNone(play.waiting.why(now + 310))
        s.party.members[HEALER] = healer
        self.assertIsNone(play.waiting.why(now + 320))
        s.party.members.pop(HEALER)
        self.assertEqual(play.waiting.why(now + 330), "healer_missing", "counted anew")

    def test_who_went_to_the_town_is_waited_for_until_it_is_back(self):
        # "чекай тут" of a member that went for shots stopped the tank for good: nobody said «веди» afterwards
        now = time.time()
        s, play = lead()
        s.players[HEALER] = (100, 0)
        says(s, "СС закінчились, збігаю в місто і назад, чекай тут", now)
        self.assertEqual(play.waiting.why(now), "stop", "it has not left yet")
        s.players[HEALER] = (30000, 0)
        self.assertEqual(play.waiting.why(now + 60), "stop")
        s.players[HEALER] = (400, 0)
        self.assertFalse(play.waiting.told_to_stop(), "it is back")
        says(s, "стій", now + 1)
        s.players[HEALER] = (30000, 0)
        play.waiting.told_to_stop()
        s.players[HEALER] = (400, 0)
        self.assertTrue(play.waiting.told_to_stop(), "a plain «стій» waits for «веди»")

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

    def test_do_not_wait_is_no_wait(self):
        """2026-12-27: the healer wrote «не чекай.» to a leader that waited for its MP, and it stood for good."""
        now = time.time()
        s, play = lead(class_id=2)
        s.party.members[HEALER]["cur_mp"] = 10
        self.assertEqual(play.waiting.why(now), "healer_mp")
        says(s, "Не чекай.", now)
        self.assertIsNone(play.waiting.why(now + 1))
        self.assertIsNone(play.waiting.why(now + 1000), "nor for the MP later")
        says(s, "чекай, мало мани", now + 1001)
        self.assertEqual(play.waiting.why(now + 1002), "stop")
        says(s, "веди", now + 1003)
        self.assertIsNone(play.waiting.why(now + 1004))
        self.assertEqual(play.waiting.why(now + 1200), "healer_mp", "the stop has ended the leave")

    def test_which_words_stop(self):
        for text in ("чекай", "чекайте", "зачекай трохи", "стій", "не веди", "не чекай, стій", "ой не, чекай"):
            self.assertTrue(stops(text), text)
        for text in ("не чекай", "не чекайте на ману", "не стій", "не зачекай", "веди", "чекай?"):
            self.assertFalse(stops(text), text)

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
        self.assertEqual(play.waiting.why(now + 1), "trade")
        play.supplies.share(now + 5, quiet=True)
        self.assertEqual(play.waiting.why(now + 5), "trade", "they are not here yet")
        s.count += 600
        play.supplies.share(now + 6, quiet=True)
        self.assertIsNone(play.waiting.why(now + 6))
        self.assertEqual(play.supplies.deals, [], "the giver opens the trade: a second one stood empty before both")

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

    def test_one_brings_shots_for_all(self):
        """2026-12-28: 70 % of the time without shots was in parties, and nobody went for the others."""
        s, play, now = self._party(1300, 60)
        s.players = {HEALER: (0, 0, 0)}
        errand = play.supplies.errand = PartyErrand(s)
        errand._heard_at = now - 1
        says(s, "спс C на 1 хв, поділиться хтось?", now)
        says(s, "бспс C на 1 хв, поділиться хтось?", now, "Stranger")
        self.assertEqual(errand.wanted(now + 5), {2511: FOR_EACH})
        errand.got(2511, 700)
        self.assertEqual(errand.wanted(now + 6), {2511: FOR_EACH - 700})
        s.item_count = lambda item: {SHOT: 1300, 2511: 700}.get(item, 0)
        play.said.clear()
        s.players = {}
        play.supplies.share(now + 10, quiet=True)
        self.assertEqual(play.said, [], "it is not in sight")
        s.players = {HEALER: (0, 0, 0)}
        play.supplies.share(now + 20, quiet=True)
        self.assertEqual(play.said, ["Healer, тримай 700"])
        play.supplies.share(now + 21, quiet=True)
        self.assertEqual(play.supplies.deals, [("Healer", {2511: 700}, {})])
        play.supplies.share(now + 40, quiet=True)
        self.assertEqual(len(play.said), 1, "once")

    def test_who_is_out_of_them_asks_and_takes_what_comes_later(self):
        s, play, now = self._party(0, 0)
        play.supplies.errand, play.supplies.shot = PartyErrand(s), lambda: SHOT
        play.supplies.share(now, quiet=True)
        self.assertIn(NAMES[SHOT], play.said[-1])
        play.supplies._asked_item = 0  # another mode of play since
        says(s, "Me, тримай 700", now + 900)
        play.supplies.share(now + 901, quiet=False)
        self.assertEqual(play.waiting.why(now + 901), "trade")


if __name__ == "__main__":
    unittest.main()
