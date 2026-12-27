"""What became of a class change: per quest the stages with their time and deaths, and why it stopped if it did."""

from __future__ import annotations

import json
import time
from pathlib import Path


class TrialReport:
    """The report of one character, written to ``path`` at every change; a later run goes on with it."""

    def __init__(self, path: Path, **about):
        self.path = path
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"quests": {}, "changed": 0.0}
        self.data |= about

    def _quest(self, quest_id: int) -> dict:
        return self.data["quests"].setdefault(str(quest_id), {
            "name": "", "started": time.time(), "ended": 0.0, "done": False, "deaths": 0, "stages": [], "advice": [],
            "stopped": ""})

    def stage(self, quest_id: int, name: str, cond: int | None, step: str) -> None:
        """The quest stands at ``cond`` and wants ``step``; noted once until one of them changes."""
        quest = self._quest(quest_id)
        quest["name"], quest["stopped"] = name, ""
        last = quest["stages"][-1] if quest["stages"] else None
        if last is None or (last["cond"], last["step"]) != (cond, step):
            quest["stages"].append({"cond": cond, "step": step, "at": time.time(), "deaths": 0, "tries": 0})
        quest["stages"][-1]["tries"] += 1
        self.save()

    def died(self, quest_id: int, deaths: int) -> None:
        quest = self._quest(quest_id)
        quest["deaths"] += deaths
        if quest["stages"]:
            quest["stages"][-1]["deaths"] += deaths
        self.save()

    def advised(self, quest_id: int, cond: int | None, advice: str, why: str, helped: bool) -> None:
        self._quest(quest_id)["advice"].append({"cond": cond, "advice": advice, "why": why, "helped": helped,
                                                "at": time.time()})
        self.save()

    def done(self, quest_id: int) -> None:
        self._quest(quest_id).update(done=True, ended=time.time(), stopped="")
        self.save()

    def stopped(self, quest_id: int, reason: str) -> None:
        self._quest(quest_id).update(stopped=reason, ended=time.time())
        self.save()

    def changed(self) -> None:
        """The class was changed."""
        self.data["changed"] = time.time()
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
