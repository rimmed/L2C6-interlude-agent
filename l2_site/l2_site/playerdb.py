"""The questions about one agent as a player: plans, needs, sessions, people, talks, trade, and about what happens to all of them.

What grows without end (``event``, ``chat_line``, ``deal``, ``milestone``) is asked for only along its indexes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .agentdb import MOTIVES, TRAITS, parse
from .db import ReadDb, many, stamp

ADENA = 57
#: the milestones each kind of the chronicle is made of
MILESTONES = {"death": ("death",), "level": ("level",), "class": ("class",), "raid": ("raid",), "clan": ("clan_joined", "clan_left")}
#: and the events of the agents' journals
EVENTS = {"enchant": ("enchant",), "craft": ("craft", "craft_order", "craft_service"), "pet": ("pet_quest", "pet_named", "pet_lost", "pet_raise"),
          "party": ("party_joined", "party_left"),
          "store": ("store_open", "store_close", "offline_leave", "offline_back")}
#: the last of each kind is found by ``kind, at``; "all" leaves out what comes every minute
ALL = (*MILESTONES, "enchant")
KINDS = (*MILESTONES, *EVENTS, "deal")


def _time(at: float) -> datetime:
    return datetime.fromtimestamp(round(at, 3), UTC).replace(tzinfo=None)


def _utc(hours: float) -> datetime:
    return datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=hours)


class PlayerDb:
    def __init__(self, db: ReadDb):
        self.db = db

    # -- one agent ---------------------------------------------------------------------------------------------------------

    def head(self, agent: int) -> dict | None:
        row = self.db.row("SELECT g.*, l.host, l.pid, l.until_at, l.until_at > UTC_TIMESTAMP(3) AS runs FROM agent g "
                          "LEFT JOIN agent_lease l USING (agent_id) WHERE g.agent_id = %s", [agent])
        return row and {"id": agent, "nick": row["code"], "state": row["state"], "main": row["main_character_id"], "made": stamp(row["created_at"]),
                        "runs": bool(row["runs"]), "host": row["host"], "pid": row["pid"], "seen": stamp(row["until_at"])}

    def characters(self, agent: int) -> list[dict]:
        rows = self.db.rows("SELECT c.character_id, c.name, c.kind, c.made_reason, c.goal_level, c.made_at, c.grown, c.given_up, c.hours, a.key_name, "
                            "s.seen_at, s.area, s.step, s.result, p.deaths, t.mode, t.why FROM account a JOIN game_character c USING (account_id) "
                            "LEFT JOIN character_status s USING (character_id) LEFT JOIN character_progress p USING (character_id) "
                            "LEFT JOIN character_control t USING (character_id) WHERE a.agent_id = %s ORDER BY a.account_id, c.character_id", [agent])
        return [{**{k: r[k] for k in ("name", "kind", "area", "result", "mode", "why", "goal_level", "hours")}, "character": r["character_id"],
                 "key": r["key_name"], "reason": r["made_reason"], "made": stamp(r["made_at"]), "grown": bool(r["grown"]), "given_up": bool(r["given_up"]),
                 "seen": stamp(r["seen_at"]), "step": parse(r["step"]), "deaths": r["deaths"] or 0} for r in rows]

    def persona(self, agent: int) -> dict | None:
        row = self.db.row("SELECT * FROM persona WHERE agent_id = %s", [agent])
        return row and {"traits": {k: round(row[k], 2) for k in TRAITS}, "motives": {k: round(row[k], 2) for k in MOTIVES},
                        **{k: round(row[k], 2) for k in ("reaction_s", "break_every_min", "break_min", "stamina_h")}}

    def plan(self, agent: int) -> dict | None:
        row = self.db.row("SELECT * FROM agent_plan WHERE agent_id = %s", [agent])
        if row is None:
            return None
        content = (parse(row["content"]) or {}).get("level", {})
        return {
            "hours": row["hours"], "tonight": row["tonight"], "ways": parse(row["ways"]) or [], "skills": parse(row["skills"]) or {},
            "aims": [{**a, "content": content.get(a["aim"])} for a in parse(row["aims"]) or []],
            "goal": {"kind": row["goal_kind"], "much": row["goal_much"], "done": row["goal_done"],
                     "left_h": row["goal_until"] - row["hours"]} if row["goal_kind"] else None,
        }

    def needs(self, agent: int) -> list[dict]:
        """What it lacks, the worst first, and what it tried against that."""
        tried: dict[str, list[dict]] = {}
        for r in self.db.rows("SELECT need, remedy, tries, helped FROM need_remedy WHERE agent_id = %s ORDER BY tries DESC", [agent]):
            tried.setdefault(r.pop("need"), []).append(r)
        needs = self.db.rows("SELECT need, lost, now_lost, sessions, remedy FROM agent_need WHERE agent_id = %s ORDER BY lost DESC", [agent])
        return [{**n, "tried": tried.get(n["need"], [])} for n in needs]

    def sessions(self, characters: list[int], limit: int = 40) -> list[dict]:
        if not characters:
            return []
        rows = self.db.rows(f"SELECT * FROM play_session WHERE character_id IN ({many(characters)}) ORDER BY started_at DESC LIMIT %s",
                            [*characters, limit])
        return [{"character": r["character_id"], "host": r["host"], "from": stamp(r["started_at"]), "to": stamp(r["ended_at"]), "end": r["end_reason"],
                 **{k: [r[f"{k}_from"], r[f"{k}_to"]] for k in ("level", "exp", "adena")}} for r in rows]

    def people(self, agent: int, limit: int = 30) -> dict:
        """Whom it likes most, whom least; who leaves it cold is only counted."""
        ask = ("SELECT p.name, r.attitude, r.met_at, r.seen_at, r.facts FROM relation r JOIN person p USING (person_id) "
               "WHERE r.agent_id = %s AND r.attitude {} 0 ORDER BY r.attitude {}, r.seen_at DESC LIMIT %s")

        def told(rows):
            return [{"name": r["name"], "attitude": round(r["attitude"], 2), "met": stamp(r["met_at"]), "seen": stamp(r["seen_at"]),
                     "facts": [f if isinstance(f, str) else " ".join(map(str, f)) if isinstance(f, list) else str(f) for f in parse(r["facts"]) or []]}
                    for r in rows]
        return {"total": self.db.row("SELECT COUNT(*) AS n FROM relation WHERE agent_id = %s", [agent])["n"],
                "liked": told(self.db.rows(ask.format(">", "DESC"), [agent, limit])), "disliked": told(self.db.rows(ask.format("<", "ASC"), [agent, limit]))}

    def clans(self, agent: int) -> list[dict]:
        rows = self.db.rows("SELECT k.name, o.opinion, p.name AS recruiter, o.heard_at, o.invited_at FROM clan_opinion o JOIN known_clan k USING (clan_id) "
                            "LEFT JOIN person p ON p.person_id = o.recruiter_id WHERE o.agent_id = %s ORDER BY o.opinion DESC LIMIT 30", [agent])
        return [{"name": r["name"], "opinion": round(r["opinion"], 2), "recruiter": r["recruiter"], "heard": stamp(r["heard_at"]),
                 "invited": stamp(r["invited_at"])} for r in rows]

    def crafters(self, agent: int) -> list[dict]:
        rows = self.db.rows("SELECT p.name, c.town, c.seen_at FROM known_crafter c JOIN person p USING (person_id) WHERE c.agent_id = %s "
                            "ORDER BY c.seen_at DESC LIMIT 30", [agent])
        return [{"name": r["name"], "town": r["town"], "seen": stamp(r["seen_at"])} for r in rows]

    def trade(self, agent: int, characters: list[int]) -> dict:
        """The last deals with people and shops, what they came to in a week, what nobody buys and what it wishes for."""
        if not characters:
            return {"deals": [], "week": {}, "shelf": [], "wishes": []}
        mine = many(characters)
        deals = self.db.rows(f"SELECT d.deal_id, d.at, d.character_id, d.side, d.item_id, d.count, d.price, d.channel, d.town, p.name AS person FROM deal d "
                             f"LEFT JOIN person p USING (person_id) WHERE d.character_id IN ({mine}) ORDER BY d.at DESC LIMIT 50", characters)
        week = self.db.rows(f"SELECT side, SUM(count * price) AS adena, COUNT(*) AS n FROM deal WHERE character_id IN ({mine}) AND at > %s GROUP BY side",
                            [*characters, _utc(168)])
        shelf = self.db.rows("SELECT item_id, hours, marks FROM item_shelf WHERE agent_id = %s ORDER BY hours DESC LIMIT 20", [agent])
        wishes = self.db.rows(f"SELECT character_id, wish_item FROM character_craft WHERE wish_item IS NOT NULL AND character_id IN ({mine})", characters)
        return {"deals": [self._deal(d) for d in deals], "shelf": shelf, "wishes": wishes,
                "week": {r["side"]: {"adena": int(r["adena"] or 0), "deals": r["n"]} for r in week}}

    def enchants(self, characters: list[int]) -> dict:
        row = self.db.row(f"SELECT SUM(raised) AS raised, SUM(broken) AS broken FROM character_enchant WHERE character_id IN ({many(characters)})",
                          characters) if characters else None
        return {k: int((row or {}).get(k) or 0) for k in ("raised", "broken")}

    # -- what it said and heard ----------------------------------------------------------------------------------------------

    def partners(self, agent: int) -> list[dict]:
        """With whom it talked in the days that are kept, the latest first."""
        rows = self.db.rows("SELECT c.person_id, p.name, COUNT(*) AS n, MAX(c.said_at) AS said_at FROM chat_line c JOIN person p USING (person_id) "
                            "WHERE c.agent_id = %s GROUP BY c.person_id, p.name ORDER BY said_at DESC LIMIT 200", [agent])
        return [{"person": r["person_id"], "name": r["name"], "lines": r["n"], "last": stamp(r["said_at"])} for r in rows]

    def talk(self, agent: int, person: int | None, before: float | None, limit: int = 60) -> list[dict]:
        where, args = ["c.agent_id = %s"], [agent]
        if person is not None:
            where, args = [*where, "c.person_id = %s"], [*args, person]
        if before is not None:
            where, args = [*where, "c.said_at <= %s"], [*args, _time(before)]
        rows = self.db.rows("SELECT c.line_id, c.said_at, c.mine, c.channel, c.text, c.person_id, p.name FROM chat_line c JOIN person p USING (person_id) "
                            f"WHERE {' AND '.join(where)} ORDER BY c.said_at DESC, c.line_id DESC LIMIT %s", [*args, limit])
        return [{"id": r["line_id"], "at": stamp(r["said_at"]), "mine": bool(r["mine"]), "channel": r["channel"], "text": r["text"],
                 "person": r["person_id"], "name": r["name"]} for r in rows]

    # -- what happened -------------------------------------------------------------------------------------------------------

    def journal(self, characters: list[int], before: float | None, failed: bool, limit: int = 60) -> list[dict]:
        """Everything that is told of these characters, the latest first."""
        if not characters:
            return []
        where, args = f"e.character_id IN ({many(characters)})", list(characters)
        if failed:
            where += " AND e.status = 'failed'"
        if before is not None:
            where, args = where + " AND e.at <= %s", [*args, _time(before)]
        return [self._event(r) for r in self.db.rows(self._EVENT.format(where), [*args, limit])]

    _EVENT = ("SELECT e.event_id, e.at, e.character_id, e.kind, e.status, e.reason, e.seconds, e.level, e.data, p.name AS person, k.name AS clan FROM event e "
              "LEFT JOIN person p USING (person_id) LEFT JOIN known_clan k ON k.clan_id = e.clan_id WHERE {} ORDER BY e.at DESC, e.event_id DESC LIMIT %s")
    _MILESTONE = ("SELECT m.milestone_id, m.at, m.character_id, m.kind, m.value, m.data, p.name AS person, k.name AS clan FROM milestone m "
                  "LEFT JOIN person p USING (person_id) LEFT JOIN known_clan k ON k.clan_id = m.clan_id WHERE {} ORDER BY m.at DESC, m.milestone_id DESC LIMIT %s")

    def chronicle(self, kind: str, before: float | None, limit: int = 60) -> list[dict]:
        """The last things of a kind that happened to anybody. Each name is asked for by itself, so that its index gives the order."""
        until, out = _time(before) if before is not None else _utc(-1), []
        for one in ALL if kind not in KINDS else (kind,):
            for name in MILESTONES.get(one, ()):
                out += [self._milestone(r) for r in self.db.rows(self._MILESTONE.format("m.kind = %s AND m.at <= %s"), [name, until, limit])]
            for name in EVENTS.get(one, ()):
                out += [self._event(r) for r in self.db.rows(self._EVENT.format("e.kind = %s AND e.at <= %s"), [name, until, limit])]
            if one == "deal":
                out += [self._deal(r) for r in self.db.rows(
                    "SELECT d.deal_id, d.at, d.character_id, d.side, d.item_id, d.count, d.price, d.channel, d.town, p.name AS person FROM deal d "
                    "LEFT JOIN person p USING (person_id) WHERE d.at <= %s AND d.channel <> 'npc' ORDER BY d.deal_id DESC LIMIT %s", [until, limit])]
        return sorted(out, key=lambda r: r["at"], reverse=True)[:limit]

    @staticmethod
    def _event(r: dict) -> dict:
        return {"id": f"e{r['event_id']}", "at": stamp(r["at"]), "character": r["character_id"], "kind": r["kind"], "data": parse(r["data"]) or {},
                **{k: r[k] for k in ("status", "reason", "seconds", "person", "clan") if r[k] not in (None, "")}}

    @staticmethod
    def _milestone(r: dict) -> dict:
        return {"id": f"m{r['milestone_id']}", "at": stamp(r["at"]), "character": r["character_id"], "kind": r["kind"], "value": r["value"],
                "data": parse(r["data"]) or {}, **{k: r[k] for k in ("person", "clan") if r[k]}}

    @staticmethod
    def _deal(r: dict) -> dict:
        return {"id": f"d{r['deal_id']}", "at": stamp(r["at"]), "character": r["character_id"], "kind": "deal", "side": r["side"], "item_id": r["item_id"],
                "count": int(r["count"]), "price": None if r["price"] is None else int(r["price"]), "channel": r["channel"], "town": r["town"], "person": r["person"]}

    def places_of_death(self, hours: float, limit: int) -> list[dict]:
        rows = self.db.rows("SELECT at, character_id, value, data FROM milestone WHERE kind = 'death' AND at > %s ORDER BY at DESC LIMIT %s", [_utc(hours), limit])
        out = []
        for r in rows:
            data = parse(r["data"]) or {}
            place = data.get("place")
            if isinstance(place, list) and len(place) >= 2:
                out.append({"at": stamp(r["at"]), "x": int(place[0]), "y": int(place[1]), "level": r["value"], "by": data.get("by")})
        return out

    # -- what belongs to clans, things and bosses ------------------------------------------------------------------------------

    def of_clan(self, name: str, limit: int = 40) -> list[dict]:
        rows = self.db.rows("SELECT m.at, m.kind, c.name FROM milestone m JOIN known_clan k ON k.clan_id = m.clan_id JOIN game_character c USING (character_id) "
                            "WHERE k.name = %s AND m.kind IN ('clan_joined', 'clan_left') ORDER BY m.at DESC LIMIT %s", [name, limit])
        return [{**r, "at": stamp(r["at"])} for r in rows]

    def deals_of(self, item: int, days: float, limit: int = 2000) -> list[dict]:
        """The deals between players with a price, the latest first; ``name`` is whose line it is."""
        rows = self.db.rows("SELECT d.at, d.side, d.count, d.price, d.channel, d.town, c.name, p.name AS person FROM deal d JOIN game_character c USING (character_id) "
                            "LEFT JOIN person p USING (person_id) WHERE d.item_id = %s AND d.at > %s AND d.channel <> 'npc' AND d.price > 0 ORDER BY d.at DESC LIMIT %s",
                            [item, _utc(days * 24), limit])
        return [{**r, "at": stamp(r["at"]), "count": int(r["count"]), "price": int(r["price"])} for r in rows]

    def npc_deals(self, item: int, days: float) -> dict:
        """What agents bought of it from the shops of the game, and sold to them."""
        rows = self.db.rows("SELECT side, SUM(count) AS count, SUM(count * price) AS adena FROM deal WHERE item_id = %s AND at > %s AND channel = 'npc' GROUP BY side",
                            [item, _utc(days * 24)])
        return {r["side"]: {"count": int(r["count"]), "adena": int(r["adena"] or 0)} for r in rows}

    def raids(self, limit: int = 1000) -> list[dict]:
        rows = self.db.rows("SELECT m.at, m.value, c.name FROM milestone m JOIN game_character c USING (character_id) WHERE m.kind = 'raid' AND m.value IS NOT NULL "
                            "ORDER BY m.at DESC LIMIT %s", [limit])
        return [{"at": stamp(r["at"]), "boss": r["value"], "name": r["name"]} for r in rows]

    # -- who needs a look ----------------------------------------------------------------------------------------------------

    def many_deaths(self, hours: float, least: int) -> list[dict]:
        return self._times("SELECT character_id, COUNT(*) AS n, MAX(at) AS at FROM milestone WHERE kind = 'death' AND at > %s GROUP BY character_id "
                           "HAVING n >= %s ORDER BY n DESC, at DESC LIMIT 1000", [_utc(hours), least])

    def fallen(self, hours: float) -> list[dict]:
        """Who had sessions nobody ended: the process was gone without a word. It may run again by now."""
        return self._times("SELECT s.character_id, s.host, COUNT(*) AS n, MAX(COALESCE(s.ended_at, s.started_at)) AS at, "
                           "COALESCE(MAX(l.until_at) > UTC_TIMESTAMP(3), 0) AS runs "
                           "FROM play_session s JOIN game_character c USING (character_id) JOIN account a USING (account_id) "
                           "LEFT JOIN agent_lease l USING (agent_id) WHERE COALESCE(s.ended_at, s.started_at) > %s AND (s.end_reason = 'lost' OR "
                           "s.end_reason IS NULL AND COALESCE(l.until_at, '2000-01-01') < UTC_TIMESTAMP(3)) GROUP BY s.character_id, s.host "
                           "ORDER BY runs, at DESC LIMIT 500", [_utc(hours)])

    def began(self, characters: list[int]) -> dict[int, float]:
        """Character -> when its last session began."""
        rows = self.db.rows(f"SELECT character_id, MAX(started_at) AS at FROM play_session WHERE character_id IN ({many(characters)}) GROUP BY character_id",
                            characters) if characters else []
        return {r["character_id"]: stamp(r["at"]) for r in rows}

    def stops(self, hours: float) -> list[float]:
        """When sessions ended as they should, in order."""
        rows = self.db.rows("SELECT ended_at FROM play_session WHERE end_reason = 'stop' AND ended_at > %s ORDER BY ended_at", [_utc(hours)])
        return [stamp(r["ended_at"]) for r in rows]

    def failing(self, characters: list[int], hours: float, least: int) -> list[dict]:
        """Actions that failed again and again. An agent tells the same failure once in ten minutes, with how often it came meanwhile."""
        if not characters:
            return []
        return self._times("SELECT character_id, kind, reason, CAST(SUM(COALESCE(JSON_VALUE(data, '$.times'), 1)) AS SIGNED) AS n, MAX(at) AS at FROM event "
                           f"WHERE character_id IN ({many(characters)}) AND at > %s AND status = 'failed' GROUP BY character_id, kind, reason "
                           "HAVING n >= %s ORDER BY n DESC, at DESC LIMIT 100", [*characters, _utc(hours), least])

    def _times(self, sql: str, args: list) -> list[dict]:
        return [{**{k: v for k, v in r.items() if k != "character_id"}, "character": r["character_id"], "at": stamp(r["at"])} for r in self.db.rows(sql, args)]
