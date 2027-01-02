"""
A game of nothing but chat, parties and journeys, for the agents' search for parties: the mind's port of every agent
as files, its commands carried out a moment later, the events and statuses the game would give. No server, no fights.
"""

import json
import random
from pathlib import Path
from unittest import mock

from l2_agent.knowledge import find_place
from l2_agent.market.places import MARKETS
from l2_agent.mind.port import append_line
from l2_agent.society.society import Society

PLACES = [{"place": "Ruins of Agony", "count": 60, "distance": 20000}, {"place": "Windy Hill", "count": 40, "distance": 9000},
          {"place": "Evil Hunting Grounds", "count": 50, "distance": 30000}]
#: tank, healer, spoiler and who hits
CLASSES = (4, 15, 54, 1, 7, 11, 45)
LONG = {"travel": 120.0, "prepare": 20.0, "resupply": 180.0, "to_market": 90.0, "town": 30.0}


class World:
    """The agents ``(name, class, level)``; :meth:`run` lets the seconds pass."""

    def __init__(self, folder: Path, people, seed: int = 1, start: float = 1_000_000.0, **society):
        self.now, self.rng = start, random.Random(seed)
        self.mind = folder / "mind"
        self.people, self.read, self.jobs = {}, {}, []
        #: who has logged out, and when
        self.gone: dict[str, float] = {}
        self.parties: list[list[str]] = []  # the first is the leader
        self.said: list[tuple[float, str, str, str, str]] = []
        self.formed: list[tuple[float, list[str]]] = []
        for name, cls, level in people:
            self.people[name] = {"name": name, "class_id": cls, "level": level, "mode": {"id": "default", "kind": "hold", "args": {}},
                                 "at": "town", "supplies": True}
            (self.mind / name).mkdir(parents=True)
            (self.mind / name / "events.jsonl").write_text("")
            self.read[name] = 0
        #: agent -> its market view (goods, wants), its adena; deals both sides of which came
        self.market: dict[str, dict] = {}
        self.adena: dict[str, int] = {}
        self.offered: dict[str, dict] = {}
        self.deals: list[tuple[str, str, dict]] = []
        self._statuses()
        self.society = Society(list(self.people), rng=random.Random(seed), root=self.mind, social_dir=folder / "social",
                               persona_dir=folder / "persona", **{"parties": True, **society})

    @staticmethod
    def place(name):
        found = find_place(name or "", PLACES)
        return found["place"] if found else None

    def party_of(self, name):
        return next((p for p in self.parties if name in p), None)

    def event(self, name, kind, /, **fields):
        append_line(self.mind / name / "events.jsonl", {"id": 1, "time": self.now, "kind": kind, **fields})

    def _statuses(self):
        for name, p in self.people.items():
            if name in self.gone:
                continue
            party = self.party_of(name) or []
            others = [{"name": n, "class_id": self.people[n]["class_id"], "level": self.people[n]["level"], "leader": n == party[0],
                       "distance": 200 if self.people[n]["at"] == p["at"] else None} for n in party if n != name]
            status = {"time": self.now, "account": name, "name": name, "class_id": p["class_id"], "level": p["level"],
                      "area": "Gludin", "party": others, "party_leader": ("me" if party[0] == name else party[0]) if party else None,
                      "directives": [p["mode"]], "step": ["mind", p["mode"]["kind"]], "places": PLACES,
                      "went": {"place": p["at"], "distance": 300} if p["at"] != "town" else None, "mood": p.get("mood", {}),
                      "adena": self.adena.get(name, 100_000), "market": self._market(name),
                      "dead": p.get("dead", False), "invited_by": p.get("invited_by"), "supplies": {"in_town": p["at"] == "town", "ready": True, "lacks": []}}
            (self.mind / name / "status.json").write_text(json.dumps({**status, **self.more(name)}))

    def more(self, name) -> dict:
        """What a world of its own adds to a status."""
        return {}

    def finish(self, name, c):
        """A command that took a while is done."""
        self.people[name]["at"] = self.place(c["args"].get("place")) or c["args"].get("town") or (
            "town" if c["kind"] in ("prepare", "town") else self.people[name]["at"])
        self.event(name, "directive_done", id=c["id"], what=c["kind"], note="ready")

    def _market(self, name):
        at = self.people[name]["at"]
        town = {"town": "Gludin"}.get(at, at if at in MARKETS else "")
        return {"goods": [], "wants": [], "town": town, "on_market": at in MARKETS, **self.market.get(name, {})}

    def _deal(self, name, a):
        """A deal goes through when the other side came for the same."""
        other = self.offered.get(a["player"])
        if other and other["player"] == name and other["give"] == a["take"] and other["take"] == a["give"]:
            del self.offered[a["player"]]
            self.deals.append((name, a["player"], {"give": a["give"], "take": a["take"]}))
            for n, p in ((name, a["player"]), (a["player"], name)):
                mine = a if n == name else other
                self.event(n, "deal_done", player=p, give=mine["give"], take=mine["take"], status="done")
        else:
            self.offered[name] = a

    def speak(self, name, channel, text, to=""):
        self.said.append((self.now, name, channel, to, text))
        party = self.party_of(name) or []
        hearers = [to] if channel == "whisper" else party if channel == "party" else list(self.people)
        for h in hearers:
            if h in self.people and h != name and h not in self.gone:
                self.event(h, "chat", channel=channel, name=name, text=text, own=False)

    def _leave(self, name):
        party = self.party_of(name)
        if party is None:
            return
        party.remove(name)
        self.event(name, "party_left")
        for n in party if len(party) > 1 else []:
            self.event(n, "party_changed", joined=[], left=[name])
        for n in party if len(party) == 1 else []:
            self.event(n, "party_left")
        if len(party) < 2:
            self.parties.remove(party)

    def command(self, name, c):
        p, kind, a = self.people[name], c["kind"], c.get("args") or {}
        if name in self.gone:
            return
        if kind in ("hold", "free", "lead", "party_play"):
            p["mode"] = {"id": c["id"], "kind": kind, "args": a}
        elif kind == "say":
            self.speak(name, a["channel"], a["text"], a.get("to", ""))
        elif kind == "invite":
            party = self.party_of(name)
            if a["player"] in self.people and (party is None or party[0] == name):
                self.people[a["player"]]["invited_by"] = name
                self.event(a["player"], "party_invite", name=name)
        elif kind in ("accept_invite", "decline_invite"):
            by = p.pop("invited_by", None)
            ok = kind == "accept_invite" and by is not None and self.party_of(name) is None
            if by:
                self.event(by, "invite_answer", name=name, accepted=ok)
            if ok:
                party = self.party_of(by)
                if party is None:
                    party = [by]
                    self.parties.append(party)
                for n in party:
                    self.event(n, *(("party_changed",) if len(party) > 1 else ("party_joined",)),
                               **({"joined": [name], "left": []} if len(party) > 1 else {"members": [name]}))
                self.event(name, "party_joined", members=list(party))
                party.append(name)
                self.formed.append((self.now, list(party)))
        elif kind == "leave_party":
            self._leave(name)
        elif kind == "log_out":
            self._leave(name)
            self.gone[name] = self.now
            self.event(name, "agent_stopped")
        elif kind == "deal":
            self._deal(name, a)
        elif kind in LONG:
            self.jobs.append((self.now + LONG[kind], name, c))

    def run(self, seconds: float, step: float = 2.0):
        until = self.now + seconds
        while self.now < until:
            self.now += step
            for job in [j for j in self.jobs if j[0] <= self.now]:
                self.jobs.remove(job)
                self.finish(*job[1:])
            self._statuses()
            with mock.patch("time.time", lambda: self.now):
                self.society.step(self.now)
            for name in self.people:
                path = self.mind / name / "commands.jsonl"
                lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
                for raw in lines[self.read[name]:]:
                    self.command(name, json.loads(raw))
                self.read[name] = len(lines)
