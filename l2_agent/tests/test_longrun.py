"""
A long run without anybody watching (:mod:`l2_agent.longrun`): who is in the game, how a session ends, what the report
makes of the files. No server, no processes but one.

Run from ``l2_agent/``: ``python -m unittest tests.test_longrun``.
"""

import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from l2_agent.longrun import cli
from l2_agent.longrun.launcher import Launcher, Machine, Player
from l2_agent.longrun.report import RunReport
from l2_agent.longrun.supervisor import CRASHES, HANGS_S, LEAST_REST_S, RunSupervisor
from l2_agent.mind.directives import parse_command
from l2_agent.persona import Persona
from l2_agent.society.session_plan import SAME_SESSION_S, SessionPlan
from tests.party_world import CLASSES, World


class Process:
    """A process that ends when the test says so."""

    def __init__(self, pid):
        self.pid, self.code, self.signals = pid, None, []

    def poll(self):
        return self.code

    def terminate(self):
        self.signals.append("term")
        self.code = -15

    def kill(self):
        self.signals.append("kill")
        self.code = -9


class Fake:
    """The launcher of such processes."""

    def __init__(self):
        self.running, self.societies, self.left = {}, [], Machine(50_000, 50_000, 1.0, 900)

    def agent(self, player):
        self.running[player.account] = Process(len(self.running) + 100)
        return self.running[player.account]

    def society(self, players):
        self.societies.append(Process(len(self.societies) + 1))
        return self.societies[-1]

    def machine(self, pids):
        return self.left


class SupervisorTest(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.fake, self.now = Path(folder.name), Fake(), time.time()
        self.run_ = RunSupervisor([Player(f"a{i}", f"A{i}") for i in range(6)], 4, self.fake, self.folder,
                                  random.Random(1), self.folder / "mind", now=self.now)

    def steps(self, seconds, alive=True, every=2.0):
        until = self.now + seconds
        while self.now < until:
            self.now += every
            if alive:
                with mock.patch.object(self.run_, "_status_at", lambda seat: self.now):
                    self.run_.step(self.now)
            else:
                self.run_.step(self.now)

    @property
    def names(self):
        return {s.player.account for s in self.run_.playing}

    def lines(self, kind):
        rows = map(json.loads, (self.folder / "run.jsonl").read_text().splitlines())
        return [r for r in rows if r["kind"] == kind]

    def test_the_seats_are_filled_one_after_another(self):
        self.steps(4)
        self.assertEqual(len(self.names), 1)
        self.steps(30)
        self.assertEqual((len(self.names), len(self.fake.societies)), (4, 1))

    def test_a_rested_one_takes_the_seat_of_who_went_to_bed(self):
        self.steps(30)
        gone = next(iter(self.names))
        self.fake.running[gone].code = 0
        self.steps(10)
        self.assertEqual(len(self.names), 4)
        self.assertNotIn(gone, self.names)

    def test_with_nobody_rested_the_one_longest_in_bed_comes_back(self):
        self.steps(30)
        order = []
        for _ in range(3):
            order.append(sorted(self.names)[0])
            self.fake.running[order[-1]].code = 0
            self.steps(10)
        self.assertEqual(len(self.names), 3)
        self.steps(LEAST_REST_S)
        self.assertEqual(len(self.names), 4)
        self.assertIn(order[0], self.names)

    def test_a_crashed_one_comes_back_slower_each_time(self):
        self.steps(30)
        victim = sorted(self.names)[0]
        for _ in range(CRASHES):
            self.steps(700)
            if victim in self.names:
                self.fake.running[victim].code = 1
        self.steps(4)
        crashes = [c for c in self.lines("crashed") if c["account"] == victim]
        self.assertGreater(len(crashes), 3)
        self.assertEqual([c["pause_s"] for c in crashes[:3]], [20.0, 40.0, 80.0])
        self.assertEqual(len(self.names), 3)  # its seat is kept, its party waits
        self.steps(700)
        self.assertEqual(len(self.names), 4)
        self.assertIn(victim, self.names)

    def test_a_hanging_one_is_started_again(self):
        self.steps(30)
        first = dict(self.fake.running)
        self.steps(HANGS_S + 120, alive=False)
        self.assertEqual(len(self.lines("hangs")), 4)
        self.assertTrue(all(p.signals == ["term"] for p in first.values()))
        self.assertEqual(len(self.names), 4)

    def test_the_society_is_kept_alive(self):
        self.steps(30)
        self.fake.societies[0].code = 1
        self.steps(30)
        self.assertEqual(len(self.fake.societies), 2)

    def test_nobody_enters_a_full_machine(self):
        self.fake.left = Machine(500, 50_000, 1.0)
        self.steps(30)
        self.assertEqual(self.names, set())
        self.fake.left = Machine(5000, 50_000, 1.0)
        self.steps(90)
        self.assertEqual(len(self.names), 4)

    def test_the_end_lets_them_log_out_and_stops_the_rest(self):
        self.steps(30)
        for seat in self.run_.playing:
            (self.folder / "mind" / seat.player.account).mkdir(parents=True)
        polite = sorted(self.names)[:3]
        for account in polite:
            self.fake.running[account].code = 0
        with mock.patch("l2_agent.longrun.supervisor.SIGNAL_S", 0.3):
            self.run_.finish(logout_s=0.3)
        self.assertEqual(self.run_.playing, [])
        for account, process in self.fake.running.items():
            self.assertEqual(process.signals, [] if account in polite else ["term"])
            command = json.loads((self.folder / "mind" / account / "commands.jsonl").read_text())
            self.assertEqual(parse_command(command).kind, "log_out")
        self.assertEqual(self.lines("run_over")[0]["left"], [])

    def test_the_real_launcher(self):
        launcher = Launcher([], logs=self.folder / "logs")
        process = launcher._start("version", ["platform"])
        self.assertEqual(process.wait(20), 0)
        self.assertTrue((self.folder / "logs" / "version.log").read_text().strip())
        self.assertGreater(launcher.machine([]).disk_mb, 0)


class SessionPlanTest(unittest.TestCase):

    def setUp(self):
        self.plan = SessionPlan(Persona.draw("x"), random.Random(1))
        self.plan.begin(0.0)
        self.end = self.plan.ends_at + 1

    def kinds(self, status, now):
        out = self.plan.step(status, now)
        for c in out:
            parse_command(c)
        self.last = out[-1] if out else None
        return [c["kind"] for c in out]

    def test_to_the_market_the_store_and_out(self):
        goods = {"market": {"goods": [{"item_id": 1867}]}}
        self.assertEqual(self.kinds(goods, self.end - 60), [])
        self.assertEqual(self.kinds({**goods, "party": [{"name": "B"}]}, self.end), [])
        self.assertTrue(self.plan.ending)
        self.assertEqual(self.kinds(goods, self.end + 5), ["to_market"])
        self.assertEqual(self.kinds(goods, self.end + 10), [])
        self.plan.event({"kind": "directive_done", "id": self.last and "other"}, self.end + 11)
        self.assertEqual(self.kinds(goods, self.end + 12), [])
        self.plan.event({"kind": "directive_done", "id": self.plan._waits}, self.end + 300)
        self.assertEqual(self.kinds(goods, self.end + 301), ["offline_shop"])
        self.plan.event({"kind": "directive_failed", "id": self.plan._waits}, self.end + 320)
        self.assertEqual(self.kinds(goods, self.end + 321), ["log_out"])
        self.assertEqual(self.kinds(goods, self.end + 330), [])
        self.assertEqual(self.kinds(goods, self.end + 430), ["log_out"])

    def test_nothing_to_sell_is_just_out_and_the_way_does_not_last_for_ever(self):
        self.assertEqual(self.kinds({}, self.end), ["log_out"])
        plan = SessionPlan(Persona.draw("y"), random.Random(1))
        plan.begin(0.0)
        goods, end = {"market": {"goods": [1]}}, plan.ends_at + 1
        self.assertEqual(plan.step(goods, end)[0]["kind"], "to_market")
        self.assertEqual(plan.step(goods, end + 1600), [])
        self.assertEqual(plan.step(goods, end + 1601)[0]["kind"], "log_out")

    def test_a_dead_one_waits_and_a_crash_is_no_new_session(self):
        self.assertEqual(self.kinds({"dead": True}, self.end), [])
        self.assertFalse(self.plan.ending)
        ends = self.plan.ends_at
        self.plan.event({"kind": "agent_started"}, self.end + 60)
        self.assertEqual(self.plan.ends_at, ends)
        self.plan.event({"kind": "agent_started"}, self.end + SAME_SESSION_S + 60)
        self.assertGreater(self.plan.ends_at, ends)


class EveningTest(unittest.TestCase):
    """Parties whose members go to bed one by one, and the report about them."""

    def test_goodbyes_and_the_report(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            people = [(f"Agent{chr(97 + i)}", CLASSES[i % len(CLASSES)], 25 + i % 3) for i in range(12)]
            world = World(folder, people, 3, sessions=0.5)
            world.run(6 * 3600.0, 6.0)
            self.assertTrue(world.gone, "nobody went to bed")
            for name, at in world.gone.items():
                self.assertIsNone(world.party_of(name))
                self.assertFalse([s for s in world.said if s[1] == name and s[0] > at + 60])
            run = folder / "run"
            run.mkdir()
            rows = [{"time": 1_000_000.0, "kind": "run", "players": [[n, n] for n, _, _ in people]},
                    *({"time": 1_000_001.0, "kind": "started", "account": n} for n, _, _ in people),
                    {"time": 1_000_060.0, "kind": "sample", "online": 12, "rss_mb": 900, "available_mb": 4096},
                    {"time": world.now, "kind": "run_over"}]
            (run / "run.jsonl").write_text("\n".join(map(json.dumps, rows)))
            report = RunReport.read(run, folder / "mind", folder / "market")
            self.assertEqual(report.agents, 12)
            self.assertTrue(report.parties)
            self.assertEqual(report.in_party, {n for _, members in world.formed for n in members})
            self.assertLessEqual(max(p.size for p in report.parties), 5)
            self.assertIn("Частка часу в паті", report.text())


class ReportTest(unittest.TestCase):
    """Known files, known numbers."""

    def test_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            folder, t = Path(d), 1000.0
            adena = [{"item_id": 57, "count": 4500}]
            skins = [{"item_id": 1867, "count": 50}]
            events = {
                "a": [{"time": t, "kind": "agent_started"}, {"time": t + 600, "kind": "party_joined", "members": ["B"]},
                      {"time": t + 900, "kind": "party_changed", "joined": ["Stranger"], "left": []},
                      {"time": t + 1800, "kind": "party_left"},
                      {"time": t + 2000, "kind": "deal_done", "player": "B", "status": "done", "give": skins, "take": adena},
                      {"time": t + 2100, "kind": "deal_done", "player": "B", "status": "refused"},
                      {"time": t + 3600, "kind": "agent_stopped"}],
                "b": [{"time": t, "kind": "agent_started"}, {"time": t + 601, "kind": "party_joined", "members": ["A"]},
                      {"time": t + 900, "kind": "party_changed", "joined": ["Stranger"], "left": []},
                      {"time": t + 1000, "kind": "died"},
                      {"time": t + 1801, "kind": "party_left"},
                      {"time": t + 2003, "kind": "deal_done", "player": "A", "status": "done", "give": adena, "take": skins},
                      {"time": t + 2500, "kind": "chat", "own": True, "channel": "shout", "text": "WTS"},
                      {"time": t + 3600, "kind": "agent_stopped"}]}
            for account, lines in events.items():
                (folder / "mind" / account).mkdir(parents=True)
                (folder / "mind" / account / "events.jsonl").write_text("\n".join(map(json.dumps, lines)) + "\n{cut")
            (folder / "market").mkdir()
            (folder / "market" / "B.jsonl").write_text("\n".join(map(json.dumps, [
                {"time": t + 10, "kind": "store_open", "store": "sell"},
                {"time": t + 20, "kind": "store_deal", "count": 2, "price": 100},
                {"time": t - 20, "kind": "store_deal", "count": 2, "price": 100}])))
            (folder / "run.jsonl").write_text("\n".join(map(json.dumps, [
                {"time": t, "kind": "run", "players": [["a", "A"], ["b", "B"], ["c", "C"]]},
                {"time": t, "kind": "started", "account": "a"}, {"time": t, "kind": "started", "account": "b"},
                {"time": t + 3600, "kind": "run_over"}])))
            r = RunReport.read(folder, folder / "mind", folder / "market")
            self.assertEqual((r.agents, r.online_s, r.deaths, len(r.parties)), (2, 7200.0, 1, 1))
            self.assertEqual((r.parties[0].size, r.parties[0].members), (3, {"A", "B", "Stranger"}))
            self.assertAlmostEqual(r.parties[0].minutes, 20, delta=2)
            self.assertAlmostEqual(r.party_s / r.online_s, 1 / 3, delta=0.03)
            self.assertEqual(([x["adena"] for x in r.deals], r.broken_deals), ([4500], {"refused": 1}))
            self.assertEqual((r.store_deals, r.store_adena, r.stores["sell"]), (1, 200, 1))
            self.assertIn("на 4 500 адени", r.text())


class CommandLineTest(unittest.TestCase):
    """The command of the README reaches the society."""

    def test_what_stands_after_the_dashes_goes_to_the_society(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(cli, "KbClient"), \
                mock.patch.object(cli, "Launcher") as launcher, mock.patch.object(cli, "RunSupervisor") as run, \
                mock.patch.object(cli, "write_report", return_value=""):
            plan = Path(tmp) / "plan.json"
            plan.write_text('[{"account": "a", "name": "A"}]')
            cli.main(["run", str(plan), "--online", "100", "--hours", "10", "--", "--llm", "--plan"])
            self.assertEqual(launcher.call_args.args[0],
                             ["--parties", "--market-chat", "--sessions", "1.0", "--llm", "--plan"])
            self.assertEqual((run.call_args.args[1], run.return_value.run.call_args.args), (100, (10.0,)))
            cli.main(["run", str(plan), "--online", "1", "--hours", "1", "--no-parties"])
            self.assertEqual(launcher.call_args.args[0], ["--market-chat", "--sessions", "1.0"])


if __name__ == "__main__":
    unittest.main()
