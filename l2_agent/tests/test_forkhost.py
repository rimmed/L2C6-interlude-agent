"""
The fork host without a game server: a host process forks fake agents (a small ``main``) and the client drives it.

Run from ``l2_agent/``: ``python -m unittest tests.test_forkhost``.
"""

import os
import random
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path

from l2_agent.forkhost.child import ChildBoot
from l2_agent.forkhost.client import ForkHostClient, ForkHostError
from l2_agent.forkhost.host import ForkHost, account_of


def fake_main(argv: list[str]) -> int:
    """A stand-in agent: prints its argv, its name and a random number; ``--exit N`` ends at once, else it waits."""
    print("argv", " ".join(argv))
    print("comm", Path("/proc/self/comm").read_text().strip())
    print("random", random.random())
    sys.stdout.flush()
    if "--raise" in argv:
        raise RuntimeError("boom")
    if "--exit" in argv:
        return int(argv[argv.index("--exit") + 1])
    while True:
        time.sleep(0.1)


def fake_boot(account: str, argv: list[str], log: Path) -> ChildBoot:
    return ChildBoot(account, argv, log, main=fake_main)


def wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class AccountOfTest(unittest.TestCase):
    def test_forms(self):
        self.assertEqual(account_of(["--account", "a1", "--password", "p"]), "a1")
        self.assertEqual(account_of(["--account=a2"]), "a2")
        self.assertIsNone(account_of(["--password", "p"]))


class ForkHostTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="fh"))
        self.sock = self.dir / "host.sock"
        self.logs = self.dir / "logs"
        sys.stdout.flush()
        self.host_pid = os.fork()
        if self.host_pid == 0:
            code = 1
            try:
                code = ForkHost(self.sock, preloader=None, boot=fake_boot, log_dir=self.logs).serve()
            finally:
                os._exit(code)
        self.client = ForkHostClient(self.sock, timeout=5.0)
        self.assertTrue(self.client.wait_ready(10.0, every=0.05))

    def tearDown(self):
        try:
            os.kill(self.host_pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(self.host_pid, 0)

    def child(self, account: str) -> dict:
        return next(c for c in self.client.list() if c["account"] == account)

    def log_of(self, account: str) -> str:
        path = self.logs / f"{account}.log"
        return path.read_text() if path.exists() else ""

    def test_spawn_list_stop(self):
        started = self.client.spawn(["--account", "ac1", "--password", "pw"])
        self.assertTrue(started["alive"])
        self.assertTrue(wait_for(lambda: "random" in self.log_of("ac1")))
        log = self.log_of("ac1")
        self.assertIn("argv --account ac1 --password pw", log)
        self.assertIn("comm l2a:ac1", log)
        listed = self.child("ac1")
        self.assertTrue(listed["alive"])
        self.assertGreater(listed["pss_mb"], 0)
        self.assertEqual(self.client.stop("ac1"), ["ac1"])
        self.assertTrue(wait_for(lambda: not self.child("ac1")["alive"]))
        self.assertEqual(self.child("ac1")["returncode"], -signal.SIGTERM)

    def test_second_spawn_of_a_running_account_is_refused(self):
        self.client.spawn(["--account", "ac2", "--password", "pw"])
        with self.assertRaises(ForkHostError):
            self.client.spawn(["--account", "ac2", "--password", "pw"])

    def test_spawn_needs_an_account(self):
        with self.assertRaises(ForkHostError):
            self.client.spawn(["--password", "pw"])

    def test_exit_code_and_restart(self):
        self.client.spawn(["--account", "ac3", "--exit", "3"])
        self.assertTrue(wait_for(lambda: not self.child("ac3")["alive"]))
        self.assertEqual(self.child("ac3")["returncode"], 3)
        self.client.spawn(["--account", "ac3", "--exit", "0"])  # an account that exited may start again
        self.assertTrue(wait_for(lambda: self.child("ac3")["returncode"] == 0))

    def test_exception_is_logged_and_exits_1(self):
        self.client.spawn(["--account", "ac4", "--raise"])
        self.assertTrue(wait_for(lambda: not self.child("ac4")["alive"]))
        self.assertEqual(self.child("ac4")["returncode"], 1)
        self.assertIn("RuntimeError: boom", self.log_of("ac4"))

    def test_children_draw_different_numbers(self):
        for acc in ("ac5", "ac6"):
            self.client.spawn(["--account", acc])
        self.assertTrue(wait_for(lambda: all("random" in self.log_of(a) for a in ("ac5", "ac6"))))
        draws = {[line for line in self.log_of(a).splitlines() if line.startswith("random")][0] for a in ("ac5", "ac6")}
        self.assertEqual(len(draws), 2)

    def test_shutdown_stops_the_agents_and_the_host(self):
        pid = self.client.spawn(["--account", "ac7"])["pid"]
        self.client.shutdown()
        _, status = os.waitpid(self.host_pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)
        self.assertFalse(Path(f"/proc/{pid}").exists() and "l2a:" in Path(f"/proc/{pid}/comm").read_text())
        self.assertFalse(self.sock.exists())
        self.assertFalse(self.client.ping())
        self.host_pid = os.fork() or os._exit(0)  # tearDown waits for something

    def test_unknown_command(self):
        with self.assertRaises(ForkHostError):
            self.client.request({"cmd": "nope"})


class SecondHostTest(unittest.TestCase):
    def test_a_stale_socket_is_replaced(self):
        path = Path(tempfile.mkdtemp(prefix="fh")) / "host.sock"
        import socket

        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(path))
        s.close()  # a file left by a host that died
        host = ForkHost(path, preloader=None, boot=fake_boot)
        host._listen()
        try:
            self.assertTrue(path.exists())
        finally:
            host._close()


class PreloadTest(unittest.TestCase):
    def test_model_bytes_are_used(self):
        from l2_client import policy

        model = Path("checkpoints/agent/combat_policy.onnx")
        if not model.is_file():
            self.skipTest("no combat model")
        data = policy.preload_model(model)
        self.assertIs(policy._MODEL_BYTES[policy._model_key(model)], data)
        seen = []
        original = policy.CombatPolicy._open_session
        try:
            policy.CombatPolicy._open_session = lambda self, m, *a: seen.append(m)
            policy.CombatPolicy(str(model), threads=1)
        finally:
            policy.CombatPolicy._open_session = original
            policy._MODEL_BYTES.clear()
        self.assertIs(seen[0], data)

    def test_geomaps_of_a_process_share_the_index(self):
        from l2_agent.agent import GEODATA
        from l2_agent.geomap import GeoMap

        if not GEODATA.exists():
            self.skipTest("no geodata")
        a, b = GeoMap(), GeoMap()
        self.assertIs(a.index, b.index)
        self.assertIs(a.water, b.water)
        self.assertIsNot(a._regions, b._regions)  # what a map changes stays its own


if __name__ == "__main__":
    unittest.main()
