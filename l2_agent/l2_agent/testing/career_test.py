"""
Test characters for the class quests: one human or dwarf per first class, raised to level 20 in the database, with some
adena and SP, standing in Gludin or the Dwarven Village. Then each plays on by itself (``python -m l2_agent``) and should change its class::

    python -m l2_agent.testing.career_test prepare     # create and raise them
    python -m l2_agent.testing.career_test run         # play; the PID for the watcher in checkpoints/agent/pc.pid
"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time

from ..config import STATE_DIR, State
from ..nicks import nick
from ..regions import RACES
from ..session import Session, SessionConfig
from ..store import FileStore
from . import server
from .gm import MASTER, command

MODEL = "checkpoints/agent/combat_policy.onnx"
#: account -> the first class it goes for
TESTERS = {"pcwa01": 1, "pckn01": 4, "pcro01": 7, "pcwi01": 11, "pccl01": 15, "pcsc01": 54, "pcar01": 56}
GLUDIN, DWARVEN_VILLAGE = (-80826, 149775, -3043), (115113, -178212, -901)
LEVEL, EXP, ADENA, SP = 20, 930_000, 150_000, 60_000


def base(class_id: int) -> int:
    return 53 if class_id >= 53 else 0 if class_id < 10 else 10


def login(account: str, class_id: int) -> Session:
    create = dict(name=nick(account), race=RACES[base(class_id)], female=False, class_id=base(class_id), hair_style=1, hair_color=1, face=0)
    s = Session(SessionConfig(account=account, password=account + "pw", model=MODEL, create=create))
    s.connect()
    s.idle(1.5)
    return s


def prepare(accounts: list[str]) -> None:
    for i, account in enumerate(accounts):
        class_id, name = TESTERS[account], nick(account)
        login(account, class_id).close()
        time.sleep(4.0)
        assert server.set_access(name, MASTER), name
        s = login(account, class_id)
        command(s, f"create_item 57 {ADENA}", 2.0)
        print(account, name, "adena", s.adena, flush=True)
        s.close()
        time.sleep(4.0)
        x, y, z = DWARVEN_VILLAGE if base(class_id) == 53 else GLUDIN
        server.set_position(name, x + 40 * i, y, z, access_level=0)
        server.sql(f"UPDATE characters SET level={LEVEL}, exp={EXP}, sp={SP} WHERE char_name='{name}' AND online=0")
        State(profession=class_id).save(FileStore().record("state", account))


def run(accounts: list[str]) -> None:
    (STATE_DIR / "pc.pid").write_text(str(os.getpid()))
    procs = {}
    stop = lambda *_: (_ for _ in ()).throw(KeyboardInterrupt())  # noqa: E731
    signal.signal(signal.SIGTERM, stop)
    try:
        for account in accounts:
            log = open(STATE_DIR / "fleet" / f"{account}.log", "a")
            procs[account] = subprocess.Popen(
                [sys.executable, "-u", "-W", "ignore", "-m", "l2_agent", "--account", account, "--password", account + "pw",
                 "--name", nick(account), "--class-id", str(base(TESTERS[account]))], stdout=log, stderr=subprocess.STDOUT)
            time.sleep(3.0)
        while any(p.poll() is None for p in procs.values()):
            time.sleep(5.0)
        print({a: p.returncode for a, p in procs.items()})
    except KeyboardInterrupt:
        for p in procs.values():
            p.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=("prepare", "run"))
    parser.add_argument("accounts", nargs="*", default=list(TESTERS))
    args = parser.parse_args()
    (prepare if args.what == "prepare" else run)(args.accounts or list(TESTERS))
