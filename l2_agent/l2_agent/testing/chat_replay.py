"""
The chat of past games once more with today's rules: what the agents would have said to the players' lines and on their
own account. No server and no language model.

    python -m l2_agent.testing.chat_replay EVENTS_DIR --dialogs DIR --log playeraction.log ... --players Urkesh Solmira

``EVENTS_DIR`` holds the agents' ``<account>/events.jsonl`` (the chat they heard), ``--log`` the server's action logs of
the same games (HP, MP and who fights at each moment). Prints every line of the players with the old and the new answer,
and how many lines of the agents repeat an earlier one, before and now.
"""

from __future__ import annotations

import argparse
import bisect
import calendar
import json
import random
import re
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

from ..mind.port import append_line
from ..mind.supplies import ASK
from ..society.buffs import AGAIN_S, LONGER, LONGEST_S, SHORT_EVERY_S, THANKS, THANKS_CHANCE
from ..society.society import TARGET_TOLD, Society
from ..talk.memory import plain
from ..talk.phrases import phrase_of

ME = re.compile(r"\| me L(\d+) hp (\d+)/(\d+) mp (\d+)/(\d+)")
CLASSES = {"Drelvath": 33, "Vexara": 34, "Gardric": 5, "Urkesh": 52, "Solmira": 17, "Borvik": 5}
#: two games: the agents rest at least so long between them
GAME_GAP_S = 1800.0


class Bodies:
    """HP, MP and fights of everybody, from the action logs."""

    def __init__(self, paths: list[str]):
        self.rows: dict[str, list[tuple[float, int, int, int, int]]] = defaultdict(list)
        self.fights: dict[str, list[float]] = defaultdict(list)
        for path in paths:
            for line in open(path, encoding="utf-8", errors="replace"):
                part = line.split(" ", 4)
                if len(part) < 4:
                    continue
                try:
                    at = calendar.timegm(time.strptime(f"{part[0]} {part[1][:8]}", "%Y.%m.%d %H:%M:%S"))
                except ValueError:
                    continue
                if part[3] in ("ATTACK", "DMG", "HIT"):
                    self.fights[part[2]].append(at)
                m = ME.search(line)
                if m:
                    self.rows[part[2]].append((at, *map(int, m.groups()[1:])))

    def of(self, name: str, at: float) -> tuple[list[int], list[int], bool]:
        rows = self.rows.get(name) or []
        i = bisect.bisect(rows, (at, 1e9)) - 1
        hp, mp = ([rows[i][1], rows[i][2]], [rows[i][3], rows[i][4]]) if i >= 0 and at - rows[i][0] < 60 else ([1, 1], [1, 1])
        f = self.fights.get(name) or []
        j = bisect.bisect(f, at)
        return hp, mp, j > 0 and at - f[j - 1] < 4.0


def chat_of(folder: Path, names: set[str]) -> list[tuple[float, str, str, str]]:
    """Every line of ``names``, once however many heard it."""
    lines: list[tuple[float, str, str, str]] = []
    seen: set[tuple[str, str, int]] = set()
    for path in sorted(folder.glob("*/events.jsonl")):
        for raw in open(path, encoding="utf-8"):
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if r.get("kind") != "chat" or r.get("name") not in names:
                continue
            k = round(r["time"] / 3)
            if any((r["name"], r["text"], k + d) in seen for d in (-1, 0, 1)):
                continue
            seen.add((r["name"], r["text"], k))
            lines.append((r["time"], r["name"], r["channel"], r["text"]))
    return sorted(lines)


class Replay:
    """The society of the agents over the lines of the games."""

    def __init__(self, agents: list[str], players: list[str], bodies: Bodies, seed: int, root: Path):
        self.agents, self.players, self.bodies = agents, players, bodies
        self.root, self.rng = root, random.Random(seed)
        self.new: list[tuple[float, str, str]] = []
        self.read: dict[str, int] = {}
        for name in agents:
            self._status(name, 0.0, [])
            (root / "mind" / name / "events.jsonl").write_text("")
        self.society = Society(agents, rng=random.Random(seed), root=root / "mind", social_dir=root / "social",
                               persona_dir=root / "persona")
        self.asked: dict[tuple[str, str], tuple[float, int]] = {}
        self.society.step(0.0)  # reads whose agents these are: a game may begin with a line of theirs

    def _status(self, name: str, at: float, here: list[str]) -> None:
        hp, mp, fight = self.bodies.of(name, at)
        party = []
        for other in here:
            if other != name:
                ohp, omp, _ = self.bodies.of(other, at)
                party.append({"name": other, "class_id": CLASSES.get(other, 0), "hp": round(100 * ohp[0] / max(ohp[1], 1)),
                              "mp": round(100 * omp[0] / max(omp[1], 1)), "distance": 200})
        folder = self.root / "mind" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "status.json").write_text(json.dumps({
            "time": at, "name": name, "class_id": CLASSES.get(name, 0), "level": 50, "hp": hp, "mp": mp, "area": "катакомби",
            "party": party, "party_leader": "me" if CLASSES.get(name) in (5, 33) else "", "play": "fight" if fight else "",
            "players": [{"name": p, "distance": 200} for p in here if p != name], "rooms": {"room": 1},
            "step": ["mind", "lead" if CLASSES.get(name) in (5, 33) else "party_play"], "items": {}}), encoding="utf-8")

    def _said(self, at: float) -> None:
        for name in self.agents:
            path = self.root / "mind" / name / "commands.jsonl"
            rows = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
            for raw in rows[self.read.get(name, 0):]:
                c = json.loads(raw)
                if c["kind"] == "say":
                    self.new.append((at, name, c["args"]["text"]))
                else:
                    self.new.append((at, name, f"[{c['kind']}]"))
            self.read[name] = len(rows)

    def player(self, at: float, name: str, channel: str, text: str, here: list[str]) -> list[tuple[str, str]]:
        """A player's line: what the agents say and do about it."""
        n = len(self.new)
        for agent in self.agents:
            if agent in here:
                self._status(agent, at, here)
                append_line(self.root / "mind" / agent / "events.jsonl",
                            {"id": 1, "time": at, "kind": "chat", "channel": channel, "name": name, "text": text, "own": False})
        self.society.step(at)
        self.society.step(at + 9.0)
        self._said(at + 5.0)
        return [(w, t) for _, w, t in self.new[n:]]

    def own(self, at: float, name: str, text: str, kind: str) -> str | None:
        """A line the agent said on its own account: what it says now instead."""
        chooser = next(link.talker.chooser for link in self.society.links if link.name == name)
        words: str | None = text
        if kind == "reminder":
            what = next((w for w, r in (("dances", r"танц|денс"), ("songs", r"пісн|заспів")) if re.search(r, text.lower())), "buff")
            last, n = self.asked.get((name, what), (-1e9, 0))
            low = any(at < t for _, t in self.society.buffs.quiet.values()) and what == "buff"
            if low or at - last < min((AGAIN_S if what == "buff" else SHORT_EVERY_S) * LONGER ** max(n - 1, 0), LONGEST_S):
                return None
            self.asked[(name, what)] = (at, n + 1)
            from ..society import buffs  # noqa: PLC0415
            k = next(k for k in buffs.KINDS if k.name == what)
            words = self.society.buffs._word(tuple(t.format(short="Vex") for t in k.ask), at)
        elif kind == "thanks":
            words = chooser.memory.fresh(THANKS, at, self.rng) if self.rng.random() < THANKS_CHANCE else None
        elif kind == "shots":
            last, n = self.asked.get((name, "shots"), (-1e9, 0))
            if at - last < 300.0 * 3.0 ** max(n - 1, 0):
                return None
            from ..mind.supplies import ASK_WORDS  # noqa: PLC0415
            self.asked[(name, "shots")] = (at, n + 1)
            words = ASK_WORDS[n % len(ASK_WORDS)].format(what=ASK.search(text)[0])
        elif phrase_of(text) is not None:
            words = chooser.line(text, at)
        elif TARGET_TOLD.search(text.lower()) or not chooser.takes(text, at):
            words = None
        if words:
            chooser.said(words, at)
            self.new.append((at, name, words))
        return words


def repeats(lines: list[tuple[float, str, str]]) -> str:
    """How many lines were said before: ever in the same game, and within the last half an hour."""
    ever = half = total = 0
    last: dict[str, float] = {}
    before = None
    for at, _, text in sorted(lines):
        if text.startswith("["):
            continue
        if before is not None and at - before > GAME_GAP_S:
            last.clear()
        before = at
        total += 1
        words = plain(text)
        if words in last:
            ever += 1
            half += at - last[words] < 1800.0
        last[words] = at
    share = lambda n: f"{n} ({n / max(total, 1):.0%})"
    return f"{total} lines, said before in the same game {share(ever)}, within half an hour {share(half)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("events", type=Path)
    parser.add_argument("--dialogs", type=Path, required=True)
    parser.add_argument("--log", nargs="*", default=[])
    parser.add_argument("--players", nargs="+", required=True)
    parser.add_argument("--agents", nargs="+", required=True)
    parser.add_argument("--until", type=float, default=9e12, help="unix time")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--own", action="store_true", help="print the agents' own lines too")
    a = parser.parse_args()
    lines = [x for x in chat_of(a.events, {*a.players, *a.agents}) if x[0] < a.until]
    bodies = Bodies(a.log)
    kinds: dict[tuple[str, str], list[tuple[float, str]]] = defaultdict(list)
    for path in sorted(a.dialogs.glob("*.jsonl")):
        for raw in open(path, encoding="utf-8"):
            d = json.loads(raw)
            if d.get("kind") == "buff_reminder":
                kinds[d["agent"], plain(d["text"])].append((d["time"], "thanks" if d["text"].lower().startswith(("дяк", "о, дяк")) else "reminder"))
            elif d.get("answer") and d.get("speaker") in a.players:
                kinds[d["agent"], plain(str(d["answer"]))].append((d["time"], "answer"))
    counted = Counter()
    with tempfile.TemporaryDirectory() as tmp:
        r = Replay(a.agents, a.players, bodies, a.seed, Path(tmp))
        old = []
        for at, name, channel, text in lines:
            here = sorted({n for t, n, *_ in lines if abs(t - at) < 900.0})
            stamp = time.strftime("%d %H:%M:%S", time.gmtime(at))
            if name in a.players:
                was = [(n, t) for t0, n, _, t in lines if n in a.agents and 0 < t0 - at < 15 and any(
                    abs(t1 - t0) < 15 and k == "answer" for t1, k in kinds.get((n, plain(t)), ()))]
                now = r.player(at, name, channel, text, here)
                counted["lines"] += 1
                counted["old none"] += not was
                counted["new none"] += not now
                counted["new only done"] += bool(now) and all(t.startswith("[") for _, t in now)
                print(f"{stamp} {name}: {text}\n      was {was}\n      now {now}")
                continue
            old.append((at, name, text))
            kind = next((k for t1, k in kinds.get((name, plain(text)), ()) if abs(t1 - at) < 15), "")
            if kind == "answer":
                continue
            if not kind and ASK.search(text):
                kind = "shots"
            words = r.own(at, name, text, kind)
            if a.own:
                print(f"{stamp} {name}: {text} -> {words}")
        print("\nagents before:", repeats(old))
        print("agents now:   ", repeats(r.new))
        print("players' lines", dict(counted))
        print("most said now:", Counter(plain(t) for _, _, t in r.new if not t.startswith("[")).most_common(12))


if __name__ == "__main__":
    main()
