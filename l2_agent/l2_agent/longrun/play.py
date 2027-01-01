"""
How the agents of a run played (:class:`PlayReport`): where they were and hunted, which quests they took and what became
of them, what they sold to merchants, how they grew, what killed them. From the files they leave anyway (the minds'
events, the journals, the market logs); beside the text it writes ``agents.csv`` (a row an agent), ``places.csv``,
``quests.csv`` and ``chat.csv`` (every line said) into the run's folder. The text is in Ukrainian.
"""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Callable

from ..config import STATE_DIR
from ..market.journal import MARKET_DIR
from ..mind.port import MIND_DIR
from ..store.rawjournal import RawJournal
from .report import OPEN_END_S, character_name

#: between two heartbeats farther apart than this the agent was not in the game
GAP_S = 240.0
#: farther than this from every named place: "in the open"; this near to a town's name it is the town
PLACE_REACH, TOWN_REACH = 12000.0, 4500.0
OPEN = "без назви поруч"
#: lines of the lists in the text
TOP = 15


@dataclass
class Agent:
    """One agent of the run."""

    name: str
    account: str
    class_id: int = 0
    first: dict = field(default_factory=dict)
    last: dict = field(default_factory=dict)
    seconds: float = 0.0
    kills: int = 0
    deaths: int = 0
    places: Counter = field(default_factory=Counter)
    steps: Counter = field(default_factory=Counter)
    quests: set = field(default_factory=set)
    npc_adena: int = 0


@dataclass
class Quest:
    """What the agents did with one quest."""

    #: agents that got it, that had it already at the start, that gave it up
    took: set = field(default_factory=set)
    had: set = field(default_factory=set)
    gave_up: set = field(default_factory=set)
    #: it left the quest list otherwise: finished (a quest that repeats: each time)
    done: Counter = field(default_factory=Counter)
    advanced: int = 0
    #: quest items its monsters gave and its NPCs took: many quests go on without a new cond
    got: int = 0
    handed: int = 0
    tries: Counter = field(default_factory=Counter)
    seconds: float = 0.0


@dataclass
class PlayReport:
    agents: list[Agent] = field(default_factory=list)
    quests: dict[int, Quest] = field(default_factory=lambda: defaultdict(Quest))
    #: place -> seconds, kills, deaths, agents
    time_in: Counter = field(default_factory=Counter)
    kills_in: Counter = field(default_factory=Counter)
    deaths_in: Counter = field(default_factory=Counter)
    who_in: dict[str, set] = field(default_factory=lambda: defaultdict(set))
    killers: Counter = field(default_factory=Counter)
    npc: Counter = field(default_factory=Counter)
    chat: list[tuple] = field(default_factory=list)

    @classmethod
    def read(cls, folder: Path, mind_root: Path | None = None, market_root: Path | None = None,
             journal_root: Path | None = None, place: Callable[[float, float], str] | None = None) -> "PlayReport":
        r = cls()
        run = list(RawJournal(folder / "run.jsonl").lines())
        first = next(line for line in run if line["kind"] == "run")
        since = first["time"]
        until = run[-1]["time"] + (0.0 if run[-1]["kind"] == "run_over" else OPEN_END_S)
        played = {line["account"] for line in run if line["kind"] == "started"}
        place = place or Places()
        for account, name in first["players"]:
            if account not in played:
                continue
            a = Agent(character_name(account, name, mind_root), account)
            r.agents.append(a)
            r._events(a, RawJournal((mind_root or MIND_DIR) / account / "events.jsonl").lines(since, until), place)
            r._journal(a, RawJournal((journal_root or STATE_DIR / "journal") / f"{account}.jsonl").lines(since, until))
            for line in RawJournal((market_root or MARKET_DIR) / f"{name}.jsonl").lines(since, until):
                if line.get("kind") == "npc_sell":
                    a.npc_adena += int(line.get("adena") or 0)
        return r

    def _events(self, a: Agent, lines, place) -> None:
        before = None
        for e in lines:
            kind = e.get("kind")
            if kind == "agent_started":
                before = None
            elif kind == "heartbeat":
                a.first = a.first or e
                a.last = e
                where = place(*e["at"][:2])
                self.who_in[where].add(a.name)
                kills = int(e.get("kills") or 0)
                if before is not None and e["time"] - before["time"] <= GAP_S:
                    seconds = e["time"] - before["time"]
                    a.seconds += seconds
                    a.places[where] += seconds
                    self.time_in[where] += seconds
                    more = max(kills - int(before.get("kills") or 0), 0)
                    a.kills += more
                    self.kills_in[where] += more
                before = e
            elif kind == "died":
                a.deaths += 1
                self.deaths_in[place(*e["at"][:2])] += 1
            elif kind == "chat" and e.get("own"):
                self.chat.append((e["time"], a.name, e.get("channel"), e.get("text")))

    def _journal(self, a: Agent, lines) -> None:
        given_up: set[int] = set()
        for e in lines:
            kind = e.get("kind")
            a.class_id = e.get("class_id") or a.class_id
            if kind == "step":
                step = e.get("step") or ["?"]
                a.steps[str(step[0])] += float(e.get("seconds") or 0.0)
                if step[0] == "quest" and len(step) > 1:
                    q = self.quests[int(step[1])]
                    q.tries[e.get("status")] += 1
                    q.seconds += float(e.get("seconds") or 0.0)
            elif kind == "quest_abort" and e.get("status") == "ok":
                given_up.add(int(e["quest"]))
                self.quests[int(e["quest"])].gave_up.add(a.name)
            elif kind == "quest_items":
                q = self.quests[int(e["quest"])]
                q.got += sum((e.get("got") or {}).values())
                q.handed += sum((e.get("handed") or {}).values())
            elif kind == "quest_log":
                for q in e.get("has") or ():
                    self.quests[int(q)].had.add(a.name)
                for q in e.get("started") or ():
                    self.quests[int(q)].took.add(a.name)
                    a.quests.add(int(q))
                    given_up.discard(int(q))
                for q in e.get("advanced") or ():
                    self.quests[int(q)].advanced += 1
                for q in e.get("gone") or ():
                    if int(q) in given_up:
                        given_up.discard(int(q))
                    else:
                        self.quests[int(q)].done[a.name] += 1
            elif kind == "death":
                self.killers.update(set(e.get("attackers") or ["невідомо хто"]))
            elif kind in ("buy", "sell"):
                self.npc[kind, e.get("status")] += 1

    # ------------------------------------------------------------------

    def write(self, folder: Path, quest_name: Callable[[int], str] | None = None) -> str:
        """The tables into ``folder``; the text."""
        quest_name = quest_name or quest_names()
        _table(folder / "agents.csv", "name,account,class,level_from,level_to,exp,adena,hours,kills,deaths,place,"
               "quests_taken,npc_adena,steps", (
                   (a.name, a.account, a.class_id, a.first.get("level"), a.last.get("level"),
                    int(a.last.get("exp") or 0) - int(a.first.get("exp") or 0),
                    int(a.last.get("adena") or 0) - int(a.first.get("adena") or 0), round(a.seconds / 3600.0, 2),
                    a.kills, a.deaths, next((p for p, _ in a.places.most_common(1)), ""),
                    " ".join(map(str, sorted(a.quests))), a.npc_adena,
                    " ".join(f"{k}:{v / 60:.0f}" for k, v in a.steps.most_common(6))) for a in self.agents))
        _table(folder / "places.csv", "place,hours,agents,kills,deaths", (
            (p, round(s / 3600.0, 2), len(self.who_in[p]), self.kills_in[p], self.deaths_in[p])
            for p, s in self.time_in.most_common()))
        _table(folder / "quests.csv", "quest,name,took,had,done,gave_up,advanced,got,handed,step_ok,step_failed,hours", (
            (n, quest_name(n), len(q.took), len(q.had), sum(q.done.values()), len(q.gave_up), q.advanced, q.got, q.handed, q.tries["ok"],
             q.tries["failed"], round(q.seconds / 3600.0, 2)) for n, q in sorted(self.quests.items())))
        _table(folder / "chat.csv", "time,name,channel,text", sorted(self.chat, key=lambda c: c[0]))
        return self.text(quest_name)

    def text(self, quest_name: Callable[[int], str]) -> str:
        whole = sum(self.time_in.values()) or 1.0
        grown = [a for a in self.agents if a.first and a.last]
        exp = [(int(a.last.get("exp") or 0) - int(a.first.get("exp") or 0)) / (a.seconds / 3600.0)
               for a in grown if a.seconds > 1800.0]
        steps = Counter()
        for a in self.agents:
            steps.update(a.steps)
        all_steps = sum(steps.values()) or 1.0
        out = ["## Де були", ""]
        out += [f"- {p}: {100.0 * s / whole:.0f} % часу, агентів {len(self.who_in[p])}, убито {self.kills_in[p]}, "
                f"смертей {self.deaths_in[p]}" for p, s in self.time_in.most_common(TOP)] or ["- немає даних"]
        out += ["", "## Квести", ""]
        ranked = sorted(self.quests.items(), key=lambda i: (-len(i[1].took), -i[1].tries["ok"], i[0]))
        out += [f"- {quest_name(n)} ({n}): взяли {len(q.took)}, мали раніше {len(q.had)}, завершено "
                f"{sum(q.done.values())}, кинули {len(q.gave_up)}, кроків вперед {q.advanced}, зібрано речей {q.got}, здано {q.handed}; спроб вдалих "
                f"{q.tries['ok']}, невдалих {q.tries['failed']}" for n, q in ranked[:TOP]] or ["- немає"]
        out += ["", "## Чим займалися", "",
                "- " + (", ".join(f"{k} {100.0 * v / all_steps:.0f} %" for k, v in steps.most_common(12)) or "немає даних"),
                "", "## Зростання", "",
                f"- Рівні на початку: {_levels(a.first.get('level') for a in grown)}",
                f"- Рівні в кінці: {_levels(a.last.get('level') for a in grown)}",
                f"- Досвіду за годину, половина агентів більше ніж: {int(median(exp)) if exp else 0}",
                "", "## Торговці NPC", "",
                f"- Продажів вдалих {self.npc['sell', 'ok']}, невдалих {self.npc['sell', 'failed']}; покупок вдалих "
                f"{self.npc['buy', 'ok']}, невдалих {self.npc['buy', 'failed']}",
                f"- Продано трофеїв торговцям на {sum(a.npc_adena for a in self.agents)} адени",
                "", "## Хто вбивав", "",
                "- " + (", ".join(f"{k} {n}" for k, n in self.killers.most_common(TOP)) or "ніхто")]
        return "\n".join(out) + "\n"


class Places:
    """The name of a place by the nearest exit of the gatekeepers, which is what players call it."""

    def __init__(self, exits: list[tuple[str, float, float]] | None = None):
        if exits is None:
            from ..kbservice.tables import KbTables  # noqa: PLC0415 - reads Parquet: only for a report

            t = KbTables().teleports
            t = t[t["name"].notna() & (t["type"] == "NORMAL")].groupby("name", as_index=False)[["x", "y"]].mean()
            exits = [(str(r.name_), float(r.x), float(r.y)) for r in t.rename(columns={"name": "name_"}).itertuples()]
        self.exits = exits
        self._known: dict[tuple[int, int], str] = {}

    def __call__(self, x: float, y: float) -> str:
        key = int(x) // 500, int(y) // 500
        if key not in self._known:
            near = min(((math.hypot(ex - x, ey - y), n) for n, ex, ey in self.exits), default=(math.inf, OPEN))
            town = any(w in near[1] for w in ("Town", "Village", "Township"))
            self._known[key] = OPEN if near[0] > PLACE_REACH else \
                f"околиці: {near[1]}" if town and near[0] > TOWN_REACH else near[1]
        return self._known[key]


def quest_names() -> Callable[[int], str]:
    from ..knowledge import Knowledge  # noqa: PLC0415

    knowledge = Knowledge()
    return lambda n: str((knowledge.quest(n) or {}).get("name") or f"квест {n}")


def _levels(levels) -> str:
    c = Counter(int(n) for n in levels if n)
    return ", ".join(f"{n}: {c[n]}" for n in sorted(c)) or "немає даних"


def _table(path: Path, head: str, rows) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(head.split(","))
        w.writerows(rows)
