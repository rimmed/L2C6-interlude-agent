"""
The characters made for a long run (:mod:`l2_agent.testing.crowd`): the plan, and that nobody is left a GM. No server.

Run from ``l2_agent/``: ``python -m unittest tests.test_crowd``.
"""

import unittest
from collections import Counter
from unittest import mock

from l2_agent.roles import role_of
from l2_agent.testing import crowd


class PlanTest(unittest.TestCase):

    def test_a_hundred_different_players(self):
        people = crowd.plan(100, taken={"NightHawk", "nighthawk"})
        self.assertEqual(len({p.name.lower() for p in people}), 100)
        self.assertNotIn("nighthawk", {p.name.lower() for p in people})
        self.assertTrue(all(p.name.isalnum() and len(p.name) <= 16 for p in people))
        self.assertEqual(sum(k.share for k in crowd.KINDS.values()), 100)
        roles = Counter(role_of(p.class_id) for p in people)
        self.assertEqual((roles["tank"], roles["healer"], roles["spoiler"]), (16, 19, 7))
        self.assertEqual({p.town for p in people}, set(crowd.MARKETS))
        self.assertTrue(all(p.level in crowd.EXP for p in people))
        self.assertEqual(people, crowd.plan(100, taken={"NightHawk", "nighthawk"}))


    def test_below_twenty_they_have_not_chosen_a_class(self):
        people = crowd.plan(200, levels=(15, 32), first=101)
        self.assertEqual((people[0].account, people[-1].account), ("ptlr101", "ptlr300"))
        self.assertEqual({p.level for p in people}, set(range(15, 33)))
        starting = {c for f, m, _, _ in crowd.RACE_CLASSES.values() for c in (f, m) if c is not None}
        for p in people:
            self.assertEqual(p.class_id in starting, p.level < 20)
            gear = crowd.items(p)
            self.assertEqual(bool({1835, 3947} & set(gear)), p.level < 20)  # shots of the weapon's grade
            self.assertFalse(None in gear)
            self.assertEqual(crowd.Resident(**crowd.asdict(p)), p)
        self.assertEqual(len({p.class_id for p in people if p.level < 20}), len(starting))


class CreateTest(unittest.TestCase):

    def setUp(self):
        self.r = crowd.plan(3)[0]
        self.sql = []
        for target in (mock.patch.object(crowd.server, "sql", lambda q: self.sql.append(q) or ""),
                       mock.patch.object(crowd.time, "sleep"),
                       mock.patch.object(crowd.server, "set_access", lambda *a: True)):
            target.start()
            self.addCleanup(target.stop)

    def test_a_failure_leaves_no_gm(self):
        with mock.patch("l2_agent.session.Session") as session:
            session.return_value.connect.side_effect = [None, ConnectionError("gone")]
            with self.assertRaises(ConnectionError):
                crowd.create(self.r, "")
        self.assertIn("accesslevel=0", self.sql[-1])
        self.assertIn(self.r.name, self.sql[-1])

    def test_a_finished_one_is_left_alone(self):
        with mock.patch.object(crowd, "_row", lambda name: [str(self.r.level), str(self.r.class_id), "0", "0"]):
            self.assertEqual(crowd.create(self.r, ""), "there already")
        self.assertEqual(self.sql, [])


if __name__ == "__main__":
    unittest.main()
