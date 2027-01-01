"""
The windows of one agent process (``l2_agent.pilot``, ``l2_agent.window``) on fake connections: they enter the game one
after another, are served from the main pump, one that falls does not take the others along, and they leave together.

Run from ``l2_agent/``: ``python -m unittest tests.test_pilot``.
"""

import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from l2_agent import logctx, pilot, window
from l2_agent.journal import Journal
from l2_agent.pilot import Pilot
from l2_agent.session import SessionConfig
from l2_agent.window import DOWN, LEFT, UP, Window


class FakeSession:
    """What the pilot and a window use of a Session."""

    def __init__(self, cfg: SessionConfig, fail_pump_at: int | None = None):
        self.journal = Journal()
        self.cfg = cfg
        self.tickers = []
        self.pumps = 0
        self.left = self.closed = False
        self.fail_pump_at = fail_pump_at
        self.world = self.conn = None
        self.accounts_seen = []

    def pump(self, timeout: float = 0.05) -> None:
        self.pumps += 1
        self.accounts_seen.append(logctx.current())
        if self.fail_pump_at is not None and self.pumps >= self.fail_pump_at:
            raise ConnectionError("server closed the connection")
        for t in list(self.tickers):
            t(time.time())

    def leave(self) -> bool:
        self.left = True
        return True

    def close(self) -> None:
        self.closed = True


def cfg(account: str, ip: str = "10.0.0.1") -> SessionConfig:
    return SessionConfig(server_ip=ip, account=account, password=account + "pw")


class Fixture(unittest.TestCase):
    """Fake connections and a pilot that does not wait long."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        patches = [mock.patch.object(pilot, "LOGIN_GAP_S", (0.05, 0.05)), mock.patch.object(pilot, "SERVE_S", (0.0, 0.0)),
                   mock.patch.object(window, "RETRY_S", (0.1, 0.2))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.sessions: dict[str, list[FakeSession]] = {}
        self.fail_connect: dict[str, int] = {}
        self.fail_pump: dict[str, int] = {}

    def connect(self, login: SessionConfig) -> FakeSession:
        left = self.fail_connect.get(login.account, 0)
        if left:
            self.fail_connect[login.account] = left - 1
            raise ConnectionError("login refused")
        s = FakeSession(login, self.fail_pump.pop(login.account, None))
        self.sessions.setdefault(login.account, []).append(s)
        return s

    def window(self, account: str, ip: str = "10.0.0.1") -> Window:
        return Window(cfg(account, ip), state_dir=self.state, connect=self.connect)

    def run_main(self, main: FakeSession, seconds: float, until=None) -> None:
        end = time.time() + seconds
        while time.time() < end and not (until and until()):
            main.pump()
            time.sleep(0.005)


class PilotTest(Fixture):
    """Entering, serving, losing and leaving windows."""

    def test_windows_enter_one_after_another_and_are_served(self):
        ws = [self.window("buf1"), self.window("buf2")]
        p = Pilot(ws)
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.assertIn(p.serve, main.tickers)
        self.run_main(main, 3.0, until=lambda: all(w.state == UP for w in ws))
        self.assertTrue(all(w.state == UP for w in ws))
        self.assertEqual([w.pilot for w in ws], ["main", "main"])
        before = [self.sessions[w.account][0].pumps for w in ws]
        self.run_main(main, 0.2)
        after = [self.sessions[w.account][0].pumps for w in ws]
        self.assertTrue(all(a > b for a, b in zip(after, before)), "each window is pumped from the main pump")

    def test_login_gap(self):
        ws = [self.window("buf1"), self.window("buf2")]
        entered = {}
        real = self.connect

        def timed(login):
            entered[login.account] = time.time()
            return real(login)

        for w in ws:
            w.connect = timed
        with mock.patch.object(pilot, "LOGIN_GAP_S", (0.3, 0.3)):
            p = Pilot(ws)
            main = FakeSession(cfg("main"))
            p.attach(main)
            self.run_main(main, 3.0, until=lambda: all(w.state == UP for w in ws))
        self.assertGreaterEqual(entered["buf2"] - entered["buf1"], 0.28)

    def test_a_lost_window_enters_again_and_the_other_is_served(self):
        self.fail_pump["buf1"] = 3
        ws = [self.window("buf1"), self.window("buf2")]
        p = Pilot(ws)
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.run_main(main, 3.0, until=lambda: len(self.sessions.get("buf1", [])) >= 2 and ws[0].state == UP)
        self.assertEqual(ws[0].lost, 1)
        self.assertTrue(self.sessions["buf1"][0].closed)
        self.assertEqual(ws[0].state, UP)
        self.assertEqual(ws[1].state, UP)
        self.assertGreater(self.sessions["buf2"][0].pumps, 3)

    def test_a_refused_login_is_tried_again_later(self):
        self.fail_connect["buf1"] = 2
        w = self.window("buf1")
        p = Pilot([w])
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.run_main(main, 3.0, until=lambda: w.state == UP)
        self.assertEqual(w.state, UP)
        self.assertEqual(w.logins, 1)
        self.assertEqual(w.failures, 0)

    def test_connections_per_address(self):
        ws = [self.window("buf1"), self.window("buf2"), self.window("other", ip="10.0.0.2")]
        p = Pilot(ws, max_per_ip=2)
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.run_main(main, 1.5)
        self.assertEqual([w.state for w in ws], [UP, DOWN, UP], "main + buf1 fill the address; another one is free")

    def test_leave_all(self):
        ws = [self.window("buf1"), self.window("buf2")]
        p = Pilot(ws)
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.run_main(main, 3.0, until=lambda: all(w.state == UP for w in ws))
        with mock.patch.object(pilot.time, "sleep"):
            p.leave_all()
        self.assertTrue(all(self.sessions[w.account][0].left for w in ws))
        self.assertTrue(all(w.state == LEFT for w in ws))
        status = (self.state / "status" / "buf1.json").read_text()
        self.assertIn('"window": "left"', status)

    def test_log_lines_name_the_window(self):
        ws = [self.window("buf1")]
        p = Pilot(ws)
        main = FakeSession(cfg("main"))
        p.attach(main)
        self.run_main(main, 2.0, until=lambda: ws[0].state == UP)
        self.run_main(main, 0.1)
        self.assertEqual(set(self.sessions["buf1"][0].accounts_seen), {"buf1"})
        self.assertEqual(logctx.current(), "main")
        record = logging.LogRecord("x", logging.INFO, "", 0, "m", None, None)
        logctx.AccountFilter().filter(record)
        self.assertEqual(record.account, "main")

    def test_serving_does_not_nest(self):
        p = Pilot([])
        calls = []

        class Nested:
            state = UP
            account = "n"
            login = cfg("n")

            def serve(self, now):
                calls.append(now)
                p._next = 0.0
                p.serve(now)  # e.g. a window's pump that would end up in the pilot again

        p.windows = [Nested()]
        p.attach(FakeSession(cfg("main")))
        p.serve(time.time())
        self.assertEqual(len(calls), 1)

    def test_enter_runs_on_a_thread(self):
        gate = threading.Event()
        w = self.window("slow")
        real = self.connect
        w.connect = lambda login: (gate.wait(2.0), real(login))[1]
        p = Pilot([w])
        main = FakeSession(cfg("main"))
        p.attach(main)
        started = time.time()
        self.run_main(main, 0.3)
        self.assertLess(time.time() - started, 1.0, "the main pump goes on while a window enters")
        self.assertNotEqual(w.state, UP)
        gate.set()
        self.run_main(main, 2.0, until=lambda: w.state == UP)
        self.assertEqual(w.state, UP)


class SharedPolicyTest(unittest.TestCase):
    """The windows of a process share the combat model."""

    def test_one_onnx_session_per_model(self):
        model = Path(os.environ.get("L2_TEST_MODEL") or
                     Path(__file__).resolve().parents[1] / "checkpoints" / "agent" / "combat_policy.onnx")
        if not model.exists():
            self.skipTest(f"no model at {model}")
        from l2_client.policy import CombatPolicy

        a = CombatPolicy(model, threads=1, share_session=True)
        b = CombatPolicy(model, threads=1, share_session=True)
        c = CombatPolicy(model, threads=1)
        self.assertIs(a.session, b.session)
        self.assertIsNot(a.session, c.session)


if __name__ == "__main__":
    unittest.main()
