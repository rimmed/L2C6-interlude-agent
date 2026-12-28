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
        self.assertEqual({p.town for p in people}, set(crowd.MARKETS) - set(crowd.FAR_MARKETS))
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
        for target in (mock.patch.object(crowd.server, "sql", self.answer),
                       mock.patch.object(crowd.time, "sleep"),
                       mock.patch.object(crowd.server, "set_access", lambda *a, **k: True)):
            target.start()
            self.addCleanup(target.stop)

    def test_nobody_begins_where_nothing_suits_the_level(self):
        people = crowd.plan(200, levels=(15, 32))
        self.assertEqual({p.town for p in people if p.level < 18}, {"Gludio", "Gludin"})
        self.assertEqual(len({p.town for p in people if p.level >= 18}), 4)

    #: what the database holds under the name: account, level, class, access, online
    row = ""

    def answer(self, q):
        self.sql.append(q)
        return self.row if q.startswith("SELECT") else ""

    def test_a_name_of_another_account_is_not_touched(self):
        self.row = "pt2c021\t40\t19\t0\t0\n"
        with mock.patch("l2_agent.session.Session") as session, self.assertRaises(crowd.NotOurs):
            crowd.create(self.r, "")
        session.assert_not_called()
        self.assertFalse([q for q in self.sql if not q.startswith("SELECT")])

    def test_every_write_names_the_account(self):
        self.row = f"{self.r.account}\t1\t0\t0\t0\n"
        with mock.patch("l2_agent.session.Session") as session:
            session.return_value.connect.side_effect = ConnectionError("gone")
            with self.assertRaises(ConnectionError):
                crowd.create(self.r, "")
        writes = [q for q in self.sql if not q.startswith("SELECT")]
        self.assertEqual(len(writes), 2)
        self.assertTrue(all(f"account_name='{self.r.account}'" in q for q in writes))

    def test_taken_names_are_changed(self):
        people = crowd.plan(3)
        a, b, c = (p.name for p in people)
        self.row = f"{a.upper()}\tother\n{b}\t{people[1].account}\n"
        (old, new), = crowd.rename(people)
        self.assertEqual((old, people[0].name, people[1].name, people[2].name), (a, new, b, c))
        self.assertNotIn(new.lower(), {a.lower(), b.lower(), c.lower()})

    def test_a_failure_leaves_no_gm(self):
        rows = iter(["", f"{self.r.account}\t1\t0\t0\t0"])
        with mock.patch("l2_agent.session.Session") as session, \
                mock.patch.object(crowd.server, "sql", lambda q: self.sql.append(q) or (next(rows) if q.startswith("SELECT") else "")):
            session.return_value.connect.side_effect = [None, ConnectionError("gone")]
            with self.assertRaises(ConnectionError):
                crowd.create(self.r, "")
        self.assertIn("accesslevel=0", self.sql[-1])
        self.assertIn(self.r.name, self.sql[-1])

    def test_a_finished_one_is_left_alone(self):
        with mock.patch.object(crowd, "_row", lambda r: [str(self.r.level), str(self.r.class_id), "0", "0"]):
            self.assertEqual(crowd.create(self.r, ""), "there already")
        self.assertEqual(self.sql, [])


if __name__ == "__main__":
    unittest.main()
