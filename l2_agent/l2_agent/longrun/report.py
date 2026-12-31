"""
What the agents of a run did with each other (:class:`RunReport`), read from the files they leave anyway: the events
of each mind (parties, chat, deals, deaths), the market logs (stores) and the supervisor's ``run.jsonl``. The text is
for the person who asked for the run, so it is in Ukrainian.

A party is put together from what its members saw: once a minute the views of all are joined, and a group that shares
two players with one of the minute before is the same party still.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from ..market.journal import MARKET_DIR
from ..mind.port import MIND_DIR

ADENA = 57
#: the parties are looked at this often (s)
TICK_S = 60.0
#: both sides write down a deal: two lines of the same pair this close are one
SAME_DEAL_S = 60.0
#: a run cut short has no end in its log: after its last line the agents count for so long
OPEN_END_S = 120.0


def _lines(path: Path, since: float, until: float) -> Iterator[dict]:
    if not path.exists():
        return
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            try:
                line = json.loads(raw)
            except json.JSONDecodeError:
                continue  # cut off by a crash
            if since <= float(line.get("time") or 0.0) <= until:
                yield line


@dataclass
class PartyRecord:
    """One party from its first minute to its last."""

    members: set[str]
    since: float
    seen: float
    size: int = 2
    now: frozenset = frozenset()

    @property
    def minutes(self) -> float:
        return (self.seen - self.since + TICK_S) / 60.0


def character_name(account: str, name: str, mind_root: Path | None = None) -> str:
    """What others know the agent by: a character it made by itself has a name the run's plan does not know."""
    try:
        status = json.loads(((mind_root or MIND_DIR) / account / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return name
    return status.get("name") or name


@dataclass
class RunReport:
    """The numbers of one run; :meth:`read` fills them, :meth:`text` says them."""

    since: float = 0.0
    until: float = 0.0
    agents: int = 0
    online_s: float = 0.0
    party_s: float = 0.0
    parties: list[PartyRecord] = field(default_factory=list)
    #: agents that have been in a party / dealt / sold or bought in a store
    in_party: set[str] = field(default_factory=set)
    dealt: set[str] = field(default_factory=set)
    in_store: set[str] = field(default_factory=set)
    #: player to player
    deals: list[dict] = field(default_factory=list)
    broken_deals: Counter = field(default_factory=Counter)
    stores: Counter = field(default_factory=Counter)
    store_deals: int = 0
    store_adena: int = 0
    offline_adena: int = 0
    said: Counter = field(default_factory=Counter)
    #: clans: invitations, joins, leavings, level-ups seen by the agents; the clans they were in
    clan_events: Counter = field(default_factory=Counter)
    clans: set[str] = field(default_factory=set)
    in_clan: set[str] = field(default_factory=set)
    deaths: int = 0
    levels: int = 0
    kills: int = 0
    run: Counter = field(default_factory=Counter)
    online: list[int] = field(default_factory=list)
    rss_mb: list[int] = field(default_factory=list)
    available_mb: list[int] = field(default_factory=list)

    @classmethod
    def read(cls, folder: Path, mind_root: Path | None = None, market_root: Path | None = None) -> "RunReport":
        r = cls()
        run = list(_lines(folder / "run.jsonl", 0.0, float("inf")))
        first = next(line for line in run if line["kind"] == "run")
        r.since = first["time"]
        r.until = run[-1]["time"] + (0.0 if run[-1]["kind"] == "run_over" else OPEN_END_S)
        for line in run:
            r.run[line["kind"]] += 1
            if line["kind"] == "sample":
                r.online.append(line["online"])
                r.rss_mb.append(line["rss_mb"])
                r.available_mb.append(line["available_mb"])
        played = {line["account"] for line in run if line["kind"] == "started"}
        names = {account: character_name(account, name, mind_root) for account, name in first["players"]
                 if account in played}
        r.agents = len(names)
        views: dict[str, list[tuple[float, frozenset]]] = {}
        spans: dict[str, list[tuple[float, float]]] = {}
        for account, name in names.items():
            views[name], spans[name] = r._agent(name, (mind_root or MIND_DIR) / account / "events.jsonl")
        r._parties(views, spans)
        r._market((market_root or MARKET_DIR), set(names.values()) | set(names))
        r.deals = _once(r.deals)
        return r

    def _agent(self, name: str, path: Path) -> tuple[list, list]:
        """One agent's events: what its party was from when on, and when it was in the game."""
        views, spans, members, begun, last, kills = [], [], set(), None, 0.0, 0
        for e in _lines(path, self.since, self.until):
            kind, at = e.get("kind"), float(e["time"])
            if begun is None or kind == "agent_started":
                if begun is not None:  # it crashed: nobody wrote its end
                    spans.append((begun, last))
                    views.append((last, frozenset()))
                begun, members, kills = at, set(), 0
            last = at
            if kind == "party_joined":
                members = {m for m in e.get("members") or [] if m}
            elif kind == "party_changed":
                members = members | {m for m in e.get("joined") or [] if m}
                members -= set(e.get("left") or [])
            elif kind in ("party_left", "agent_stopped"):
                members = set()
            elif kind == "chat" and e.get("own"):
                self.said[str(e.get("channel"))] += 1
            elif kind in ("clan_invite", "clan_joined", "clan_left", "clan_level_up"):
                self.clan_events[kind] += 1
                if kind == "clan_joined":
                    self.in_clan.add(name)
                    self.clans.add(str(e.get("name") or ""))
            elif kind == "died":
                self.deaths += 1
            elif kind == "level_up":
                self.levels += 1
            elif kind == "heartbeat":
                self.kills += max(int(e.get("kills") or 0) - kills, 0)
                kills = int(e.get("kills") or 0)
            elif kind == "deal_done":
                self._deal(name, e)
            if kind in ("party_joined", "party_changed", "party_left", "agent_stopped"):
                views.append((at, frozenset(members)))
            if kind == "agent_stopped":
                spans.append((begun, at))
                begun = None
        if begun is not None:
            spans.append((begun, last))
            views.append((last, frozenset()))
        self.online_s += sum(b - a for a, b in spans)
        return views, spans

    def _deal(self, name: str, e: dict) -> None:
        if e.get("status") != "done":
            self.broken_deals[str(e.get("status"))] += 1
            return
        self.dealt.add(name)
        adena = sum(int(i.get("count") or 0) for side in ("give", "take") for i in e.get(side) or []
                    if i.get("item_id") == ADENA)
        self.deals.append({"time": e["time"], "pair": frozenset((name, str(e.get("player")))), "adena": adena})

    def _parties(self, views: dict[str, list], spans: dict[str, list]) -> None:
        at = {name: 0 for name in views}
        view = {name: frozenset() for name in views}
        running: list[PartyRecord] = []
        now = self.since
        while now <= self.until:
            groups: list[set[str]] = []
            for name, steps in views.items():
                while at[name] < len(steps) and steps[at[name]][0] <= now:
                    view[name] = steps[at[name]][1]
                    at[name] += 1
                if not view[name]:
                    continue
                self.party_s += TICK_S
                self.in_party.add(name)
                group = {name} | view[name]
                for other in [g for g in groups if g & group]:
                    groups.remove(other)
                    group |= other
                groups.append(group)
            left = list(running)
            running = []
            for group in groups:
                same = max(left, key=lambda p: len(p.now & group), default=None)
                if same is None or len(same.now & group) < 2:
                    same = PartyRecord(set(), now, now)
                    self.parties.append(same)
                else:
                    left.remove(same)
                same.members |= group
                same.now, same.seen, same.size = frozenset(group), now, max(same.size, len(group))
                running.append(same)
            now += TICK_S
        self.party_s = min(self.party_s, self.online_s)

    def _market(self, root: Path, names: set[str]) -> None:
        for path in sorted(root.glob("*.jsonl")) if root.exists() else []:
            if path.stem not in names:
                continue
            for line in _lines(path, self.since, self.until):
                kind = line.get("kind")
                if kind == "store_open":
                    self.stores[str(line.get("store"))] += 1
                elif kind == "offline_leave":
                    self.stores["offline"] += 1
                elif kind == "store_deal" or kind == "deal" and "side" in line:
                    self.store_deals += 1
                    self.store_adena += int(line.get("count") or 0) * int(line.get("price") or 0)
                    self.in_store.add(path.stem)
                elif kind == "offline_back":
                    for deal in line.get("deals") or []:
                        self.offline_adena += int(deal["count"]) * int(deal["price"])
                        self.in_store.add(path.stem)

    # ------------------------------------------------------------------

    def text(self) -> str:
        hours = (self.until - self.since) / 3600.0
        minutes = sorted(p.minutes for p in self.parties)
        sizes = Counter(p.size for p in self.parties)
        meets = Counter(pair for d in self.deals for pair in [d["pair"]])
        lines = [
            "# Звіт про прогін",
            "",
            f"Прогін тривав {_n(hours)} год. Грали {self.agents} агентів, разом {_n(self.online_s / 3600.0)} год у грі, "
            f"одночасно в середньому {_n(_mean(self.online))}.",
            "",
            "## Паті",
            "",
            f"- Частка часу в паті: {_share(self.party_s, self.online_s)}",
            f"- Агентів, які хоч раз були в паті: {len(self.in_party)} з {self.agents}",
            f"- Паті зібрано: {len(self.parties)}",
            f"- Тривалість: половина паті жила довше за {_n(median(minutes) if minutes else 0)} хв, найдовша "
            f"{_n(minutes[-1] if minutes else 0)} хв",
            "- Найбільший склад: " + (", ".join(f"{size} гравців: {n}" for size, n in sorted(sizes.items())) or "немає"),
            "",
            "## Торгівля",
            "",
            f"- Угод між гравцями через трейд: {len(self.deals)}, на {_adena(sum(d['adena'] for d in self.deals))} адени",
            f"- Різних пар, що торгували: {len(meets)}; агентів, які торгували через трейд: {len(self.dealt)}",
            f"- Угод, що зірвалися: {sum(self.broken_deals.values())}"
            + (f" ({', '.join(f'{k}: {n}' for k, n in self.broken_deals.most_common())})" if self.broken_deals else ""),
            f"- Крамниць відкрито: продаж {self.stores['sell']}, скупка {self.stores['buy']}; офлайн-крамниць "
            f"залишено: {self.stores['offline']}",
            f"- Записів про купівлю чи продаж у крамницях: {self.store_deals}, на {_adena(self.store_adena)} адени "
            "(коли обидва боки агенти, угоду записано двічі)",
            f"- Офлайн-крамниці продали на {_adena(self.offline_adena)} адени (видно, коли господар повернувся)",
            f"- Агентів, які торгували через крамниці: {len(self.in_store)}",
            "",
            "## Клани",
            "",
            f"- Кланів, у яких були агенти: {len(self.clans)}; агентів у кланах: {len(self.in_clan)} з {self.agents}",
            f"- Запрошень у клан: {self.clan_events['clan_invite']}; вступів (і входів у гру членами клану): "
            f"{self.clan_events['clan_joined']}; виходів і виключень: {self.clan_events['clan_left']}; "
            f"нових рівнів кланів: {self.clan_events['clan_level_up']}",
            "",
            "## Чат і гра",
            "",
            "- Реплік: " + (", ".join(f"{channel} {n}" for channel, n in self.said.most_common()) or "немає"),
            f"- Убито монстрів: {self.kills}; смертей: {self.deaths}; нових рівнів: {self.levels}",
            "",
            "## Стабільність",
            "",
            f"- Сесій завершено самими агентами: {self.run['session_over']}; падінь: {self.run['crashed']}; "
            f"зависань: {self.run['hangs']}; перезапусків чату агентів: {max(self.run['society_started'] - 1, 0)}",
            f"- Пам'ять процесів, найбільше: {_n(max(self.rss_mb, default=0) / 1024.0)} ГБ; вільної пам'яті, "
            f"найменше: {_n(min(self.available_mb, default=0) / 1024.0)} ГБ",
        ]
        return "\n".join(lines) + "\n"


def _once(deals: list[dict]) -> list[dict]:
    """Each deal once, though both sides wrote it down."""
    out, last = [], defaultdict(list)
    for deal in sorted(deals, key=lambda d: d["time"]):
        twin = next((d for d in last[deal["pair"]] if deal["time"] - d["time"] < SAME_DEAL_S
                     and d["adena"] == deal["adena"] and not d.get("both")), None)
        if twin is not None:
            twin["both"] = True
            continue
        last[deal["pair"]].append(deal)
        out.append(deal)
    return out


def _mean(xs: list) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _n(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _share(part: float, whole: float) -> str:
    return f"{100.0 * part / whole:.0f} %" if whole else "немає даних"


def _adena(x: int) -> str:
    return f"{x:,}".replace(",", " ")
