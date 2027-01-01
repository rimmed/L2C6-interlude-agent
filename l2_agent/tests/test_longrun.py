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

from l2_agent.journal import Journal
from l2_agent.longrun import cli
from l2_agent.longrun.launcher import Launcher, Machine, Player
from l2_agent.longrun.play import OPEN, Places, PlayReport
from l2_agent.longrun.ramp import Ramp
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
        self.running, self.societies, self.tidied, self.left = {}, [], [], Machine(50_000, 50_000, 1.0, 900)

    def agent(self, player):
        self.running[player.account] = Process(len(self.running) + 100)
        return self.running[player.account]

    def society(self, players):
        self.societies.append(Process(len(self.societies) + 1))
        return self.societies[-1]

    def machine(self, pids):
        return self.left

    def tidy(self):
        self.tidied.append(Process(len(self.tidied) + 500))
        return self.tidied[-1]


class RampTest(unittest.TestCase):

    def grow(self, ramp, mb_each, cpu_each, minutes=200):
        now, lines = 1000.0, []
        online = 0
        for _ in range(minutes):
            now += 60.0
            line = ramp.look(now, online, 36_000 - int(mb_each * online), 40_000, 0.95 - cpu_each * online)
            lines += [line] if line else []
            online = ramp.target
        return lines

    def test_it_grows_while_the_reserve_holds(self):
        ramp = Ramp([100, 150, 200, 250, 300], hold_s=600.0)
        lines = self.grow(ramp, 100.0, 0.001)
        # 250 leave 11,000 of 40,000 MB; 300 would leave 6,000
        self.assertEqual((ramp.target, ramp.stopped), (250, True))
        self.assertEqual([x["goes_on"] for x in lines], [True, True, True, False])

    def test_the_processor_and_the_others_memory_count(self):
        ramp = Ramp([100, 200], hold_s=600.0)
        self.grow(ramp, 10.0, 0.004)
        self.assertEqual(ramp.target, 100)  # 200 would leave 15 %
        ramp = Ramp([100, 200], hold_s=600.0, spare_mb=8000)
        self.grow(ramp, 100.0, 0.0)
        self.assertEqual(ramp.target, 100)

    def test_a_step_that_never_fills_is_not_judged(self):
        ramp = Ramp([100, 200], hold_s=60.0)
        for i in range(100):
            self.assertIsNone(ramp.look(i * 60.0, 90, 30_000, 40_000, 0.9))


class QuestLogTest(unittest.TestCase):

    def test_the_journal_notes_what_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "a.jsonl")
            for before, now in ((None, {5: 1}), ({5: 1}, {5: 1}), ({5: 1}, {5: 2, 42: 1}), ({5: 2, 42: 1}, {42: 1})):
                journal.quests(before, now)
            rows = [json.loads(line) for line in (Path(tmp) / "a.jsonl").read_text().splitlines()]
        self.assertEqual([(r.get("has"), r.get("started"), r.get("gone"), r.get("advanced")) for r in rows],
                         [({"5": 1}, None, None, None), (None, [42], [], {"5": 2}), (None, [], [5], {})])


class PlayReportTest(unittest.TestCase):

    def test_places_quests_and_growth(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)

        def write(path, rows):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(r) + "\n" for r in rows))

        write(root / "run.jsonl", [{"time": 0.0, "kind": "run", "players": [["a", "Anna"], ["b", "Bob"]]},
                                   {"time": 1.0, "kind": "started", "account": "a"}, {"time": 5000.0, "kind": "run_over"}])
        beat = {"kind": "heartbeat", "adena": 10}
        write(root / "mind" / "a" / "events.jsonl", [
            {"time": 2.0, "kind": "agent_started"}, {**beat, "time": 60.0, "at": [0, 0, 0], "level": 15, "exp": 100, "kills": 0},
            {**beat, "time": 150.0, "at": [100, 0, 0], "level": 16, "exp": 300, "kills": 4},
            {"time": 160.0, "kind": "died", "at": [90, 0, 0]},
            {"time": 170.0, "kind": "chat", "own": True, "channel": "shout", "text": "hi"},
            {**beat, "time": 2000.0, "at": [90000, 0, 0], "level": 16, "exp": 300, "kills": 4}])
        write(root / "journal" / "a.jsonl", [
            {"time": 10.0, "kind": "quest_log", "has": {"5": 1}, "class_id": 10},
            {"time": 20.0, "kind": "quest_log", "started": [42, 43], "gone": [], "advanced": {}},
            {"time": 30.0, "kind": "quest_log", "started": [], "gone": [], "advanced": {"42": 2}},
            {"time": 35.0, "kind": "quest_items", "quest": 42, "got": {"7": 3}, "handed": {}},
            {"time": 36.0, "kind": "quest_items", "quest": 42, "got": {}, "handed": {"7": 2}},
            {"time": 39.0, "kind": "quest_abort", "status": "ok", "quest": 43},
            {"time": 40.0, "kind": "quest_log", "started": [], "gone": [43], "advanced": {}},
            {"time": 50.0, "kind": "quest_log", "started": [], "gone": [42], "advanced": {}},
            {"time": 50.0, "kind": "step", "step": ["quest", 42], "status": "ok", "seconds": 30.0},
            {"time": 160.0, "kind": "death", "attackers": ["Wolf"]}])
        r = PlayReport.read(root, root / "mind", root / "market", root / "journal", Places([("Ruins", 0.0, 0.0)]))
        a, = r.agents
        self.assertEqual((a.seconds, a.kills, a.deaths, a.quests), (90.0, 4, 1, {42, 43}))
        self.assertEqual((r.kills_in["Ruins"], r.deaths_in["Ruins"], r.who_in[OPEN]), (4, 1, {"Anna"}))
        self.assertEqual((r.quests[42].done["Anna"], r.quests[42].advanced, r.quests[43].gave_up, r.quests[5].had),
                         (1, 1, {"Anna"}, {"Anna"}))
        self.assertEqual((r.quests[42].got, r.quests[42].handed), (3, 2))
        self.assertFalse(r.quests[43].done)
        text = r.write(root, lambda n: f"q{n}")
        self.assertIn("Wolf 1", text)
        for name in ("agents", "places", "quests", "chat"):
            self.assertGreater(len((root / f"{name}.csv").read_text().splitlines()), 1)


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

    def test_the_logs_are_put_away_once_a_day(self):
        self.steps(20)
        self.assertEqual(len(self.fake.tidied), 1)
        self.fake.tidied[0].code = 1
        self.steps(4)
        self.assertEqual(len(self.lines("logs_not_tidied")), 1)
        with mock.patch("l2_agent.longrun.supervisor.day_of", lambda _t: "a day"):
            self.now += 3600.0
            self.steps(4)
            self.assertEqual(len(self.fake.tidied), 2)
            self.fake.tidied[1].code = 0
            self.steps(20)
            self.assertEqual(len(self.fake.tidied), 2)
        with mock.patch("l2_agent.longrun.supervisor.day_of", lambda _t: "the next"):
            self.steps(4)
        self.assertEqual(len(self.fake.tidied), 3)

    def test_a_ramp_and_a_number_by_hand(self):
        self.run_.ramp = Ramp([2, 4], hold_s=120.0)
        self.fake.left = Machine(30_000, 50_000, 1.0, 900, 40_000, 0.9)
        self.steps(60)
        self.assertEqual(len(self.names), 2)
        self.steps(300)
        self.assertEqual(len(self.names), 4)
        self.assertTrue(self.lines("ramp")[0]["goes_on"])
        self.run_.by_hand.write_text("1")
        self.assertEqual(self.run_.online, 1)  # nobody new comes; who plays goes on
        self.steps(20)
        self.assertEqual(len(self.names), 4)

    def test_the_hours_count_from_a_number_in_the_game(self):
        clock = [self.now]

        def tick(seconds):
            clock[0] += max(seconds, 1.0)

        with mock.patch("l2_agent.longrun.supervisor.time") as t, mock.patch.object(self.run_, "finish"), \
                mock.patch.object(self.run_, "_status_at", lambda seat: clock[0]):
            t.time.side_effect, t.sleep.side_effect = lambda: clock[0], tick
            self.run_.run(self.now + 1e5, count_from=3, hours=1.0)
        line, = self.lines("counting")
        self.assertEqual(line["online"], 3)
        self.assertAlmostEqual(clock[0], line["until"], delta=3.0)
        self.assertEqual(cli.counting(self.folder), line["until"])

    def test_without_memory_somebody_goes_to_bed(self):
        self.steps(60)
        self.fake.left = Machine(3000, 50_000, 1.0, 900)
        self.steps(60)
        line = self.lines("shed")[0]
        commands = (self.folder / "mind" / line["account"] / "commands.jsonl").read_text()
        self.assertEqual(parse_command(json.loads(commands.splitlines()[0])).kind, "log_out")

    def test_a_run_is_taken_up_again(self):
        self.steps(120)
        self.assertEqual(cli.begin_of(self.folder), self.lines("run")[0]["time"])
        self.assertEqual(cli.reached(self.folder), 4)
        self.assertEqual(cli.begin_of(self.folder / "none"), 0.0)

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
            self.assertEqual(run.call_args.args[1], 100)
            self.assertAlmostEqual(run.return_value.run.call_args.args[0], time.time() + 36000.0, delta=60.0)
            cli.main(["run", str(plan), "--online", "1", "--hours", "1", "--no-parties"])
            self.assertEqual(launcher.call_args.args[0], ["--market-chat", "--sessions", "1.0"])


if __name__ == "__main__":
    unittest.main()
