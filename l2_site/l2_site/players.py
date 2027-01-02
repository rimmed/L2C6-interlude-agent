"""The pages about agents as players: one of them in full, what happens to all, and who needs a look."""

from __future__ import annotations

import logging
import threading
import time
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from typing import Any

import pymysql

from .db import DbAway
from .playerdb import PlayerDb
from .world import World

log = logging.getLogger(__name__)

#: what is asked again only after this
ATTENTION_S = 60.0
DEATH_HOURS, DEATHS = 6.0, 3
FAIL_HOURS, FAILURES = 2.0, 5
FALLEN_HOURS = 24.0
#: so many sessions that end well at the same time are a stop of them all, by hand: who is lost then did not fall
STOP_AROUND_S, STOP_SHARE, STOP_LEAST = 300.0, 0.2, 20
#: an agent under way that has not told of itself for so long
SILENT_S = 600.0


class Parts:
    """Asks for each part by itself: what fails is named in ``missing``, the rest is shown."""

    def __init__(self):
        self.missing: list[str] = []

    def __call__(self, name: str, ask: Callable[[], Any], empty: Any) -> Any:
        try:
            return ask()
        except (DbAway, pymysql.err.MySQLError) as e:
            log.warning("%s: %s", name, e)
            self.missing.append(name)
            return empty


class Players:
    def __init__(self, world: World, db: PlayerDb):
        self.world, self.db, self.names = world, db, world.names
        self.watch = Watch(world)

    # -- characters by the number of the agents' database --------------------------------------------------------------------

    def _by_character(self) -> dict[int, tuple[str, dict]]:
        return {a["character"]: (name, a) for name, a in self.world.roster().items()}

    def _lines(self, names: list[str]) -> dict[str, dict]:
        """A line of the lists for each character of these names that the game knows."""
        live = self.world.feed.live or {}
        return {r["char_name"]: self.world.line(r, live.get(r["charId"])) for r in self.world.game.named(sorted(set(names)))}

    def _ids(self, names: list[str | None], part: Parts) -> dict[str, int]:
        """The numbers of the game for names, to link them."""
        return part("names", lambda: {r["char_name"]: r["charId"] for r in self.world.game.named(sorted({n for n in names if n}))}, {})

    def _told(self, rows: list[dict]) -> list[dict]:
        """Things, classes and bosses by their names."""
        for r in rows:
            data = r.get("data", {})
            number = r.get("item_id") or data.get("item_id") or (data["item"] if isinstance(data.get("item"), int) else None)
            if not number and data.get("recipe") is not None:  # work out of the client's goods names the recipe alone
                number = self.names.recipes.get(_number(data["recipe"]), [None])[0] or _number(data.get("product"))
            if number:
                r["thing"] = self.names.item(int(number))
            for side in ("give", "take"):  # a trade by hand: the number of a thing and how many
                if isinstance(data.get(side), dict):
                    data[side] = [{**self.names.item(n), "count": many} for i, many in data[side].items() if (n := _number(i))]
            if r["kind"] == "class":
                r["class"] = self.names.class_name(r.get("value"))
        return rows

    def _whose(self, rows: list[dict], part: Parts) -> list[dict]:
        """Rows of many characters, each with whose it is."""
        known = self._by_character()
        ids = self._ids([known[r["character"]][0] for r in rows if r["character"] in known] + [r.get("person") for r in rows], part)
        out = []
        for r in rows:
            name, agent = known.get(r["character"], ("?", {}))
            out.append({**r, "name": name, "char_id": ids.get(name), "agent": agent.get("agent"), "agent_id": agent.get("agent_id"),
                        **({"person_id": ids.get(r["person"])} if r.get("person") else {})})
        return out

    # -- one agent ---------------------------------------------------------------------------------------------------------------

    def page(self, agent: int) -> dict | None:
        head, part, db = self.db.head(agent), Parts(), self.db
        if head is None:
            return None
        characters = part("characters", lambda: db.characters(agent), [])
        mine = [c["character"] for c in characters]
        lines = part("game", lambda: self._lines([c["name"] for c in characters if c["name"]]), {})
        people = part("people", lambda: db.people(agent), {"total": 0, "liked": [], "disliked": []})
        clans = part("clans", lambda: db.clans(agent), [])
        crafters = part("crafters", lambda: db.crafters(agent), [])
        trade = part("trade", lambda: db.trade(agent, mine), {"deals": [], "week": {}, "shelf": [], "wishes": []})
        sessions = part("sessions", lambda: db.sessions(mine), [])
        ids = self._ids([p["name"] for p in (*people["liked"], *people["disliked"], *crafters)] + [d["person"] for d in trade["deals"]]
                        + [c["recruiter"] for c in clans], part)
        return {
            **head, "server": self.world.config.id, "code": characters[0]["key"] if characters else head["nick"],
            "characters": [{**c, "main": c["character"] == head["main"] or len(characters) == 1, "line": lines.get(c["name"])} for c in characters],
            "persona": part("persona", lambda: db.persona(agent), None), "plan": part("plan", lambda: db.plan(agent), None),
            "needs": part("needs", lambda: db.needs(agent), []), "sessions": sessions, "pace": _pace(sessions),
            "people": people, "clans": clans, "crafters": crafters,
            "trade": {"deals": self._told(trade["deals"]), "week": trade["week"],
                      "shelf": [{**self.names.item(s["item_id"]), "hours": round(s["hours"], 1), "marks": s["marks"]} for s in trade["shelf"]],
                      "wishes": [{**self.names.item(w["wish_item"]), "character": w["character_id"]} for w in trade["wishes"]]},
            "enchants": part("enchants", lambda: db.enchants(mine), None),
            "ids": ids, "missing": part.missing,
        }

    def journal(self, agent: int, before: float | None, failed: bool) -> list[dict]:
        return self._told(self.db.journal([c["character"] for c in self.db.characters(agent)], before, failed))

    def chronicle(self, kind: str, before: float | None) -> dict:
        part = Parts()
        return {"rows": self._whose(self._told(self.db.chronicle(kind, before)), part), "missing": part.missing}

    # -- who needs a look -----------------------------------------------------------------------------------------------------------

    def attention(self) -> dict:
        return self.world.cache.get("attention", ATTENTION_S, self._attention)

    def _fallen(self) -> list[dict]:
        stops, least = self.db.stops(FALLEN_HOURS + 1), max(STOP_LEAST, STOP_SHARE * len(self.world.roster()))
        return [r for r in self.db.fallen(FALLEN_HOURS)
                if bisect_right(stops, r["at"] + STOP_AROUND_S) - bisect_left(stops, r["at"] - STOP_AROUND_S) < least]

    def _attention(self) -> dict:
        part, db, now = Parts(), self.db, time.time()
        runs = [a for a in self.world.roster().values() if a["runs"]]
        quiet = [a for a in runs if a["main"] and a["seen"] and now - a["seen"] > SILENT_S]
        # one that has just been started has yet to say its first word
        began = part("silent", lambda: db.began([a["character"] for a in quiet]), {})
        silent = [{"character": a["character"], "at": a["seen"]} for a in quiet if now - began.get(a["character"], 0) > SILENT_S]
        busy = {a["agent_id"] for a in runs if a["seen"] and now - a["seen"] <= SILENT_S}
        known = {a["character"]: a["agent_id"] for a in self.world.roster().values()}
        lists = {
            "still": self.watch.still(),
            "deaths": part("deaths", lambda: db.many_deaths(DEATH_HOURS, DEATHS), []),
            "fallen": part("fallen", self._fallen, []),
            "failing": part("failing", lambda: db.failing([a["character"] for a in runs], FAIL_HOURS, FAILURES), []),
            # an agent that plays its second character is not silent
            "silent": [s for s in silent if known[s["character"]] not in busy],
        }
        whose = self._whose([{**r, "list": k} for k, rows in lists.items() for r in rows], part)
        return {"at": now, "runs": len({a["agent_id"] for a in runs}), "watched_s": self.watch.watched(), "missing": part.missing,
                "limits": {"still_min": STILL_S / 60, "deaths": DEATHS, "death_h": DEATH_HOURS, "failures": FAILURES, "fail_h": FAIL_HOURS,
                           "fallen_h": FALLEN_HOURS, "silent_min": SILENT_S / 60},
                **{k: [{f: v for f, v in r.items() if f != "list"} for r in whose if r["list"] == k] for k in lists}}


def _number(value: Any) -> int | None:
    return int(value) if isinstance(value, int) or isinstance(value, str) and value.isdecimal() else None


def _pace(sessions: list[dict]) -> dict | None:
    """Experience and adena an hour over the sessions shown; those without numbers do not count."""
    hours = exp = adena = 0.0
    for s in sessions:
        if s["to"] and None not in (*s["exp"], *s["adena"]):
            hours += (s["to"] - s["from"]) / 3600
            exp += s["exp"][1] - s["exp"][0]
            adena += s["adena"][1] - s["adena"][0]
    return {"hours": round(hours, 1), "exp": round(exp / hours), "adena": round(adena / hours)} if hours >= 0.5 else None


LOOK_S, STILL_S, NEAR = 60.0, 1800.0, 400
#: steps during which one may well stay in a place without gaining anything
CALM = frozenset(("rest", "pause", "offline_shop", "finished", "sell", "npc_sell", "market_sell", "market_buy", "browse_shops", "craft", "craft_service",
                  "craft_order", "stockroom", "talk", "company", "keep", "ask_buffs"))


class Watch:
    """Looks once a minute where the agents are: who neither moves nor gains for half an hour, though what it does needs it, is stuck.

    It knows only what it has seen itself, so after a start of the site it is silent for that long."""

    def __init__(self, world: World, clock: Callable[[], float] = time.time):
        self.world, self._clock = world, clock
        self._since: dict[int, tuple[float, tuple[int, int, int], int | None]] = {}
        self._started = clock()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(LOOK_S):
            try:
                self.look()
            except Exception:  # a look that fails must not end the watching
                log.exception("The watch missed a look")

    def watched(self) -> float:
        return self._clock() - self._started

    def look(self) -> None:
        now, seen = self._clock(), {}
        for a in self.world.roster().values():
            (x, y, z), number = a["at"], a["character"]
            # what it does is told once a minute: an old word of it says nothing of now
            if not a["runs"] or x is None or not a["seen"] or now - a["seen"] > SILENT_S or str((a["step"] or [""])[0]) in CALM:
                continue
            was = self._since.get(number)
            same = was and abs(was[1][0] - x) <= NEAR and abs(was[1][1] - y) <= NEAR and was[2] == a["exp"]
            seen[number] = was if same else (now, (x, y, z or 0), a["exp"])
        self._since = seen

    def still(self) -> list[dict]:
        now = self._clock()
        steps = {a["character"]: a for a in self.world.roster().values()}
        return sorted(({"character": n, "at": since, "step": steps[n]["step"], "result": steps[n]["result"], "place": self.world.names.place(*at)["name"]}
                       for n, (since, at, _) in self._since.items() if now - since >= STILL_S and n in steps), key=lambda r: r["at"])
