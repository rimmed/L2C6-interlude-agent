"""Clans and parties: who belongs together."""

from __future__ import annotations

from collections import defaultdict

from .db import DbAway
from .names import RANKS, UNITS, rank
from .playerdb import PlayerDb
from .realmdb import RealmDb
from .world import CLANS_S, World

#: the way the loot is shared is asked from the running server, one party at a time: seldom, and not for more than so many
LOOT_S, MOST_PARTIES = 120.0, 100


def head(line: dict) -> dict:
    """What is enough to name a character in somebody else's list."""
    return {k: line[k] for k in ("id", "name", "group", "agent", "level", "class", "online")}


class Clans:
    def __init__(self, world: World, players: PlayerDb | None = None):
        self.world, self.names, self.db, self.players = world, world.names, RealmDb(world.game.db), players

    def _asked(self, key: str, make):
        return self.world.cache.get(("clans", key), CLANS_S, make)

    def brief(self, number: int) -> dict:
        c = self.world.clans().get(number)
        return {"id": number, "name": c["clan_name"] if c else f"Клан {number}", "crest": (c["crest_id"] or 0) if c else 0}

    def _land(self) -> tuple[dict[int, str], dict[int, dict]]:
        castles = {c["id"]: c["name"] for c in self._asked("castles", self.db.castles)}
        halls = {h["ownerId"]: h for h in self._asked("halls", self.db.halls) if h["ownerId"]}
        return castles, halls

    def list(self) -> list[dict]:
        online, agents = defaultdict(int), defaultdict(int)
        for r in self.world.online():
            if r["clan"] and not r["offline_shop"]:
                online[r["clan"]["id"]] += 1
                agents[r["clan"]["id"]] += r["group"] == "agent"
        levels, (castles, halls) = self._asked("levels", self.db.levels), self._land()
        leaders = self._asked("leaders", lambda: self.world.game.names([c["leader_id"] for c in self.world.clans().values()]))
        at_war = {c for pair in self._asked("wars", self.db.wars) for c in pair}
        rows = [{**self.brief(n), "level": c["clan_level"] or 0, "reputation": c["reputation_score"], "members": c["members"] or 0,
                 "online": online[n], "agents": agents[n], "average": round(levels[n], 1) if n in levels else None,
                 "leader": {"id": c["leader_id"], "name": leaders.get(c["leader_id"], "?")}, "ally": c["ally_name"] if c["ally_id"] else None,
                 "castle": castles.get(c["hasCastle"]), "hall": halls[n]["name"] if n in halls else None, "war": n in at_war}
                for n, c in self.world.clans().items()]
        return sorted(rows, key=lambda r: (-r["level"], -(r["reputation"] or 0), -r["members"], r["name"] or ""))

    def page(self, number: int) -> dict | None:
        c = self.world.clans().get(number)
        if c is None:
            return None
        castles, halls = self._land()
        wars = self._asked("wars", self.db.wars)
        ours, theirs = {b for a, b in wars if a == number}, {a for a, b in wars if b == number}
        hall, things = halls.get(number), self.db.warehouse(number)
        allies = [n for n, o in self.world.clans().items() if c["ally_id"] and o["ally_id"] == c["ally_id"] and n != number]
        return {
            **self.brief(number), "server": self.world.config.id, "level": c["clan_level"] or 0, "reputation": c["reputation_score"],
            "castle": castles.get(c["hasCastle"]), "hall": hall and {"name": hall["name"], "town": hall["location"], "paid": hall["paidUntil"] / 1000 or None},
            "ally": {"name": c["ally_name"], "leads": c["ally_id"] == number, "clans": [self.brief(n) for n in allies]} if c["ally_id"] else None,
            "wars": [{**self.brief(n), "ours": n in ours, "theirs": n in theirs} for n in sorted(ours | theirs)],
            "skills": [{**self.names.skill(s["skill_id"]), "level": s["level"]} for s in self.db.skills(number)],
            "warehouse": [{**self.names.item(t["item_id"]), "object": t["object_id"], "count": int(t["count"]), "enchant": t["enchant_level"] or 0} for t in things],
            "units": self._units(c), "history": self._history(c["clan_name"]),
        }

    def _units(self, c: dict) -> list[dict]:
        """The members by unit, the main one first; in each who leads it, then who is there, then by level."""
        live, units = self.world.feed.live or {}, {0: {"name": "", "leader_id": c["leader_id"]}, **{u["sub_pledge_id"]: u for u in c["units"]}}
        leads = {u["leader_id"]: n for n, u in units.items() if n and u["leader_id"]}
        out = {n: {"unit": UNITS.get(n, str(n)), "name": u["name"] or "", "members": []} for n, u in sorted(units.items(), key=lambda p: (p[0] < 0, p[0]))}
        for row in self.db.members(c["clan_id"]):
            line, unit, leader = self.world.line(row, live.get(row["charId"])), row["subpledge"] or 0, row["charId"] == c["leader_id"]
            out.setdefault(unit, {"unit": UNITS.get(unit, str(unit)), "name": "", "members": []})["members"].append({
                **head(line), "place": line["place"] if line["online"] else None, "last": line["last"], "step": line["step"] if line["online"] else None,
                "store": line["store"], "offline_shop": line["offline_shop"], "leader": leader, "leads": UNITS.get(leads.get(row["charId"], 0)) if row["charId"] in leads else None,
                "rank": RANKS[rank(c["clan_level"] or 0, leader, unit, leads.get(row["charId"], 0))]})
        for u in out.values():
            u["members"].sort(key=lambda m: (not m["leader"], not m["leads"], not m["online"], -(m["level"] or 0), m["name"]))
        return [u for u in out.values() if u["members"] or u["name"]]

    def _history(self, name: str) -> list[dict]:
        """Who of the agents came and went."""
        try:
            return self.players.of_clan(name) if self.players else []
        except DbAway:
            return []


class Parties:
    def __init__(self, world: World):
        self.world = world

    def now(self) -> dict:
        """Parties are never in the database: without the live picture nothing is known of them."""
        groups: dict[int, list[dict]] = defaultdict(list)
        lines = self.world.online() if self.world.feed.live is not None else []
        for r in lines:
            if r["party"]:
                groups[r["party"]].append(r)
        rows = [self._party(leader, members) for leader, members in groups.items()]
        rows.sort(key=lambda p: (-len(p["members"]), p["id"]))
        for p in rows[:MOST_PARTIES]:
            p["loot"] = self._loot(p["id"])
        return {"known": self.world.feed.live is not None, "rows": rows, "alone": sum(not r["party"] and not r["offline_shop"] for r in lines)}

    def _party(self, leader: int, members: list[dict]) -> dict:
        members.sort(key=lambda m: (m["id"] != leader, -(m["level"] or 0)))
        levels = [m["level"] or 0 for m in members]
        first = members[0]
        far = max(abs(m["x"] - first["x"]) + abs(m["y"] - first["y"]) for m in members)
        return {"id": leader, "place": first["place"], "levels": [min(levels), max(levels)], "spread": far, "loot": None, "members": [
            {**head(m), "hp": m["hp"], "mp": m["mp"], "dead": m["dead"], "fights": m["fights"], "sits": m["sits"], "leader": m["id"] == leader,
             "place": m["place"], "step": m["step"]} for m in members]}

    def _loot(self, leader: int) -> str | None:
        """A request for each party takes seconds in all, so nobody waits for it: the next look at the page has it."""
        return self.world.cache.soon(("loot", leader), LOOT_S, lambda: ((self.world.detail(leader) or {}).get("party") or {}).get("loot"))
