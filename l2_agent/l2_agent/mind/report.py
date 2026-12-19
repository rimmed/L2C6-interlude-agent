"""
A summary of a day of play under the mind, from the agent's own records (no server needed):

* ``mind/<account>/events.jsonl``: the heartbeats (level, exp, adena, shots, potions, kills of each run), the logins,
  the chat, the invitations;
* ``journal/<account>.jsonl``: the reflexes, the MP budget tiers, the pulls given up;
* ``dataset/mind/<date>/<account>/``: the mind's looks and decisions, how long it took to decide.

``python -m l2_agent.mind <account> report [--date YYYY-MM-DD]``
"""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter
from pathlib import Path

from ..config import STATE_DIR
from .port import mind_dir

#: a gap between two MP budget notes longer than this is a pause, not time in the tier
TIER_GAP_S = 600.0


def _lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return out


def _day(t: float, date: str) -> bool:
    return time.strftime("%Y-%m-%d", time.localtime(t)) == date


def _gains(beats: list[dict], key: str) -> float:
    """What a counter gained over the runs: the counters start again at every login, so the gains are summed per run."""
    total, last = 0.0, None
    for b in beats:
        value = b.get(key)
        if value is None:
            continue
        if b.get("run_start") or last is None:
            last = value
            continue
        total += max(value - last, 0)
        last = value
    return total


def _spent(beats: list[dict], key: str) -> float:
    """What a supply lost over the play (purchases between two beats count as nothing spent)."""
    total, last = 0.0, None
    for b in beats:
        value = b.get(key)
        if value is None:
            continue
        if last is not None and value < last:
            total += last - value
        last = value
    return total


def summary(account: str, date: str, dataset: Path = Path("dataset/mind")) -> dict:
    events = [e for e in _lines(mind_dir(account) / "events.jsonl") if _day(e.get("time", 0), date)]
    journal = [j for j in _lines(STATE_DIR / "journal" / f"{account}.jsonl") if _day(j.get("time", 0), date)]
    decisions = _lines(dataset / date / account / "decisions.jsonl")
    looks = _lines(dataset / date / account / "obs.jsonl")

    beats, started = [], False
    for e in events:
        if e["kind"] == "agent_started":
            started = True
        elif e["kind"] == "heartbeat":
            beats.append({**e, "run_start": started})
            started = False
    times = [e["time"] for e in events]
    first, last = (min(times), max(times)) if times else (0.0, 0.0)

    tiers: Counter = Counter()
    budget = [j for j in journal if j.get("kind") == "mp_budget"]
    for a, b in zip(budget, budget[1:]):
        if b["time"] - a["time"] < TIER_GAP_S:
            tiers[a.get("tier")] += b["time"] - a["time"]

    kinds = Counter(e["kind"] for e in events)
    latency = [d["after_obs_s"] for d in decisions if d.get("after_obs_s") is not None]
    bound = [j for j in journal if j.get("directive") not in (None, "", "default")]
    levels = [b["level"] for b in beats if b.get("level")]
    return {
        "date": date, "account": account,
        "from": time.strftime("%H:%M", time.localtime(first)) if first else None,
        "to": time.strftime("%H:%M", time.localtime(last)) if last else None,
        "hours": round((last - first) / 3600, 2),
        "logins": kinds["agent_started"],
        "level": [min(levels), max(levels)] if levels else None,
        "exp": _gains(beats, "exp"), "kills": _gains(beats, "kills"), "adena": _gains(beats, "adena"),
        "shots_spent": _spent(beats, "shots"), "potions_spent": _spent(beats, "potions"),
        "deaths": kinds["died"],
        "party_member_low_hp": kinds["member_low_hp"], "party_member_died": kinds["member_died"],
        "chat_heard": sum(1 for e in events if e["kind"] == "chat" and not e.get("own")),
        "chat_said": kinds["said"],
        "reflexes": Counter("aggression" if j.get("skill") else "attack" for j in journal if j.get("kind") == "reflex"),
        "pulls_given_up": Counter(j.get("why") for j in journal if j.get("kind") == "pull_given_up"),
        "mp_budget_minutes": {k: round(v / 60, 1) for k, v in tiers.items()},
        "mind_looks": len(looks), "mind_decisions": len(decisions),
        "decisions_by_kind": Counter((d.get("command") or {}).get("kind") for d in decisions),
        "decision_latency_s": {"median": round(statistics.median(latency), 1), "mean": round(statistics.mean(latency), 1)}
        if latency else None,
        "journal_lines_with_directive": f"{len(bound)}/{len(journal)}",
    }


def render(report: dict) -> str:
    return "\n".join(f"{k}: {dict(v) if isinstance(v, Counter) else v}" for k, v in report.items())
