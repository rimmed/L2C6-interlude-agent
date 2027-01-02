"""
Which piece of an agent's memory goes into which tables, and back. A piece is what a class of the play saves as a whole
(``FILES`` of :mod:`.files` names them); here it becomes rows, so that only what changed is written and the rest of the
world can ask for it in SQL.

``rows(kind, data, who)`` gives the rows a piece consists of, ``read(t, kind, who)`` makes the piece of them again. Names
of players and clans are :class:`Person` and :class:`Clan` until the writer knows their numbers.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from ..persona import MOTIVES, TRAITS
from .database import Transaction

log = logging.getLogger(__name__)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC).replace(tzinfo=None)
#: the lines read back for each player (``society.memory.LINES_KEPT``)
LINES = 20
#: what is said there is said to somebody. The shout and the trade chat everybody hears are not kept.
PERSONAL = ("whisper", "party", "clan", "ally", "alliance")


class Person(str):
    """The name of a player, to be turned into its ``person_id``."""


class Clan(str):
    """The name of a clan, to be turned into its ``clan_id``."""


OTHERS_OF = (Person, Clan)


class Who(NamedTuple):
    """Whose piece it is; the character's numbers are 0 for what belongs to the player."""

    agent: int
    account: int = 0
    character: int = 0


@dataclass(frozen=True)
class Table:
    """
    ``way``: how its rows are written. ``own``: rows that are not in the piece any more are deleted. ``part``: several
    pieces share a row, each has its columns. ``there``: the same, and the row exists. ``merge``: two processes write the
    row, so only changed columns are sent, and ``delta`` as a change ("+0.05"). ``bag``: rows without a key of their own,
    known by what is in them; with ``keeps`` they stay when the piece forgets them.
    """

    way: str
    key: tuple[str, ...]
    delta: str = ""
    number: str = ""
    keeps: bool = False


TABLES = {
    "agent": Table("there", ("agent_id",)),
    "account": Table("there", ("account_id",)),
    "game_character": Table("there", ("character_id",)),
    "persona": Table("own", ("agent_id",)),
    "agent_plan": Table("part", ("agent_id",)),
    "agent_need": Table("own", ("agent_id", "need")),
    "need_remedy": Table("own", ("agent_id", "need", "remedy")),
    "relation": Table("merge", ("agent_id", "person_id"), delta="attitude"),
    "clan_opinion": Table("merge", ("agent_id", "clan_id"), delta="opinion"),
    "chat_line": Table("bag", ("agent_id",), number="line_id", keeps=True),
    "price_seen": Table("bag", ("agent_id",), number="seen_id"),
    "item_shelf": Table("own", ("agent_id", "item_id")),
    "demand_seen": Table("bag", ("agent_id",), number="seen_id"),
    "clientele_seen": Table("own", ("agent_id", "person_id")),
    "known_crafter": Table("own", ("agent_id", "person_id")),
    "character_progress": Table("part", ("character_id",)),
    "character_quest": Table("own", ("character_id", "quest_id")),
    "character_status": Table("own", ("character_id",)),
    "character_clan": Table("own", ("character_id",)),
    "clan_membership": Table("bag", ("character_id",), number="membership_id"),
    "character_craft": Table("part", ("character_id",)),
    "stock_item": Table("own", ("character_id", "item_id")),
    "commission": Table("own", ("character_id", "item_id", "buyer_id")),
    "offline_store": Table("own", ("character_id",)),
    "character_signs": Table("own", ("character_id",)),
    "character_control": Table("part", ("character_id",)),
    "character_enchant": Table("own", ("character_id",)),
    "raid_sight": Table("own", ("agent_id", "boss_id")),
    "raid_trip": Table("own", ("agent_id", "trip_no")),
}


@dataclass
class Rows:
    """table -> key -> the other columns; a ``bag`` counts its rows instead of keys."""

    tables: dict[str, dict[tuple, dict[str, Any]]] = field(default_factory=dict)

    def add(self, table: str, key: tuple, **columns) -> None:
        self.tables.setdefault(table, {})[key] = columns

    def put(self, table: str, owner: int, **columns) -> None:
        bag = self.tables.setdefault(table, {})
        bag[(owner, len(bag))] = columns


def when(t: float | None) -> datetime | None:
    """Seconds since 1970 as the tables keep them; 0 and nothing are ``NULL``."""
    return EPOCH + timedelta(milliseconds=round(float(t) * 1000)) if t else None


def since(at: datetime | None) -> float:
    return round((at - EPOCH).total_seconds(), 3) if at is not None else 0.0


def dump(data: Any) -> str | None:
    return None if data is None else json.dumps(data, ensure_ascii=False, sort_keys=False, allow_nan=False)


def parse(text: str | None, otherwise: Any = None) -> Any:
    return otherwise if text is None else json.loads(text)


def _rest(kind: str, data: dict, *known: str) -> None:
    unknown = set(data) - set(known)
    if unknown:  # a field of a class that has no column: a mistake of ours, seen by tests/test_store_map.py
        log.error("%s: %s not kept, the tables have no place for it", kind, ", ".join(sorted(unknown)))


# -- the player ----------------------------------------------------------------------------------------------------------

NUMBERS = ("reaction_s", "break_every_min", "break_min", "stamina_h")


def _persona(data: dict, who: Who) -> Rows:
    r, extra = Rows(), {k: v for k, v in data.items() if k not in ("traits", "motives", *NUMBERS)}
    for group, names in (("traits", TRAITS), ("motives", MOTIVES)):
        more = {k: v for k, v in data[group].items() if k not in names}
        if more:
            extra[group] = more
    r.add("persona", (who.agent,), **{k: data["traits"][k] for k in TRAITS}, **{k: data["motives"][k] for k in MOTIVES},
          **{k: data[k] for k in NUMBERS}, extra=dump(extra or None))
    return r


def _read_persona(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT * FROM persona WHERE agent_id = %s", [who.agent])
    if row is None:
        return None
    extra = parse(row["extra"], {})
    return {"traits": {**{k: row[k] for k in TRAITS}, **extra.pop("traits", {})},
            "motives": {**{k: row[k] for k in MOTIVES}, **extra.pop("motives", {})}, **{k: row[k] for k in NUMBERS}, **extra}


PLAN = ("aims", "ways", "skills", "content", "faded", "tally")
SEEN = ("met", "places", "made", "bought")
GOAL = ("kind", "much", "done", "since", "until")


def _aims(data: dict, who: Who) -> Rows:
    _rest("aims", data, "goal", "tonight", "hours", "way_since", *PLAN, *SEEN)
    r, goal = Rows(), data.get("goal") or {}
    r.add("agent_plan", (who.agent,), hours=data["hours"], way_since=data["way_since"], tonight=data["tonight"],
          **{f"goal_{k}": goal.get(k) for k in GOAL}, **{k: dump(data[k]) for k in PLAN},
          seen=dump({k: data[k] for k in SEEN if k in data}))
    return r


def _read_aims(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT * FROM agent_plan WHERE agent_id = %s AND aims IS NOT NULL", [who.agent])
    if row is None:
        return None
    return {**{k: parse(row[k]) for k in PLAN}, **{k: row[k] for k in ("tonight", "hours", "way_since")},
            "goal": {k: row[f"goal_{k}"] for k in GOAL} if row["goal_kind"] else None, **parse(row["seen"], {})}


NEED = {"lost": "lost", "now": "now_lost", "sessions": "sessions", "remedy": "remedy", "before": "before_h",
        "lost_before": "before_lost", "from_h": "from_h"}


def _needs(data: dict, who: Who) -> Rows:
    _rest("needs", data, "judged", "hours", "session", "troubles", "known")
    r = Rows()
    r.add("agent_plan", (who.agent,), needs_hours=data["hours"], needs_session_h=data["session"],
          needs_judged=data.get("judged"))
    for need, trouble in data["troubles"].items():
        r.add("agent_need", (who.agent, need), **{NEED[k]: v for k, v in trouble.items()})
    for both, tries in data["known"].items():
        need, _, remedy = both.partition("/")
        r.add("need_remedy", (who.agent, need, remedy), **tries)
    return r


def _read_needs(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT * FROM agent_plan WHERE agent_id = %s AND needs_hours IS NOT NULL", [who.agent])
    if row is None:
        return None
    troubles = t.rows("SELECT * FROM agent_need WHERE agent_id = %s", [who.agent])
    known = t.rows("SELECT * FROM need_remedy WHERE agent_id = %s", [who.agent])
    return {"judged": row["needs_judged"], "hours": row["needs_hours"], "session": row["needs_session_h"],
            "troubles": {n["need"]: {k: n[c] for k, c in NEED.items()} for n in troubles},
            "known": {f"{n['need']}/{n['remedy']}": {"tries": n["tries"], "helped": n["helped"]} for n in known}}


MEMBER = {"kind": "kind", "goal": "goal_level", "grown": "grown", "given_up": "given_up", "hours": "hours",
          "mains": "main_hours", "idle": "idle_sessions"}


def _roster(data: dict, who: Who, character: Callable[[str], int]) -> Rows:
    r = Rows()
    r.add("agent", (who.agent,), main_character_id=character(data["main"]))
    for m in data["members"]:
        _rest("roster", m, "account", "needs", "professions", "made", *MEMBER)
        r.add("game_character", (character(m["account"]),), **{c: m[k] for k, c in MEMBER.items()},
              made_at=when(m["made"]), needs=dump(m["needs"]), wanted_professions=dump(m["professions"]))
    return r


def _read_roster(t: Transaction, who: Who) -> dict | None:
    main = t.row("SELECT ac.key_name FROM agent a JOIN game_character c ON c.character_id = a.main_character_id "
                 "JOIN account ac USING (account_id) WHERE a.agent_id = %s", [who.agent])
    if main is None:
        return None
    rows = t.rows("SELECT ac.key_name, c.* FROM game_character c JOIN account ac USING (account_id) "
                  "WHERE ac.agent_id = %s AND c.kind <> 'first' ORDER BY c.made_at, c.character_id", [who.agent])
    return {"main": main["key_name"], "members": [
        {"account": m["key_name"], **{k: m[c] for k, c in MEMBER.items()}, "grown": bool(m["grown"]),
         "given_up": bool(m["given_up"]), "made": since(m["made_at"]), "needs": parse(m["needs"], []),
         "professions": parse(m["wanted_professions"], {})} for m in rows]}


def _social(data: dict, who: Who) -> Rows:
    """Only the people it has to do with: who was merely heard shouting is not somebody it knows."""
    r = Rows()
    for name, p in data["people"].items():
        _rest("social", p, "attitude", "facts", "lines", "met", "seen", "merits", "gave_rec", "got_rec")
        lines = [line for line in p["lines"] if line.get("channel") in PERSONAL]
        if not any((lines, p["attitude"], p["facts"], p.get("merits"), p.get("gave_rec"), p.get("got_rec"))):
            continue
        r.add("relation", (who.agent, Person(name)), attitude=p["attitude"], met_at=when(p["met"]), seen_at=when(p["seen"]),
              facts=dump(p["facts"]), merits=dump(p.get("merits") or None), gave_rec_at=when(p.get("gave_rec")),
              got_rec_at=when(p.get("got_rec")))
        for line in lines:
            r.put("chat_line", who.agent, said_at=when(line["time"]), person_id=Person(name), mine=line["who"] != name,
                  channel=line["channel"], text=line["text"])
    return r


def _read_social(t: Transaction, who: Who) -> dict | None:
    rows = t.rows("SELECT p.name, r.* FROM relation r JOIN person p USING (person_id) WHERE r.agent_id = %s", [who.agent])
    if not rows:
        return None
    me = t.row("SELECT code FROM agent WHERE agent_id = %s", [who.agent])["code"]
    people = {r["name"]: {"attitude": r["attitude"], "facts": parse(r["facts"], []), "lines": [],
                          "met": since(r["met_at"]), "seen": since(r["seen_at"]), "merits": parse(r["merits"], []),
                          "gave_rec": since(r["gave_rec_at"]), "got_rec": since(r["got_rec_at"])} for r in rows}
    for c in t.rows("SELECT * FROM (SELECT l.*, p.name, ROW_NUMBER() OVER (PARTITION BY l.person_id "
                    "ORDER BY l.said_at DESC, l.line_id DESC) AS nth FROM chat_line l JOIN person p USING (person_id) "
                    "WHERE l.agent_id = %s) x WHERE nth <= %s ORDER BY said_at, line_id", [who.agent, LINES]):
        if c["name"] in people:
            people[c["name"]]["lines"].append({"time": since(c["said_at"]), "who": me if c["mine"] else c["name"],
                                               "channel": c["channel"], "text": c["text"]})
    return {"agent": me, "people": people}


# -- clans ---------------------------------------------------------------------------------------------------------------

TIMES = {"heard": "heard_at", "asked": "asked_at", "invited": "invited_at"}
CURRENT = ("clan", "joined", "given", "gave_at")


def _opinions(r: Rows, kind: str, clans: dict, who: Who) -> None:
    for name, c in clans.items():
        _rest(kind, c, "opinion", "facts", "recruiter", "min_level", "academy", *TIMES)
        r.add("clan_opinion", (who.agent, Clan(name)), opinion=c["opinion"], min_level=c["min_level"],
              recruiter_id=Person(c["recruiter"]) if c["recruiter"] else None, academy=c["academy"],
              facts=dump(c["facts"]), **{col: when(c[k]) for k, col in TIMES.items()})


def _read_opinions(t: Transaction, who: Who) -> dict:
    rows = t.rows("SELECT k.name, p.name AS recruiter, o.* FROM clan_opinion o JOIN known_clan k USING (clan_id) "
                  "LEFT JOIN person p ON p.person_id = o.recruiter_id WHERE o.agent_id = %s", [who.agent])
    return {r["name"]: {"opinion": r["opinion"], "facts": parse(r["facts"], []), "recruiter": r["recruiter"] or "",
                        "min_level": r["min_level"], "academy": bool(r["academy"]),
                        **{k: since(r[c]) for k, c in TIMES.items()}} for r in rows}


def _clan(data: dict, who: Who) -> Rows:
    _rest("clan", data, "agent", "clans", "history", "current", "join_after", "create_after", "quiet_since", "charter",
          "members_seen", "helpers")
    r = Rows()
    _opinions(r, "clan", data["clans"], who)
    r.add("character_clan", (who.character,), join_after=when(data["join_after"]), create_after=when(data["create_after"]),
          quiet_since=when(data["quiet_since"]), charter=dump(data["charter"]), members_seen=dump(data["members_seen"]),
          helpers=dump(data["helpers"]))
    for h in data["history"]:
        r.put("clan_membership", who.character, clan_id=Clan(h["clan"]), joined_at=when(h["joined"]),
              left_at=when(h["left"]), why=h["why"], given=0, gave_at=None, told=None)
    now = data["current"]
    if now:
        r.put("clan_membership", who.character, clan_id=Clan(now["clan"]) if now.get("clan") else None,
              joined_at=when(now.get("joined")), left_at=None, why=None, given=now.get("given", 0),
              gave_at=when(now.get("gave_at")), told=dump({k: v for k, v in now.items() if k not in CURRENT}))
    return r


def _read_clan(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT * FROM character_clan WHERE character_id = %s", [who.character])
    if row is None:
        return None
    out = {"agent": t.row("SELECT code FROM agent WHERE agent_id = %s", [who.agent])["code"],
           "clans": _read_opinions(t, who), "history": [], "current": {},
           **{k: since(row[k]) for k in ("join_after", "create_after", "quiet_since")}, "charter": parse(row["charter"], {}),
           "members_seen": parse(row["members_seen"], {}), "helpers": parse(row["helpers"], [])}
    for m in t.rows("SELECT m.*, k.name FROM clan_membership m LEFT JOIN known_clan k USING (clan_id) "
                    "WHERE m.character_id = %s ORDER BY m.left_at IS NULL, m.left_at, m.membership_id", [who.character]):
        if m["left_at"] is not None:
            out["history"].append({"clan": m["name"], "joined": since(m["joined_at"]), "left": since(m["left_at"]),
                                   "why": m["why"]})
        else:
            own = {"clan": m["name"], "joined": since(m["joined_at"]), "given": m["given"], "gave_at": since(m["gave_at"])}
            out["current"] = {**parse(m["told"], {}), **(own if m["name"] else {})}
    return out


def _clan_heard(data: dict, who: Who) -> Rows:
    r = Rows()
    _opinions(r, "clan_heard", data["clans"], who)
    # when it may join again comes with every status of the agent, and may be "never"
    r.add("agent_plan", (who.agent,), clan_talk=dump({k: v for k, v in data.items()
                                                      if k not in ("agent", "clans", "join_after", "create_after")}))
    return r


def _read_clan_heard(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT a.code, p.clan_talk FROM agent_plan p JOIN agent a USING (agent_id) "
                "WHERE p.agent_id = %s AND p.clan_talk IS NOT NULL", [who.agent])
    return row and {"agent": row["code"], "clans": _read_opinions(t, who), **parse(row["clan_talk"])}


# -- the market ----------------------------------------------------------------------------------------------------------


def _prices(data: dict, who: Who) -> Rows:
    r = Rows()
    for item, rows in data.items():
        if item == "shelf":
            for shelved, c in rows.items():
                _rest("prices", c, "hours", "marks")
                r.add("item_shelf", (who.agent, int(shelved)), hours=c.get("hours", 0.0), marks=c.get("marks", 0))
            continue
        for s in rows:
            r.put("price_seen", who.agent, seen_at=when(s["time"]), item_id=int(item), kind=s["kind"],
                  person_id=Person(s["who"]) if s["who"] else None, price=s["price"], count=s["count"])
    return r


def _read_prices(t: Transaction, who: Who) -> dict | None:
    out: dict[str, Any] = {}
    for s in t.rows("SELECT s.*, p.name FROM price_seen s LEFT JOIN person p USING (person_id) WHERE s.agent_id = %s "
                    "ORDER BY s.seen_at, s.seen_id", [who.agent]):
        out.setdefault(str(s["item_id"]), []).append({"price": s["price"], "kind": s["kind"], "who": s["name"] or "",
                                                      "time": since(s["seen_at"]), "count": s["count"]})
    shelf = t.rows("SELECT * FROM item_shelf WHERE agent_id = %s", [who.agent])
    if shelf:
        out["shelf"] = {str(s["item_id"]): {"hours": s["hours"], "marks": s["marks"]} for s in shelf}
    return out or None


def _demand(data: list, who: Who) -> Rows:
    r = Rows()
    for at, item, what, weight, name in data:
        r.put("demand_seen", who.agent, seen_at=when(at), item_id=item, what=what, weight=weight,
              person_id=Person(name) if name else None)
    return r


def _read_demand(t: Transaction, who: Who) -> list | None:
    rows = t.rows("SELECT d.*, p.name FROM demand_seen d LEFT JOIN person p USING (person_id) WHERE d.agent_id = %s "
                  "ORDER BY d.seen_at, d.seen_id", [who.agent])
    return [[since(d["seen_at"]), d["item_id"], d["what"], d["weight"], d["name"] or ""] for d in rows] or None


def _clientele(data: dict, who: Who) -> Rows:
    r = Rows()
    for name, (at, weapon) in data.items():
        r.add("clientele_seen", (who.agent, Person(name)), weapon_id=weapon, seen_at=when(at))
    return r


def _read_clientele(t: Transaction, who: Who) -> dict | None:
    rows = t.rows("SELECT c.*, p.name FROM clientele_seen c JOIN person p USING (person_id) WHERE c.agent_id = %s "
                  "ORDER BY c.seen_at", [who.agent])
    return {c["name"]: [since(c["seen_at"]), c["weapon_id"]] for c in rows} or None


def _crafters(data: list, who: Who) -> Rows:
    r = Rows()
    for c in data:
        _rest("crafters", c, "name", "town", "at", "fees", "max_mp", "off_until")
        r.add("known_crafter", (who.agent, Person(c["name"])), town=c["town"], seen_at=when(c["at"]), max_mp=c["max_mp"],
              off_until=when(c["off_until"]), fees=dump(c["fees"]))
    return r


def _read_crafters(t: Transaction, who: Who) -> list | None:
    rows = t.rows("SELECT c.*, p.name FROM known_crafter c JOIN person p USING (person_id) WHERE c.agent_id = %s "
                  "ORDER BY c.seen_at DESC", [who.agent])
    return [{"name": c["name"], "town": c["town"], "at": since(c["seen_at"]), "fees": parse(c["fees"]),
             "max_mp": c["max_mp"], "off_until": since(c["off_until"])} for c in rows] or None


def _commissions(data: list, who: Who) -> Rows:
    r = Rows()
    for c in data:
        r.add("commission", (who.character, c["item_id"], Person(c["buyer"])), price=c["price"], town=c["town"],
              asked_at=when(c["at"]))
    return r


def _read_commissions(t: Transaction, who: Who) -> list | None:
    rows = t.rows("SELECT c.*, p.name FROM commission c JOIN person p ON p.person_id = c.buyer_id "
                  "WHERE c.character_id = %s ORDER BY c.asked_at", [who.character])
    return [{"item_id": c["item_id"], "buyer": c["name"], "price": c["price"], "town": c["town"],
             "at": since(c["asked_at"])} for c in rows] or None


def _offline(data: dict, who: Who) -> Rows:
    _rest("offline", data, "left_at", "kind", "listed", "adena", "bag", "at", "name")
    r, (x, y, z) = Rows(), data["at"]
    r.add("offline_store", (who.character,), kind=data["kind"], left_at=when(data["left_at"]), adena=data["adena"],
          x=x, y=y, z=z, listed=dump(data["listed"]), bag=dump(data["bag"]))
    return r


def _read_offline(t: Transaction, who: Who) -> dict | None:
    o = t.row("SELECT o.*, c.name FROM offline_store o JOIN game_character c USING (character_id) "
              "WHERE o.character_id = %s", [who.character])
    return o and {"left_at": since(o["left_at"]), "kind": o["kind"], "listed": parse(o["listed"]), "adena": o["adena"],
                  "bag": parse(o["bag"]), "at": [o["x"], o["y"], o["z"]], "name": o["name"] or ""}


# -- crafting ------------------------------------------------------------------------------------------------------------


def _raids(data: dict, who: Who) -> Rows:
    _rest("raids", data, "sights", "trips")
    r = Rows()
    for s in data["sights"]:
        _rest("raids", s, "boss", "state", "at", "who")
        r.add("raid_sight", (who.agent, s["boss"]), state=s["state"], seen_at=when(s["at"]),
              person_id=Person(s["who"]) if s["who"] else None)
    for t in data["trips"]:
        _rest("raids", t, "number", "boss", "at", "result", "strain", "party", "deaths", "left")
        r.add("raid_trip", (who.agent, t["number"]), boss_id=t["boss"], ended_at=when(t["at"]), result=t["result"], strain=t["strain"],
              party=t["party"], deaths=t["deaths"], hp_left=t["left"])
    return r


def _read_raids(t: Transaction, who: Who) -> dict | None:
    sights = t.rows("SELECT s.*, p.name FROM raid_sight s LEFT JOIN person p USING (person_id) WHERE s.agent_id = %s "
                    "ORDER BY s.seen_at, s.boss_id", [who.agent])
    trips = t.rows("SELECT * FROM raid_trip WHERE agent_id = %s ORDER BY trip_no", [who.agent])
    return {"sights": [{"boss": s["boss_id"], "state": s["state"], "at": since(s["seen_at"]), "who": s["name"] or ""} for s in sights],
            "trips": [{"number": r["trip_no"], "boss": r["boss_id"], "at": since(r["ended_at"]), "result": r["result"],
                       "strain": r["strain"], "party": r["party"], "deaths": r["deaths"], "left": r["hp_left"]} for r in trips]
            } if sights or trips else None


def _circle(data: list, who: Who, character: Callable[[str], int]) -> Rows:
    r = Rows()
    for s in data:
        _rest("circle", s, "account", "name", "level", "craft", "room", "adena", "position", "recipes", "needs", "at")
        number = character(s["account"])
        r.add("character_craft", (number,), level=s["level"], craft_level=s["craft"], room=s["room"], adena=s["adena"],
              position=dump(s["position"]), recipes=dump(s["recipes"]), needs=dump(s["needs"]), told_at=when(s["at"]))
        if s["name"]:
            r.add("game_character", (number,), name=s["name"])
    return r


def _read_circle(t: Transaction, who: Who) -> list | None:
    rows = t.rows("SELECT f.*, c.name, a.key_name FROM character_craft f JOIN game_character c USING (character_id) "
                  "JOIN account a USING (account_id) WHERE a.agent_id = %s AND f.told_at IS NOT NULL "
                  "ORDER BY f.character_id", [who.agent])
    return [{"account": s["key_name"], "name": s["name"] or "", "level": s["level"], "craft": s["craft_level"],
             "room": s["room"], "adena": s["adena"], "position": parse(s["position"]), "recipes": parse(s["recipes"]),
             "needs": parse(s["needs"]), "at": since(s["told_at"])} for s in rows] or None


def _orders(data: dict, who: Who) -> Rows:
    _rest("orders", data, "chosen", "best", "best_at", "left")
    r = Rows()
    r.add("character_craft", (who.character,), wish_item=data["chosen"], wish_best=data["best"],
          wish_at=when(data["best_at"]), wish_left=dump(data["left"]))
    return r


def _read_orders(t: Transaction, who: Who) -> dict | None:
    w = t.row("SELECT * FROM character_craft WHERE character_id = %s AND wish_item IS NOT NULL", [who.character])
    return w and {"chosen": w["wish_item"], "best": w["wish_best"], "best_at": since(w["wish_at"]),
                  "left": parse(w["wish_left"], {})}


def _stockroom(data: dict, who: Who) -> Rows:
    _rest("stockroom", data, "known", "counts")
    r = Rows()
    r.add("character_craft", (who.character,), stock_known=data["known"])
    for item, count in data["counts"].items():
        r.add("stock_item", (who.character, int(item)), count=count)
    return r


def _read_stockroom(t: Transaction, who: Who) -> dict | None:
    row = t.row("SELECT stock_known FROM character_craft WHERE character_id = %s", [who.character])
    items = t.rows("SELECT * FROM stock_item WHERE character_id = %s", [who.character])
    if not items and not (row and row["stock_known"]):
        return None
    return {"known": bool(row and row["stock_known"]), "counts": {str(i["item_id"]): i["count"] for i in items}}


# -- the character -------------------------------------------------------------------------------------------------------

PROGRESS = ("profession", "deaths", "tutorial_done", "helper_met", "gem_done", "raised", "mana_waited", "recipes_passed")
PROGRESS_JSON = ("income", "failed", "no_warehouse", "guild_coupons", "pets", "soul")
QUESTS = ("done_quests", "fruitless", "quest_pace", "quest_slow", "quest_lacks", "quest_deaths")


def _state(data: dict, who: Who) -> Rows:
    _rest("state", data, "started", *PROGRESS, *PROGRESS_JSON, *QUESTS)
    r = Rows()
    r.add("character_progress", (who.character,), started_at=when(data["started"]), **{k: data[k] for k in PROGRESS if k in data},
          **{k: dump(data[k]) for k in PROGRESS_JSON if k in data})
    order = {int(q): i for i, q in enumerate(data.get("done_quests", []))}
    told = [{int(q): v for q, v in data.get(k, {}).items()} for k in QUESTS[1:]]
    fruitless, pace, slow, lacks, deaths = told
    for q in sorted(set(order).union(*told)):
        pace_s, pace_items = pace.get(q, (None, None))
        r.add("character_quest", (who.character, q), done=q in order, done_order=order.get(q), fruitless=fruitless.get(q),
              pace_s=pace_s, pace_items=pace_items, slow_level=slow.get(q), lacks=dump(lacks.get(q)),
              lone_deaths=dump(deaths.get(q)))
    return r


def _read_state(t: Transaction, who: Who) -> dict | None:
    p = t.row("SELECT * FROM character_progress WHERE character_id = %s AND started_at IS NOT NULL", [who.character])
    if p is None:
        return None
    quests = t.rows("SELECT * FROM character_quest WHERE character_id = %s ORDER BY done_order, quest_id", [who.character])
    out = {"started": since(p["started_at"]), **{k: p[k] for k in PROGRESS},
           **{k: bool(p[k]) for k in ("tutorial_done", "helper_met", "gem_done")},
           **{k: parse(p[k]) for k in PROGRESS_JSON if p[k] is not None}, "done_quests": [q["quest_id"] for q in quests if q["done"]]}
    for name, of in (("fruitless", lambda q: q["fruitless"]), ("quest_slow", lambda q: q["slow_level"]),
                     ("quest_pace", lambda q: None if q["pace_s"] is None else [q["pace_s"], q["pace_items"]]),
                     ("quest_lacks", lambda q: parse(q["lacks"])), ("quest_deaths", lambda q: parse(q["lone_deaths"]))):
        out[name] = {str(q["quest_id"]): of(q) for q in quests if of(q) is not None}
    return out


STATUS = ("class_id", "level", "exp", "sp", "adena", "area", "skills", "result")


def _status(data: dict, who: Who) -> Rows:
    r, (x, y, z) = Rows(), data.get("position") or (None, None, None)
    r.add("character_status", (who.character,), seen_at=when(data["time"]), x=x, y=y, z=z, step=dump(data.get("step")),
          **{k: data.get(k) for k in STATUS})
    if data.get("name"):
        r.add("game_character", (who.character,), name=data["name"])
    return r


def _read_status(t: Transaction, who: Who) -> dict | None:
    s = t.row("SELECT s.*, c.name, a.key_name, g.code, p.deaths, p.started_at FROM character_status s "
              "JOIN game_character c USING (character_id) JOIN account a USING (account_id) JOIN agent g USING (agent_id) "
              "LEFT JOIN character_progress p USING (character_id) WHERE s.character_id = %s", [who.character])
    if s is None:
        return None
    done = t.rows("SELECT quest_id FROM character_quest WHERE character_id = %s AND done ORDER BY done_order", [who.character])
    return {"account": s["key_name"], "agent": s["code"], "name": s["name"], **{k: s[k] for k in STATUS},
            "position": [s["x"], s["y"], s["z"]], "step": parse(s["step"], []), "time": since(s["seen_at"]),
            "deaths": s["deaths"] or 0, "started": since(s["started_at"]), "done_quests": [q["quest_id"] for q in done]}


SIGNS = ("period", "winner", "cabal", "seal", "contributed", "rewarded")


def _signs(data: dict, who: Who) -> Rows:
    _rest("signs", data, "seals", "seen_at", "cabal_at", *SIGNS)
    r = Rows()
    r.add("character_signs", (who.character,), **{k: data[k] for k in SIGNS}, seen_at=when(data["seen_at"]),
          cabal_at=when(data["cabal_at"]), seals=dump(data["seals"]))
    return r


def _read_signs(t: Transaction, who: Who) -> dict | None:
    s = t.row("SELECT * FROM character_signs WHERE character_id = %s", [who.character])
    return s and {**{k: s[k] for k in SIGNS}, "rewarded": bool(s["rewarded"]), "seals": parse(s["seals"], {}),
                  "seen_at": since(s["seen_at"]), "cabal_at": since(s["cabal_at"])}


def _enchant(data: dict, who: Who) -> Rows:
    _rest("enchant", data, "rest_until", "raised", "broken")
    r = Rows()
    r.add("character_enchant", (who.character,), rest_until=when(data["rest_until"]), raised=data["raised"], broken=data["broken"])
    return r


def _read_enchant(t: Transaction, who: Who) -> dict | None:
    e = t.row("SELECT * FROM character_enchant WHERE character_id = %s", [who.character])
    return e and {"rest_until": since(e["rest_until"]), "raised": e["raised"], "broken": e["broken"]}


def _mode(data: dict, who: Who) -> Rows:
    _rest("mode", data, "kind", "args", "why", "time", "account")
    r = Rows()
    r.add("character_control", (who.character,), mode=data["kind"], mode_args=dump(data["args"]), why=data["why"],
          set_at=when(data["time"]), mode_account=data.get("account"))
    return r


def _read_mode(t: Transaction, who: Who) -> dict | None:
    m = t.row("SELECT * FROM character_control WHERE character_id = %s AND mode IS NOT NULL", [who.character])
    return m and {"kind": m["mode"], "args": parse(m["mode_args"]), "why": m["why"], "time": since(m["set_at"]),
                  **({"account": m["mode_account"]} if m["mode_account"] else {})}


def _one(table: str, column: str) -> tuple[Callable, Callable]:
    """A piece that is one JSON column."""
    def rows(data: Any, who: Who) -> Rows:
        r = Rows()
        r.add(table, (who.character,), **{column: dump(data)})
        return r

    def read(t: Transaction, who: Who) -> Any:
        row = t.row(f"SELECT {column} AS c FROM {table} WHERE character_id = %s", [who.character])
        return parse(row["c"]) if row else None
    return rows, read


LOOK = {"name": "name", "race": "race", "female": "female", "class_id": "base_class", "hair_style": "hair_style",
        "hair_color": "hair_color", "face": "face", "profession": "profession", "reason": "made_reason"}


def _account(data: dict, who: Who) -> Rows:
    """``password``: as the vault gave it, ``[hex, version]``; the plain one never comes here."""
    _rest("account", data, "login", "password", "confirmed", "character")
    r, (secret, version) = Rows(), data["password"]
    r.add("account", (who.account,), login=data["login"], password_enc=bytes.fromhex(secret), key_version=version,
          confirmed=data["confirmed"])
    made = data.get("character")
    if made:
        _rest("account", made, *LOOK)
        r.add("game_character", (who.character,), **{c: made.get(k) for k, c in LOOK.items()})
    return r


def _read_account(t: Transaction, who: Who) -> dict | None:
    a = t.row("SELECT * FROM account WHERE account_id = %s AND password_enc <> ''", [who.account])
    if a is None:
        return None
    c = t.row("SELECT * FROM game_character WHERE character_id = %s AND race IS NOT NULL", [who.character])
    return {"login": a["login"], "password": [a["password_enc"].hex(), a["key_version"]], "confirmed": bool(a["confirmed"]),
            "character": c and {**{k: c[col] for k, col in LOOK.items()}, "female": bool(c["female"])}}


@dataclass(frozen=True)
class Piece:
    """``of``: ``agent`` or ``character``. ``others``: its rows name other characters of the player."""

    of: str
    to_rows: Callable
    from_rows: Callable[[Transaction, Who], Any]
    tables: tuple[str, ...]
    others: bool = False


PIECES = {
    "persona": Piece("agent", _persona, _read_persona, ("persona",)),
    "aims": Piece("agent", _aims, _read_aims, ("agent_plan",)),
    "needs": Piece("agent", _needs, _read_needs, ("agent_plan", "agent_need", "need_remedy")),
    "roster": Piece("agent", _roster, _read_roster, ("agent", "game_character"), others=True),
    "social": Piece("agent", _social, _read_social, ("relation", "chat_line")),
    "clan_heard": Piece("agent", _clan_heard, _read_clan_heard, ("clan_opinion", "agent_plan")),
    "prices": Piece("agent", _prices, _read_prices, ("price_seen", "item_shelf")),
    "demand": Piece("agent", _demand, _read_demand, ("demand_seen",)),
    "clientele": Piece("agent", _clientele, _read_clientele, ("clientele_seen",)),
    "crafters": Piece("agent", _crafters, _read_crafters, ("known_crafter",)),
    "raids": Piece("agent", _raids, _read_raids, ("raid_sight", "raid_trip")),
    "circle": Piece("agent", _circle, _read_circle, ("character_craft", "game_character"), others=True),
    "account": Piece("character", _account, _read_account, ("account", "game_character")),
    "clan": Piece("character", _clan, _read_clan, ("clan_opinion", "character_clan", "clan_membership")),
    "commissions": Piece("character", _commissions, _read_commissions, ("commission",)),
    "offline": Piece("character", _offline, _read_offline, ("offline_store",)),
    "orders": Piece("character", _orders, _read_orders, ("character_craft",)),
    "stockroom": Piece("character", _stockroom, _read_stockroom, ("character_craft", "stock_item")),
    "stowed": Piece("character", *_one("character_progress", "stowed"), ("character_progress",)),
    "state": Piece("character", _state, _read_state, ("character_progress", "character_quest")),
    "status": Piece("character", _status, _read_status, ("character_status", "game_character")),
    "signs": Piece("character", _signs, _read_signs, ("character_signs",)),
    "enchant": Piece("character", _enchant, _read_enchant, ("character_enchant",)),
    "mode": Piece("character", _mode, _read_mode, ("character_control",)),
    "tuning": Piece("character", *_one("character_control", "tuning"), ("character_control",)),
}
