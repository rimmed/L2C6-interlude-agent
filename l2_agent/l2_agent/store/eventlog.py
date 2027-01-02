"""
The log of an agent: every line goes into its raw file, and of what a player would tell of its day a row goes into the
history in the database as well (:mod:`.history`). The raw files are gone after a week, the events after two; deals,
milestones and sessions are kept for ever.

:func:`chosen` is the choice, a pure function of the line. Left out on purpose: each hunt, walk and target (they are in
the raw log, and too many), the chat (the social memory has it) and the prices seen (the price book has them).
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .agent_store import CharacterStore
from .rawjournal import RawJournal

log = logging.getLogger(__name__)

ADENA = 57
#: the same failure is told again only after this, with how often it came meanwhile
REPEAT_S = 600.0
FORGET_S = 10 * REPEAT_S
#: how often the state of a session under way is told: what a crash leaves of it is at most this old
STATE_S = 300.0
#: the longest text and list in the ``data`` of an event
TEXT, LIST = 200, 12

#: what is told whenever it happens. Of any other action of the journal only a failure is (the links clicked in dialogs alone
#: would be more than all the rest)
JOURNAL = frozenset(("class_change", "class_quest", "craft", "crystallize", "death", "enchant", "exchange", "fare", "finished", "learn",
                     "pet_lost", "pet_named", "pet_quest", "pet_raise", "quest_abort", "quest_log", "raid", "raise_accepted", "raise_scroll", "recipe", "recommend", "revive"))
MIND = frozenset(("ally_invite", "clan_invite", "clan_joined", "clan_left", "clan_level_up", "directive_failed", "party_joined",
                  "party_left", "recommended"))
#: no "craft" of the market: the journal tells each
MARKET = frozenset(("craft_order", "craft_service", "crystals", "deal", "offline_back", "offline_leave",
                    "store_close", "store_open", "store_refused"))
SIGNS = frozenset(("aa_to_adena", "contributed", "dive", "dive_failed", "entered", "hunted", "join", "join_failed", "joined", "left",
                   "mammon_bought", "mammon_found", "mammon_not_bought", "refused", "reward", "stones_exchanged", "yoke"))
#: what goes into a column of its own or is of use only in the raw log
NOT_DATA = frozenset(("time", "kind", "status", "reason", "why", "seconds", "level", "id", "agent", "account", "class_id",
                      "packets", "action_fails", "messages", "bought", "sold"))
#: where the name of the other player stands
WITH = ("with", "player", "name")

Row = tuple[str, dict[str, Any]]


def chosen(source: str, line: dict) -> list[Row]:
    """The rows of the history a line makes: (``event`` / ``deal`` / ``milestone`` / ``session``, its columns)."""
    return list({"journal": _journal, "mind": _mind, "market": _market, "signs": _signs}[source](line))


def _journal(line: dict) -> Iterator[Row]:
    kind, status = line.get("kind"), line.get("status")
    at, level = line["time"], line.get("level")
    for side in ("bought", "sold"):
        for item_id, count, price in line.get(side) or ():
            yield "deal", {"at": at, "side": side, "item_id": item_id, "count": count, "price": price, "channel": "npc"}
    if kind == "quest_log" and "has" in line:
        return  # what it has at the login is in its memory
    if kind in JOURNAL or status == "failed":
        yield _event("journal", line)
    if kind == "death":
        by = {"by": line.get("by"), "attackers": line.get("attackers"), "place": line.get("at")}
        yield "milestone", {"at": at, "kind": "death", "value": level, "data": by,
                            **({"person": line["by"]} if line.get("by_player") and line.get("by") else {})}
    elif kind == "class_change" and status == "ok":
        yield "milestone", {"at": at, "kind": "class", "value": line.get("class_id"),
                            "data": {"to": line.get("to"), "level": level}}
    elif kind == "raid" and line.get("phase") == "loot":
        yield "milestone", {"at": at, "kind": "raid", "value": line.get("boss"), "data": {"level": level}}


def _mind(line: dict) -> Iterator[Row]:
    kind, at = line.get("kind"), line["time"]
    if kind == "agent_started":
        yield "session", {"at": at, "state": "start"}
    elif kind == "agent_stopped":
        yield "session", {"at": at, "state": "stop"}
    elif kind == "heartbeat":
        yield "session", {"at": at, "state": "on", **{k: line[k] for k in ("level", "exp", "adena") if line.get(k) is not None}}
    elif kind == "level_up":
        yield "milestone", {"at": at, "kind": "level", "value": line.get("level")}
    elif kind in MIND:
        clan = {"clan_joined": line.get("name"), "clan_left": line.get("clan")}.get(kind)
        yield _event("mind", line, clan=clan or (line.get("clan") if kind == "clan_level_up" else None))
        if kind in ("clan_joined", "clan_left"):
            yield "milestone", {"at": at, "kind": kind, **({"clan": clan} if clan else {})}


def _market(line: dict) -> Iterator[Row]:
    kind, at = line.get("kind"), line["time"]
    if kind == "store_deal" or kind == "deal" and "side" in line:  # in a store: its own, or another's
        yield "deal", {"at": at, "side": line["side"], "item_id": line["item_id"], "count": line["count"],
                       "price": line.get("price"), "person": line.get("with"), "channel": "store"}
        return
    if kind in MARKET:
        yield _event("market", line)
    if kind == "deal" and line.get("status") == "done":
        yield from _trade(line)
    elif kind == "offline_back":
        for d in line.get("deals") or ():
            yield "deal", {"at": at, "side": "bought" if line.get("store") == "buy" else "sold", "item_id": d["item_id"],
                           "count": d["count"], "price": d["price"], "channel": "offline"}


def _trade(line: dict) -> Iterator[Row]:
    """A trade by hand. What was paid for one is known only when one thing went against adena: else there is no price."""
    give, take = ({int(i): int(n) for i, n in (line.get(side) or {}).items()} for side in ("give", "take"))
    for side, goods, other in (("sold", give, take), ("bought", take, give)):
        for item_id, count in goods.items():
            if item_id == ADENA or count <= 0:
                continue
            paid = other.get(ADENA) if set(other) <= {ADENA} and len(goods) == 1 else None
            yield "deal", {"at": line["time"], "side": side, "item_id": item_id, "count": count,
                           "price": round(paid / count) if paid else None, "person": line.get("player"), "channel": "trade"}


def _signs(line: dict) -> Iterator[Row]:
    if line.get("kind") in SIGNS:
        yield _event("signs", line)


def _event(source: str, line: dict, clan: str | None = None) -> Row:
    person = next((line[k] for k in WITH if isinstance(line.get(k), str) and line[k]), None) if clan is None else None
    if source == "journal":  # the names there are those of skills and things
        person = line.get("by") if line.get("by_player") else None
    data = {k: _short(v) for k, v in line.items() if k not in NOT_DATA and v not in (None, "", [], {}) and v != person}
    row = {"at": line["time"], "source": source, "kind": line["kind"], "status": line.get("status"),
           "reason": line.get("reason") or line.get("why") or None, "seconds": line.get("seconds"), "level": line.get("level"),
           "person": person, "clan": clan, "data": data}
    return "event", {k: v for k, v in row.items() if v not in (None, "", {})}


def _short(value: Any) -> Any:
    if isinstance(value, str):
        return value[:TEXT]
    if isinstance(value, dict):
        return {str(k): _short(v) for k, v in list(value.items())[:LIST]}
    if isinstance(value, (list, tuple, set)):
        return [_short(v) for v in list(value)[:LIST]]
    return value


class EventLog:
    """``source``: journal, mind, market or signs. Without a store, or with one of files, there is only the raw log."""

    def __init__(self, source: str, path: Path, store: CharacterStore | None = None):
        self.source = source
        self.raw = RawJournal(path)
        self.store = store
        #: a failure -> when it was told last, and how often it came since
        self._failures: dict[tuple, list] = {}
        #: the last state of the session, and when one was told
        self._state: Row | None = None
        self._told = 0.0

    def write(self, *lines: dict) -> None:
        self.raw.append(*lines)
        if self.store is None or not self.store.store.history:
            return
        try:
            rows = [row for line in lines for row in chosen(self.source, line) if self._new(line, row)]
        except (KeyError, TypeError, ValueError, AttributeError):  # a line of another shape must not end the play
            log.exception("The history does not understand a line of %s", self.source)
            return
        if rows:
            self.store.append(rows)

    def _new(self, line: dict, row: Row) -> bool:
        table, columns = row
        if table == "session":
            return self._session(columns)
        if table != "event" or line.get("status") != "failed" and line["kind"] != "directive_failed":
            return True
        key, now = (line["kind"], str(columns.get("reason"))[:80]), line["time"]
        told = self._failures.get(key)
        if told is not None and now - told[0] < REPEAT_S:
            told[1] += 1
            return False
        if told is not None and told[1]:
            columns.setdefault("data", {})["times"] = told[1] + 1
        self._failures = {k: v for k, v in self._failures.items() if now - v[0] < FORGET_S}
        self._failures[key] = [now, 0]
        return True

    def _session(self, columns: dict) -> bool:
        if columns["state"] == "start":
            self._state, self._told = None, 0.0
        elif columns["state"] == "on":
            if columns["at"] - self._told < STATE_S:
                self._state = columns
                return False
            self._state, self._told = None, columns["at"]
        elif self._state is not None:  # the end: with the last it was known to have
            columns.update({k: v for k, v in self._state.items() if k not in ("at", "state")})
        return True


