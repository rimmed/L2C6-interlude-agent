"""
The choice of the target over a party's log, without the game: what :class:`tactics.choice.TargetChoice` would hit where
the party of the log hit something, and what the difference is worth.

    python -m l2_agent.testing.target_replay playeraction20003.log --who Vexara [--from 13:08:02 --to 14:34:22]

The server's PlayerActionLogger writes for each action what its character sees: the monsters near with their HP, who has
hit them and which of them has the character as its target. The lines of all characters together give the fight.
"""

from __future__ import annotations

import argparse
import collections
import re
import statistics
import time
from dataclasses import dataclass, field

from ..roles import AGGRESSION, learns, role_of
from ..rooms.comfort import Member
from ..rooms.table import mob
from ..tactics.choice import TargetChoice
from ..tactics.plan import FightPlan
from ..tactics.view import FIGHT_S, OTHERS_DRINK, Ally, Foe, View, front_of, guess, taken_for
from .books import open_books

LINE = re.compile(r"^\S+ (\d\d):(\d\d):(\d\d\.\d+) (\S+) ([A-Z]+) ?(.*)")
ENV = re.compile(r"(\d+)#(\d+) L(\d+) d(\d+) hp(\d+) a\d+( me)?(?: by:(\S+))?")
ME = re.compile(r"\| me L(\d+) hp (\d+)/(\d+) mp (\d+)/(\d+)")
STATS = re.compile(r"L(\d+) .*?patk (\d+) .*?pdef (\d+) .*?aspd ([\d.]+) .*?cls (\d+)")
ON = re.compile(r"(?:^|[ >-])[^#|]*#(\d+)\((\d+) L(\d+)\)(?: hp (\d+)/(\d+))?")


@dataclass
class Seen:
    """One of the party as the log has it now."""

    level: int = 1
    patk: float = 0.0
    pdef: float = 0.0
    speed: float = 0.0
    class_id: int = 0
    hp: float = 1.0
    max_hp: float = 1.0
    mp: float = 1.0
    mp_left: float = 0.0
    target: int = 0
    struck: float = -99.0
    dead: bool = False


@dataclass
class Beast:
    npc_id: int
    level: int
    hp: float = 1.0
    max_hp: float = 0.0
    seen: float = 0.0
    on: str = ""
    on_at: float = -99.0
    by: dict[str, float] = field(default_factory=dict)
    far: dict[str, tuple[float, float]] = field(default_factory=dict)


class Replay:
    """The fight of a log, line after line."""

    def __init__(self):
        self.now = 0.0
        self.us: dict[str, Seen] = {}
        self.beasts: dict[int, Beast] = {}

    def feed(self, line: str) -> bool:
        m = LINE.match(line)
        if m is None:
            return False
        self.now = now = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        name, event, rest = m[4], m[5], m[6]
        me = self.us.setdefault(name, Seen())
        if event == "STATS":
            if (s := STATS.search(rest)) is not None:
                me.level, me.patk, me.pdef, me.speed, me.class_id = int(s[1]), float(s[2]), float(s[3]), float(s[4]), int(s[5])
            return True
        if event == "DIED":
            me.dead, me.hp = True, 0.0
        elif event in ("REVIVED", "TELEPORT"):
            me.dead = False
        if (s := ME.search(rest)) is not None:
            me.level, me.hp, me.max_hp, me.mp_left = int(s[1]), float(s[2]), float(s[3]), float(s[4])
            me.mp = me.mp_left / max(float(s[5]), 1.0)
            me.dead = me.hp <= 0
        head = rest.split(" | ", 1)[0]
        for e in ENV.finditer(rest.split("| env ", 1)[1]) if "| env " in rest else ():
            b = self.beasts.setdefault(int(e[2]), Beast(int(e[1]), int(e[3])))
            share = int(e[5]) / 100
            if share <= 0:
                self.beasts.pop(int(e[2]), None)
                continue
            b.seen, b.hp = now, min(share, b.hp + 0.01) if b.by and share < 1 else share
            b.far[name] = (float(e[4]), now)
            if e[6]:
                b.on, b.on_at = name, now
        on = ON.search(head)
        if on is not None and event in ("ATTACK", "DMG", "HIT", "TARGET", "KILL"):
            oid = int(on[1])
            if event == "KILL":
                self.beasts.pop(oid, None)
                return True
            b = self.beasts.setdefault(oid, Beast(int(on[2]), int(on[3])))
            b.seen = now
            if on[5]:
                b.max_hp, b.hp = float(on[5]), float(on[4]) / max(float(on[5]), 1.0)
            if event == "HIT":
                b.on, b.on_at = name, now
            else:
                me.target = oid
                if event in ("DMG", "ATTACK"):
                    b.by[name] = me.struck = now
        return True

    def view(self, who: str) -> View:
        now = self.now
        ids = {n: i + 1 for i, n in enumerate(sorted(self.us))}
        allies = {}
        for n, u in self.us.items():
            if u.dead or not u.class_id:
                continue
            role = role_of(u.class_id)
            role = "dps" if role == "spoiler" else role
            taunts = 1.0 if role == "tank" and learns(u.class_id, AGGRESSION, u.level) and u.mp_left > 50 else None
            allies[ids[n]] = Ally(Member(ids[n], u.level, role, max(u.hp, 1), max(u.max_hp, 1), u.patk, u.speed, u.pdef),
                                  u.target if u.target in self.beasts else 0, u.mp, taunts, OTHERS_DRINK)
        foes = {}
        for oid, b in self.beasts.items():
            by = frozenset(ids[n] for n, at in b.by.items() if now - at <= FIGHT_S)
            on = ids[b.on] if b.on and now - b.on_at <= FIGHT_S and b.on in self.us and not self.us[b.on].dead else 0
            if now - b.seen > 4.0 or not (by or on):
                continue
            kind = mob(b.npc_id) or guess(b.level, b.npc_id, b.max_hp)
            foes[oid] = Foe(oid, kind, max(kind.hp * b.hp, 1.0), on, by,
                            {ids[n]: d for n, (d, at) in b.far.items() if now - at < 3.0 and n in ids})
        front = front_of(allies)
        return View(now, ids[who], allies, taken_for(foes, front), front)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("log")
    p.add_argument("--who", required=True, help="the character whose choices are judged")
    p.add_argument("--from", dest="begin", default="00:00:00")
    p.add_argument("--to", dest="end", default="24:00:00")
    p.add_argument("--show", type=int, default=0, help="print so many of the dearest mistakes")
    args = p.parse_args()
    open_books()
    clock = lambda t: sum(float(x) * k for x, k in zip(t.split(":"), (3600, 60, 1)))
    begin, end = clock(args.begin), clock(args.end)
    replay, last = Replay(), 0.0
    seconds: collections.Counter = collections.Counter()
    split: collections.Counter = collections.Counter()
    why: collections.Counter = collections.Counter()
    saves, slow, worst, free = [], [], [], TargetChoice()
    with open(args.log, errors="replace") as lines:
        for line in lines:
            if not replay.feed(line) or not begin <= replay.now <= end or replay.now - last < 0.5:
                continue
            step, last = min(replay.now - last, 1.0), replay.now
            me = replay.us.get(args.who)
            if me is None or me.dead or replay.now - me.struck > 3.0:
                continue
            view = replay.view(args.who)
            if view.me not in view.allies or me.target not in view.foes:
                continue
            plan = FightPlan.default(view.allies)
            free.choose(view, plan)
            began = time.perf_counter()
            # as if we had held the target of the log until now
            choice = TargetChoice()
            choice.last = type(choice.last)(me.target, "hit", "as in the log")
            choice._since = replay.now - 10.0
            choice.changes = 0
            chosen = choice.choose(view, plan)
            slow.append(time.perf_counter() - began)
            seconds["fight"] += step
            seconds["same as the class"] += step * (chosen.object_id == me.target)
            common = view.shared
            if view.front == view.me or not common:
                continue
            seconds["with a common target"] += step
            if common == me.target:
                seconds["on it"] += step
                seconds["on it, the class would leave it"] += step * (chosen.object_id != common)
                continue
            seconds["apart"] += step
            foe = view.foes[me.target]
            hits = "itself" if foe.on == view.me else "the front" if foe.on == view.front else "nobody" if not foe.on else "another"
            kind = "right" if chosen.object_id == me.target else "should help the front" if chosen.object_id == common else "should take a third"
            split[f"{kind} (its target hits {hits})"] += step
            if chosen.object_id != me.target:
                cost = {o.target: o.cost for o in choice.options(view, plan)}
                if me.target in cost and chosen.object_id in cost:
                    saves.append(cost[me.target] - cost[chosen.object_id])
                    worst.append((round(saves[-1], 2), line[11:23], me.target, chosen.object_id, chosen.why, len(view.foes)))
            why[chosen.why] += step
    total = max(seconds["with a common target"], 1.0)
    for k, v in seconds.items():
        print(f"{k:36s} {v:7.0f} s")
    print(f"apart {seconds['apart'] / total:.0%} of the time with a common target; of that:")
    for k, v in split.most_common():
        print(f"  {v:6.0f} s {v / max(seconds['apart'], 1):4.0%}  {k}")
    if saves:
        print(f"a mistake costs {statistics.median(saves):.2f} bars of HP (median), {max(saves):.2f} at most")
    print(f"the class alone would change a living target {free.changes} times; "
          f"a choice takes {statistics.mean(slow) * 1000:.1f} ms ({max(slow) * 1000:.0f} at most)" if slow else "no fight")
    for row in sorted(worst, reverse=True)[:args.show]:
        print("  ", *row)


if __name__ == "__main__":
    main()
