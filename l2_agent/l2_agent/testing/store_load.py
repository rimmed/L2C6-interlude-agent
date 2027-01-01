"""
How the store service bears many agents (:mod:`l2_agent.store.server`), with a database of its own; nothing of the game.

``python -m l2_agent.testing.store_load UNIX_SOCKET --agents 2000 --seconds 60 [--pid SERVER]``. Each agent first reads its
memory, as at a login, then saves at the rate measured on 2026-12-31 with 410 agents (2.3 pieces a minute for each, here
``--saves``). What the pieces hold is made up, of about the size of real ones. One more connection is the society, which
saves the people of all. Now and then a part of the history goes with a save (``--events``). Prints how long the answers took and what the service used.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import random
import socket
import statistics
import time
from pathlib import Path

#: what an agent reads at its login
LOGIN = ("persona", "aims", "needs", "roster", "prices", "demand", "clientele", "crafters", "circle", "account", "state",
         "status", "signs", "mode", "tuning", "clan", "commissions", "offline", "orders", "stockroom", "stowed")
OF_PLAYER = ("persona", "aims", "needs", "roster", "prices", "demand", "clientele", "crafters", "circle")
#: how often of a hundred saves it is which piece
OFTEN = {"status": 42, "prices": 22, "mode": 12, "demand": 8, "state": 8, "clientele": 8}
TICKS = os.sysconf("SC_CLK_TCK")


class Agent:
    def __init__(self, number: int, rng: random.Random, people: int):
        self.code, self.rng, self.people = f"load{number:04d}", rng, people
        now = time.time()
        self.prices = {str(rng.randrange(1, 9000)): [self._price(now) for _ in range(12)] for _ in range(40)}
        self.demand = [self._wish(now) for _ in range(150)]
        self.clientele = {self._who(): [now, 2500] for _ in range(60)}
        self.done = list(range(rng.randrange(20)))

    def _who(self) -> str:
        return f"load{self.rng.randrange(self.people):04d}"

    def _price(self, now: float) -> dict:
        return {"price": self.rng.randrange(10**6), "kind": "ask", "who": self._who(), "time": now, "count": 1}

    def _wish(self, now: float) -> list:
        return [now, self.rng.randrange(9000), "asked", 1.0, self._who()]

    def piece(self, kind: str):
        now, rng = time.time(), self.rng
        if kind == "prices":  # three new ones
            for rows in rng.sample(list(self.prices.values()), 3):
                rows[:] = [*rows[1:], self._price(now)]
            return self.prices
        if kind == "demand":
            self.demand = [*self.demand[2:], self._wish(now), self._wish(now)]
            return self.demand
        if kind == "clientele":
            self.clientele[self._who()] = [now, rng.randrange(1, 9000)]
            return self.clientele
        if kind == "state":
            return {"started": 1.0, "deaths": rng.randrange(99), "done_quests": self.done, "fruitless": {"5": rng.randrange(99)}}
        if kind == "mode":
            return {"kind": "hunt", "args": {"area": "Ruins"}, "why": "load", "time": now}
        return {"account": self.code, "name": self.code, "class_id": 1, "level": 20, "exp": rng.randrange(10**9), "sp": 5,
                "adena": rng.randrange(10**6), "area": "Ruins", "position": [1, 2, 3], "step": ["hunt"], "result": "",
                "skills": 9, "time": now}


class Line:
    """A connection with nothing around it."""

    def __init__(self, path: str, agent: str = ""):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(path)
        self.file = self.socket.makefile("rb")
        self.ask(m="hello", agent=agent, pid=os.getpid())

    def ask(self, **request):
        started = time.perf_counter()
        self.socket.sendall(json.dumps({"id": 1, **request}).encode() + b"\n")
        answer = json.loads(self.file.readline())
        if not answer["ok"]:
            raise RuntimeError(answer["err"])
        return answer["r"], time.perf_counter() - started


def _happened(a: Agent) -> list:
    now, rng = time.time(), a.rng
    if rng.random() < 0.1:
        return ["deal", {"at": now, "side": "sold", "item_id": rng.randrange(9000), "count": 1, "price": rng.randrange(10**5),
                         "person": a._who(), "channel": "store"}]
    if rng.random() < 0.15:
        return ["session", {"at": now, "state": "on", "level": 20, "exp": rng.randrange(10**9), "adena": 5}]
    return ["event", {"at": now, "source": "journal", "kind": "walk", "status": "failed", "reason": "no way", "seconds": 1.5,
                      "level": 20, "person": a._who(), "data": {"at": [1, 2, 3], "within": ["step", "journey"]}}]


def _agents(path: str, numbers: range, people: int, saves: float, events: float, go, over, out) -> None:
    rng = random.Random(numbers.start)
    agents = [(Agent(n, rng, people)) for n in numbers]
    lines, logins, took = [], [], []
    for a in agents:
        line, started = Line(path, a.code), time.perf_counter()
        for kind in LOGIN:
            line.ask(m="load", kind=kind, key=a.code)
        logins.append(time.perf_counter() - started)
        lines.append(line)
    for a, line in zip(agents, lines):
        for kind in OFTEN:
            line.ask(m="save", kind=kind, key=a.code, agent=a.code, data=a.piece(kind))
    out.put(("login", logins))
    go.wait()
    each, part = 60.0 / saves / len(agents), 0
    due = time.perf_counter()
    while not over.is_set():
        due += rng.expovariate(1.0) * each
        time.sleep(max(0.0, due - time.perf_counter()))
        i = rng.randrange(len(agents))
        kind = rng.choices(list(OFTEN), OFTEN.values())[0]
        if rng.random() < events / saves:
            part += 1
            lines[i].ask(m="append", key=agents[i].code, agent=agents[i].code, data=[_happened(agents[i])],
                         part=[f"load{numbers.start}", part])
        took.append(lines[i].ask(m="save", kind=kind, key=agents[i].code, agent=agents[i].code, data=agents[i].piece(kind))[1])
    out.put(("save", took))


def _society(path: str, people: int, lines_s: float, go, over, out) -> None:
    line, rng, took = Line(path), random.Random(0), []
    known = [{f"load{rng.randrange(people):04d}": {"attitude": 0.1, "facts": [], "met": 1.0, "seen": 1.0, "lines": [
        {"time": time.time(), "who": "x", "channel": "party", "text": "a line of a common length, as people write them"}
        for _ in range(15)]} for _ in range(25)} for _ in range(people)]
    for i, mine in enumerate(known):
        line.ask(m="save", kind="social", key=f"load{i:04d}", data={"agent": "", "people": mine})
    out.put(("login", []))
    go.wait()
    due = time.perf_counter()
    while not over.is_set():
        due += rng.expovariate(lines_s)
        time.sleep(max(0.0, due - time.perf_counter()))
        i = rng.randrange(people)
        p = rng.choice(list(known[i].values()))
        p["lines"] = [*p["lines"][-19:], {"time": time.time(), "who": "x", "channel": "party", "text": f"line {rng.random()}"}]
        took.append(line.ask(m="save", kind="social", key=f"load{i:04d}", data={"agent": "", "people": known[i]})[1])
    out.put(("society", took))


def _used(pid: int) -> tuple[float, int]:
    """Seconds of the processor, MB."""
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    rss = next(int(x.split()[1]) for x in Path(f"/proc/{pid}/status").read_text().splitlines() if x.startswith("VmRSS"))
    return (int(stat[11]) + int(stat[12])) / TICKS, rss // 1024


def _say(what: str, took: list[float]) -> None:
    if took:
        q = statistics.quantiles(took, n=100) if len(took) > 1 else took * 99
        print(f"{what}: {len(took)}, median {1000 * q[49]:.1f} ms, 95 % under {1000 * q[94]:.1f}, 99 % under {1000 * q[98]:.1f}, "
              f"longest {1000 * max(took):.0f}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("socket")
    p.add_argument("--agents", type=int, default=2000)
    p.add_argument("--seconds", type=float, default=60.0)
    p.add_argument("--saves", type=float, default=2.3, help="pieces an agent saves in a minute")
    p.add_argument("--events", type=float, default=0.9, help="rows of the history of an agent in a minute (2027-01-01 measured: 0.4 and the sales to merchants)")
    p.add_argument("--lines", type=float, default=20.0, help="lines of talk in a second, all agents together")
    p.add_argument("--processes", type=int, default=4)
    p.add_argument("--pid", type=int, nargs="*", default=[], help="processes to measure: the service, the database")
    args = p.parse_args()
    go, over, out = multiprocessing.Event(), multiprocessing.Event(), multiprocessing.Queue()
    step = -(-args.agents // args.processes)
    work = [multiprocessing.Process(target=_agents, daemon=True, args=(
        args.socket, range(i, min(i + step, args.agents)), args.agents, args.saves, args.events, go, over, out))
        for i in range(0, args.agents, step)]
    work.append(multiprocessing.Process(target=_society, args=(args.socket, args.agents, args.lines, go, over, out), daemon=True))
    started = time.perf_counter()
    for w in work:
        w.start()
    logins = [t for _ in work for t in out.get()[1]]
    line = Line(args.socket)
    while line.ask(m="stats")[0]["waiting"]:
        time.sleep(0.2)
    print(f"{args.agents} agents entered in {time.perf_counter() - started:.0f} s")
    _say("logins, all pieces read", logins)
    before, used = line.ask(m="stats")[0], [_used(pid) for pid in args.pid]
    go.set()
    time.sleep(args.seconds)
    after = line.ask(m="stats")[0]
    for pid, (cpu, _) in zip(args.pid, used):
        now, mb = _used(pid)
        print(f"process {pid}: {100 * (now - cpu) / args.seconds:.0f} % of a core, {mb} MB")
    over.set()
    took: dict[str, list[float]] = {}
    for _ in work:
        what, times = out.get()
        took.setdefault(what, []).extend(times)
    for what, times in took.items():
        _say(what, times)
    n = {k: after[k] - before[k] for k in ("saves", "written", "history", "flushes", "seconds", "refused")}
    print(f"{n['saves'] / args.seconds:.0f} pieces a second saved, {n['written'] / args.seconds:.0f} written, and {n['history'] / args.seconds:.0f} rows of the history, in {n['flushes']} "
          f"rounds of {1000 * n['seconds'] / max(n['flushes'], 1):.0f} ms; {n['refused']} refused, {after['waiting']} wait")


if __name__ == "__main__":
    main()
