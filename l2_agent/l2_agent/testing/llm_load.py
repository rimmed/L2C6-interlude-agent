"""
A load test of the language model in play: parties of agents (a tank, a healer, a damage dealer) hunt at level ~32 in
places of their own, steered by ``python -m l2_agent.society run ... --llm --plan``, and the model's talk, its queue
and the machines are measured.

Everything runs from a folder of its own (``--run-dir``, default ``~/workspace/llmtest/l2_agent``) whose
``checkpoints/agent`` holds the test's state (minds, personas, social memory, journals) apart from the other agents;
the code and the models are links to this worktree and the shared checkpoints. Steps::

    python -m l2_agent.testing.llm_load plan    --parties 10 [--where catacombs|open]  # who, class, where (plan.json)
    python -m l2_agent.testing.llm_load rundir                         # the folder, the personas (no server)
    python -m l2_agent.testing.llm_load prepare                        # the server: characters, level, gear, place
    python -m l2_agent.testing.llm_load start   [--tools] [--forkhost] # tmux llmload: agents, society, monitor
    python -m l2_agent.testing.llm_load party                          # invitations and modes through the minds' ports
    python -m l2_agent.testing.llm_load stop
    python -m l2_agent.testing.llm_load report                         # the numbers of LLMLog, dialogs, journals

``prepare`` writes to the server's database (a new character per account, made master GM for the moment to get
its skills and gear, then access 0; level, class and place while it is offline), like the Seven Signs test does.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..forkhost.client import ForkHostClient

#: the worktree this module lies in (``l2_agent/`` of it)
HERE = Path(__file__).resolve().parents[2]
SHARED_CHECKPOINTS = Path.home() / "workspace" / "L2J_Mobius_fork" / "l2_agent" / "checkpoints"
RUN_DIR = Path.home() / "workspace" / "llmtest" / "l2_agent"
TMUX = "llmload"
#: the fork host's socket in the run folder (``start --forkhost``)
FORKHOST_SOCKET = Path("checkpoints/agent/forkhost.sock")
LEVEL, EXP = 32, 5_990_000
#: the classes of a party: (role, class, starting class, mage)
ROLES = (("tank", 4, 0, False), ("healer", 15, 10, True))
DAMAGE = ((1, 0, False), (7, 0, False), (11, 10, True))
#: D-grade gear by class; shots, potions
GEAR = {4: {129: 1, 2378: 1, 2411: 1, 2493: 1, 2425: 1}, 1: {159: 1, 393: 1, 2411: 1, 2425: 1},
        7: {225: 1, 393: 1, 2411: 1, 2425: 1}, 11: {189: 1, 437: 1, 470: 1, 2425: 1},
        15: {187: 1, 437: 1, 470: 1, 2425: 1}}
SUPPLIES = {57: 200_000, 1463: 5000, 3948: 3000, 1539: 50, 728: 30, 736: 3}
#: places a party is not sent to: others play there (Borvik, Bramwell and Mirena, the village test)
AVOID = ("Gludin", "Necropolis", "Talking Island", "Gludio")


@dataclass
class Member:
    """One character of the test: its account, name, role and class, its party and where it starts."""

    account: str
    name: str
    role: str
    class_id: int
    start_class: int
    mage: bool
    party: int
    x: int
    y: int
    z: int


def plan(parties: int, level: int = LEVEL, seed: int = 7, where: str = "catacombs") -> list[Member]:
    """The members of ``parties`` parties, each at a hunting place of its own."""
    from ..nicks import nick  # noqa: PLC0415

    rng = random.Random(seed)
    spots = catacomb_spots(parties, level) if where == "catacombs" else open_spots(parties, level)
    members = []
    for i, (x, y, z) in enumerate(spots):
        dd = DAMAGE[i % len(DAMAGE)]
        for j, (role, cls, start, mage) in enumerate((*ROLES, ("dps", *dd))):
            account = f"ptyllm{3 * i + j + 1:02d}"
            members.append(Member(account, nick(account), role, cls, start, mage, i,
                                  int(x) + rng.randint(-120, 120), int(y) + rng.randint(-120, 120), int(z) + 20))
    return _free_names(members)


def _free_names(members: list[Member]) -> list[Member]:
    """Another name for a member whose name a character on the server has already (read only)."""
    from ..nicks import nick  # noqa: PLC0415
    from . import server  # noqa: PLC0415

    names = ",".join(f"'{m.name}'" for m in members)
    taken = set(server.sql(f"SELECT char_name FROM characters WHERE char_name IN ({names})").split())
    for m in members:
        tries = 0
        while m.name in taken:
            tries += 1
            m.name = nick(f"{m.account}/{tries}")
    return members


#: the dungeons of level ~30-37: their rooms are the parties' places (entered by placing the characters offline:
#: the server lets a character log in inside; only the shrines are no-restart zones)
DUNGEONS = ("Catacombs/CatacombOfTheHeretic.xml", "Catacombs/NecropolisOfThePilgrims.xml")


def catacomb_spots(n: int, level: int = LEVEL, apart: float = 2400.0) -> list[tuple[float, float, float]]:
    """Rooms of the dungeons whose weakest monsters are about ``level``, at least ``apart`` from each other."""
    from ..kb import KB  # noqa: PLC0415

    kb = KB.shared()
    s = kb.knowledge.spawns
    s = s[s["file"].isin(DUNGEONS)].merge(kb.knowledge.npcs[["level", "type"]], left_on="npc_id", right_index=True)
    s = s[s["type"] == "Monster"]
    s = s.assign(gx=(s["cx"] // 1500).astype(int), gy=(s["cy"] // 1500).astype(int))
    rooms = s.groupby(["file", "gx", "gy"]).agg(lo=("level", "min"), hi=("level", "max"), mobs=("count", "sum"),
                                              x=("cx", "mean"), y=("cy", "mean"), z=("cz", "mean")).reset_index()
    rooms = rooms[(rooms["lo"] <= level + 1) & (rooms["hi"] <= level + 5)].sort_values(["lo", "mobs"],
                                                                                         ascending=[True, False])
    chosen: list[tuple[float, float, float]] = []
    for r in rooms.itertuples():
        if all(((r.x - x) ** 2 + (r.y - y) ** 2) ** 0.5 >= apart for x, y, _ in chosen):
            chosen.append((r.x, r.y, r.z))
        if len(chosen) == n:
            break
    return chosen


def open_spots(n: int, level: int = LEVEL, names: list[str] | None = None) -> list[tuple[float, float, float]]:
    """Hunting places in the open with the most monsters of the level, away from where others play (or ``names``)."""
    from ..kb import KB  # noqa: PLC0415

    kb = KB.shared()
    places = [{"place": name} for name in names] if names else [
        p for p in kb.hunting(level, below=3, above=2, limit=40)
        if not any(a.lower() in p["place"].lower() for a in AVOID)][:n]
    spots = []
    for place in places:
        spot = kb.sql("SELECT s.x, s.y, s.z FROM spawn_at s JOIN npcs n ON n.id = s.npc_id WHERE s.place = ? "
                      "AND n.type = 'Monster' AND n.level BETWEEN ? AND ? ORDER BY s.count DESC LIMIT 1",
                      [place["place"], level - 3, level + 2]).iloc[0]
        spots.append((float(spot.x), float(spot.y), float(spot.z)))
    return spots


def _members(run: Path, parties: int | None = None, first: int = 0) -> list[Member]:
    """The plan's members, of the parties ``first`` .. ``first + parties - 1`` when given."""
    members = [Member(**m) for m in json.loads((run / "plan.json").read_text())]
    return [m for m in members if parties is None or first <= m.party < first + parties]


def rundir(run: Path) -> None:
    """The run folder: links to the code and the models, a state folder of its own, the personas."""
    run.mkdir(parents=True, exist_ok=True)
    for name in ("l2_agent", "l2_client", "l2_actor", "l2_NN", "geo", "pyproject.toml"):
        link = run / name
        if not link.exists() and (HERE / name).exists():
            link.symlink_to(HERE / name)
    if not (run / ".venv").exists():
        (run / ".venv").symlink_to(SHARED_CHECKPOINTS.parent / ".venv")
    cp = run / "checkpoints"
    (cp / "agent" / "logs").mkdir(parents=True, exist_ok=True)
    for name in ("bc_v11", "rl_bc_v11q", "worldmap_tiles"):
        if not (cp / name).exists() and (SHARED_CHECKPOINTS / name).exists():
            (cp / name).symlink_to(SHARED_CHECKPOINTS / name)
    for f in (SHARED_CHECKPOINTS / "agent").iterdir():  # the models and data, not the state
        if f.is_file() and f.suffix in (".onnx", ".json", ".parquet") and not f.name.startswith("state_"):
            if not (cp / "agent" / f.name).exists():
                (cp / "agent" / f.name).symlink_to(f)
    for name in ("buff_from",):
        if (SHARED_CHECKPOINTS / "agent" / name).exists() and not (cp / "agent" / name).exists():
            (cp / "agent" / name).symlink_to(SHARED_CHECKPOINTS / "agent" / name)
    personas(run)


def personas(run: Path, seed: int = 11) -> None:
    """A persona per member, spread over the traits: every party has a talker and a quiet one, a risky one."""
    from ..persona import Persona  # noqa: PLC0415

    rng = random.Random(seed)
    folder = run / "checkpoints" / "agent" / "persona"
    folder.mkdir(parents=True, exist_ok=True)
    for m in _members(run):
        p = Persona.draw(m.account)
        k = int(m.account[-2:])
        p.traits["extraversion"] = round((0.15, 0.5, 0.88)[k % 3] + rng.uniform(-0.07, 0.07), 2)
        p.traits["agreeableness"] = round((0.8, 0.25, 0.55)[k % 3 if m.party % 2 else (k + 1) % 3]
                                          + rng.uniform(-0.07, 0.07), 2)
        p.traits["risk"] = round(rng.uniform(0.15, 0.9), 2)
        p.traits["honesty"] = round(rng.uniform(0.2, 0.9), 2)
        (folder / f"{m.name}.json").write_text(json.dumps(asdict(p), indent=1))


def prepare(run: Path) -> None:
    """The characters on the server (writes to its database; see the module's note)."""
    from ..session import Session, SessionConfig  # noqa: PLC0415
    from . import server  # noqa: PLC0415
    from .gm import MASTER, command  # noqa: PLC0415

    model = str(SHARED_CHECKPOINTS / "agent" / "combat_policy.onnx")
    for m in _members(run):
        if m.name in server.sql(f"SELECT char_name FROM characters WHERE char_name='{m.name}'"):
            print(f"{m.account} {m.name}: there already", flush=True)  # a run broken off goes on
            continue
        login = dict(account=m.account, password=m.account + "pw", model=model)
        create = dict(name=m.name, race=0, female=m.mage, class_id=m.start_class, hair_style=1, hair_color=1, face=0)
        s = Session(SessionConfig(**login, create=create))
        s.connect()
        s.close()
        time.sleep(4.0)
        server.sql(f"UPDATE characters SET level={LEVEL}, exp={EXP}, sp=0, classid={m.class_id}, "
                   f"base_class={m.class_id} WHERE char_name='{m.name}' AND online=0")
        assert server.set_access(m.name, MASTER), m.name
        s = Session(SessionConfig(**login))
        s.connect()
        s.idle(1.5)
        _all_skills(s, command)
        for item_id, count in {**GEAR[m.class_id], **SUPPLIES}.items():
            command(s, f"create_item {item_id} {count}", 1.2)
        s.close()
        time.sleep(4.0)
        assert server.set_position(m.name, m.x, m.y, m.z, access_level=0), m.name
        print(f"{m.account} {m.name} {m.role} class {m.class_id} party {m.party} at {m.x},{m.y},{m.z}", flush=True)


def move(run: Path, where: str, parties: int, first: int = 0, only: set[str] | None = None,
         level: int = LEVEL, names: list[str] | None = None) -> None:
    """Sets the parties (offline) at new hunting places, with their level back to the test's (writes to the server)."""
    from . import server  # noqa: PLC0415

    plan = [Member(**m) for m in json.loads((run / "plan.json").read_text())]
    n = max(m.party for m in plan) + 1
    spots = open_spots(n, level, names) if where == "open" else catacomb_spots(n, level)
    for m in plan:
        if not first <= m.party < first + parties or (only is not None and m.account not in only):
            continue
        x, y, z = spots[m.party % len(spots)]
        k = int(m.account[-2:]) % 5
        m.x, m.y, m.z = round(x + 60 * (k - 2)), round(y + 40 * (k % 2)), round(z)
        server.sql(f"UPDATE characters SET level={LEVEL}, exp={EXP} WHERE char_name='{m.name}' AND online=0")
        assert server.set_position(m.name, m.x, m.y, m.z, access_level=0), m.name
        print(f"{m.account} {m.name} party {m.party} at {m.x},{m.y},{m.z}", flush=True)
    (run / "plan.json").write_text(json.dumps([asdict(m) for m in plan], indent=1))


def _all_skills(s, command) -> None:
    """The GM gives itself every skill of its class and level (the command wants a target: itself)."""
    from l2_client import packets  # noqa: PLC0415

    x, y, z = s.position
    s.send(packets.build_action(s.char.object_id, int(x), int(y), int(z)))
    s.idle(1.0)
    command(s, "give_all_skills", 2.0)


def skills(run: Path, only: set[str] | None = None) -> None:
    """Every skill of its class for each character made before ``prepare`` targeted itself (writes to the server)."""
    from ..session import Session, SessionConfig  # noqa: PLC0415
    from . import server  # noqa: PLC0415
    from .gm import MASTER, command  # noqa: PLC0415

    model = str(SHARED_CHECKPOINTS / "agent" / "combat_policy.onnx")
    for m in _members(run):
        if only is not None and m.account not in only:
            continue
        if m.name not in server.sql(f"SELECT char_name FROM characters WHERE char_name='{m.name}' AND online=0"):
            print(f"{m.account} {m.name}: not there or online, left alone", flush=True)
            continue
        assert server.set_access(m.name, MASTER), m.name
        s = Session(SessionConfig(account=m.account, password=m.account + "pw", model=model))
        s.connect()
        s.idle(1.5)
        _all_skills(s, command)
        s.close()
        time.sleep(4.0)
        assert server.set_access(m.name, 0), m.name
        n = server.sql(f"SELECT count(*) FROM character_skills s JOIN characters c ON c.charId = s.charId "
                       f"WHERE c.char_name = '{m.name}'").strip()
        print(f"{m.account} {m.name} class {m.class_id}: {n} skills", flush=True)


def _tmux(*args: str) -> None:
    subprocess.run(["tmux", *args], check=True)


def _forkhost(run: Path, first: bool) -> ForkHostClient:
    """The fork host of the run (a tmux window ``forkhost``), started when it is not there; waits for its preload."""
    from ..forkhost.client import ForkHostClient  # noqa: PLC0415

    client = ForkHostClient(run / FORKHOST_SOCKET)
    if not client.ping():
        cmd = (f"cd {run} && .venv/bin/python -u -W ignore -m l2_agent.forkhost serve "
               f"2>&1 | tee -a checkpoints/agent/logs/forkhost.log")
        if first:
            _tmux("new-session", "-d", "-s", TMUX, "-n", "forkhost", cmd)
        else:
            _tmux("new-window", "-d", "-t", TMUX, "-n", "forkhost", cmd)
        if not client.wait_ready(300.0):
            raise RuntimeError("the fork host did not come up in 5 minutes (see logs/forkhost.log)")
    return client


def start(run: Path, tools: bool, plan_every: float, parties: int, first_party: int = 0, forkhost: bool = False) -> None:
    """
    The agents of ``parties`` parties (a window each), a society for them, the monitor; in tmux ``llmload``. Called
    again with ``first_party`` it adds parties (their own society) to the running test. ``forkhost``: the agents are
    forked from one host process (``l2_agent.forkhost``, its own window) instead, which shares their common data.
    """
    py = ".venv/bin/python -u -W ignore"
    members = _members(run, parties, first_party)
    first = subprocess.run(["tmux", "has-session", "-t", TMUX], capture_output=True).returncode != 0
    if forkhost:
        client = _forkhost(run, first)
        first = False
        for m in members:
            client.spawn(["--account", m.account, "--password", m.account + "pw", "--agent", m.name, "--mind"],
                         log=run / "checkpoints" / "agent" / "logs" / f"{m.account}.log")
            time.sleep(3.0)  # the logins one after another
    for m in ([] if forkhost else members):
        cmd = (f"cd {run} && {py} -m l2_agent --account {m.account} --password {m.account}pw --agent {m.name} "
               f"--mind 2>&1 | tee -a checkpoints/agent/logs/{m.account}.log")
        if first:
            _tmux("new-session", "-d", "-s", TMUX, "-n", m.account, cmd)
            first = False
        else:
            _tmux("new-window", "-d", "-t", TMUX, "-n", m.account, cmd)
        time.sleep(3.0)  # the logins one after another
    accounts = " ".join(m.account for m in members)
    flags = f"--llm --plan --own-talk --plan-every {plan_every:.0f}" + (" --tools" if tools else "")
    _tmux("new-window", "-d", "-t", TMUX, "-n", f"society{first_party}",
          f"cd {run} && {py} -m l2_agent.society run {accounts} {flags} 2>&1 "
          f"| tee -a checkpoints/agent/logs/society{first_party}.log")
    if first_party == 0:
        _tmux("new-window", "-d", "-t", TMUX, "-n", "monitor",
              f"cd {run} && {py} -m l2_agent.testing.llm_load monitor --run-dir {run}")


def party(run: Path, parties: int, first_party: int = 0, only: set[str] | None = None) -> None:
    """Each party's tank invites the others, they accept, the tank leads with its healer, the others follow."""
    from ..mind.port import append_line, mind_dir  # noqa: PLC0415

    os.chdir(run)
    members = _members(run, parties, first_party)
    by_party: dict[int, list[Member]] = {}
    for m in members:
        by_party.setdefault(m.party, []).append(m)

    def send(m: Member, kind: str, args: dict, why: str) -> None:
        append_line(mind_dir(m.account) / "commands.jsonl",
                    {"id": f"t{int(time.time() * 1000)}-{m.account}", "kind": kind, "args": args, "why": why})

    tanks = {p: next(m for m in group if m.role == "tank") for p, group in by_party.items()}
    others = {p: [m for m in group if m.role != "tank" and (only is None or m.account in only)]
              for p, group in by_party.items()}
    for k in range(max(len(o) for o in others.values())):  # one invitation open at a time per leader
        for p, tank in tanks.items():
            if k < len(others[p]):
                send(tank, "invite", {"player": others[p][k].name}, "load test: party")
        time.sleep(5.0)
        for p in tanks:
            if k < len(others[p]):
                send(others[p][k], "accept_invite", {}, "load test: party")
        time.sleep(3.0)
    for p, group in by_party.items():
        tank, healer = tanks[p], next(m for m in group if m.role == "healer")
        if only is None:
            send(tank, "lead", {"healer": healer.name}, "load test: hunt here")
        for m in others[p]:
            send(m, "party_play", {"leader": tank.name, "role": m.role}, "load test: play in the party")


def stop(run: Path) -> None:
    from ..forkhost.client import ForkHostClient, ForkHostError  # noqa: PLC0415

    client = ForkHostClient(run / FORKHOST_SOCKET, timeout=30.0)
    if client.ping():
        try:
            client.shutdown()  # the host stops its agents (they log out) and itself
            deadline = time.time() + 30.0
            while client.ping() and time.time() < deadline:
                time.sleep(1.0)
        except ForkHostError:
            pass
    subprocess.run(["tmux", "kill-session", "-t", TMUX], check=False)


def monitor(run: Path, every_s: float = 30.0) -> None:
    """Every ``every_s``: memory of the agents, the container's CPU, the server's load, the GPU's memory."""
    out = run / "checkpoints" / "agent" / "logs" / "monitor.csv"
    new = not out.exists()
    prev = _cpu()
    with out.open("a") as f:
        if new:
            f.write("time,agents,agents_rss_mb,mem_available_mb,cpu_pct,server_load1,server_java_pct,gpu_mem_mb,"
                    "agents_pss_mb\n")
        while True:
            time.sleep(every_s)
            cur = _cpu()
            busy = 100.0 * (1 - (cur[1] - prev[1]) / max(cur[0] - prev[0], 1))
            prev = cur
            n, rss, pss = _agents_memory(run)
            load, java = _server()
            f.write(f"{int(time.time())},{n},{rss},{_available()},{busy:.0f},{load},{java},{_gpu()},{pss}\n")
            f.flush()


def _cpu() -> tuple[int, int]:
    parts = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    return sum(parts), parts[3] + parts[4]


def _available() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) // 1024
    return -1


def _agents_memory(run: Path) -> tuple[int, int, int]:
    """
    Agents running, their RSS and PSS sum (MB). An agent is found by the pid its mind port writes
    (``mind/<account>/agent.json``), so the forked agents (whose command line is the fork host's) count too. The RSS
    sum counts a page shared by forks once per agent; the PSS sum is what they take together.
    """
    n = rss = pss = 0
    for path in (run / "checkpoints" / "agent" / "mind").glob("ptyllm*/agent.json"):
        try:
            pid = json.loads(path.read_text())["pid"]
            if Path(f"/proc/{pid}/cwd").resolve() != run.resolve():
                continue
            if "l2_agent" not in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace"):
                continue  # the pid of an agent that is gone, now another program's
            rollup = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        except (OSError, ValueError, KeyError):
            continue
        n += 1
        for line in rollup:
            if line.startswith("Rss:"):
                rss += int(line.split()[1]) // 1024
            elif line.startswith("Pss:"):
                pss += int(line.split()[1]) // 1024
    return n, rss, pss


def _server() -> tuple[str, str]:
    try:
        out = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "192.168.1.200",
                              "cat /proc/loadavg; top -b -n 2 -d 2 | awk '/^top/{n++} n==2 && $12==\"java\"{s+=$9} END{print s}'"],
                             capture_output=True, text=True, timeout=15).stdout.split("\n")
        return out[0].split()[0], (out[1].strip() if len(out) > 1 else "")
    except (OSError, subprocess.SubprocessError, IndexError):
        return "", ""


def _gpu() -> str:
    try:
        out = subprocess.run(["ssh", "-i", str(Path.home() / ".ssh" / "id_claude"), "-o", "IdentitiesOnly=yes",
                              "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "user@192.168.1.131",
                              "nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15).stdout.strip()
        return out.split("\n")[0]
    except (OSError, subprocess.SubprocessError):
        return ""


def report(run: Path, since: float = 0.0) -> str:
    """The model's numbers from ``dataset/llm`` (requests by role, queue and answer times, failures, refusals)."""
    rows = []
    for path in (run / "dataset" / "llm").rglob("*.jsonl"):
        for raw in path.read_text(encoding="utf-8").splitlines():
            r = json.loads(raw)
            if r["time"] >= since:
                rows.append(r)
    if not rows:
        return "no requests"
    span_min = max((max(r["time"] for r in rows) - min(r["time"] for r in rows)) / 60.0, 1e-6)
    lines = [f"{len(rows)} requests in {span_min:.1f} min"]
    for role in ("chat", "event", "plan"):
        rr = [r for r in rows if r["role"] == role]
        if not rr:
            continue
        q = sorted(r["queue_s"] or 0.0 for r in rr)
        wall = sorted((r["reply"] or {}).get("wall_s") or 0.0 for r in rr if r["reply"])
        failed = sum(1 for r in rr if r["check"] and r["check"].get("problem") in ("timeout", "expired")
                     or r["state"] == "expired")
        lookups = sum(1 for r in rr if r["check"] and "lookup" in r["check"])
        answers = [r for r in rr if r["check"] and "lookup" not in r["check"] and r["state"] != "expired"
                   and r["check"].get("problem") not in ("timeout", "expired")]
        firsts = [r for r in answers if not r.get("retry_of")]
        bad = {r["id"] for r in answers if not r["check"].get("ok")}
        language = [r for r in firsts if r["id"] in bad and _language(r["check"])]
        retried = {r["retry_of"]: r for r in answers if r.get("retry_of")}
        final_bad = [r for r in firsts if r["id"] in bad and (r["id"] not in retried or retried[r["id"]]["id"] in bad)]
        n = max(len(firsts), 1)
        lines.append(f"{role}: {len(rr)} ({len(rr) / span_min:.1f}/min, {lookups} lookups) | queue p50 {_q(q, .5)} "
                     f"p90 {_q(q, .9)} s | answer p50 {_q(wall, .5)} p90 {_q(wall, .9)} s | late/failed "
                     f"{100 * failed / len(rr):.0f}% | refused at first {100 * len(bad & {r['id'] for r in firsts}) / n:.0f}%"
                     f" (language {100 * len(language) / n:.0f}%), after the second try {100 * len(final_bad) / n:.0f}%")
    used = [r for r in rows if r["role"] in ("event", "plan") and r["used"]]
    kinds: dict[str, int] = {}
    for r in used:
        for c in r["used"]:
            kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    lines.append("commands sent: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def _language(check: dict) -> bool:
    """A refusal for English or Russian."""
    text = " ".join([str(check.get("problem") or ""), *map(str, check.get("errors") or [])])
    return "Latin" in text or "Russian" in text


def _q(xs: list[float], p: float) -> float:
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 2) if xs else 0.0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.llm_load", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=("plan", "rundir", "prepare", "skills", "start", "party", "stop", "monitor", "report", "move"))
    p.add_argument("--run-dir", type=Path, default=RUN_DIR)
    p.add_argument("--parties", type=int, default=3)
    p.add_argument("--where", choices=("catacombs", "open"), default="catacombs")
    p.add_argument("--first-party", type=int, default=0, help="start / party: from this party on")
    p.add_argument("--tools", action="store_true")
    p.add_argument("--forkhost", action="store_true", help="start: fork the agents from one host process")
    p.add_argument("--plan-every", type=float, default=900.0)
    p.add_argument("--since", type=float, default=0.0)
    p.add_argument("--only", default="", help="party / move / skills: only these accounts (comma separated)")
    p.add_argument("--places", default="", help="move: these hunting places, one per party (separated by ;)")
    p.add_argument("--level", type=int, default=LEVEL, help="move: places for monsters of about this level")
    args = p.parse_args(argv)
    run = args.run_dir
    if args.cmd == "plan":
        members = plan(args.parties, where=args.where)
        run.mkdir(parents=True, exist_ok=True)
        (run / "plan.json").write_text(json.dumps([asdict(m) for m in members], indent=1))
        for m in members:
            print(f"party {m.party}  {m.account}  {m.name:16} {m.role:6} class {m.class_id:2}  at {m.x},{m.y},{m.z}")
    elif args.cmd == "rundir":
        rundir(run)
    elif args.cmd == "prepare":
        prepare(run)
    elif args.cmd == "skills":
        skills(run, set(args.only.split(",")) if args.only else None)
    elif args.cmd == "start":
        start(run, args.tools, args.plan_every, args.parties, args.first_party, args.forkhost)
    elif args.cmd == "party":
        party(run, args.parties, args.first_party, set(args.only.split(",")) if args.only else None)
    elif args.cmd == "stop":
        stop(run)
    elif args.cmd == "monitor":
        monitor(run)
    elif args.cmd == "move":
        move(args.run_dir, args.where, args.parties, args.first_party,
             set(args.only.split(",")) if args.only else None, args.level,
             [x.strip() for x in args.places.split(";") if x.strip()] or None)
    elif args.cmd == "report":
        print(report(run, args.since))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
