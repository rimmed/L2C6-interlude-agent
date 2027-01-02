"""The card of one character: put together from the live picture, the game's database and the agents' one.

Each part is asked for by itself: when one fails, the others are shown and ``missing`` says what is not there."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pymysql

from .db import DbAway
from .gamedb import ADENA
from .names import RACES, RANKS, SLOTS, UNITS, rank
from .world import STORES, World

#: ``relation`` of ``character_friends``
BLOCKED = 1
QUEST_NAME = re.compile(r"Q(\d{5})_")


class CharacterCard:
    def __init__(self, world: World):
        self.world, self.names = world, world.names

    def make(self, number: int) -> dict | None:
        w, missing = self.world, []
        live = (w.feed.live or {}).get(number)
        row = w.game.character(number)
        if row is None:
            return None

        def part(name: str, ask: Callable[[], Any], empty: Any) -> Any:
            try:
                return ask()
            except (DbAway, pymysql.err.MySQLError):
                missing.append(name)
                return empty

        now = part("live", lambda: w.detail(number), None) if live else None
        offline = None if now else part("store", lambda: w.game.store(number), None)
        things = part("items", lambda: [self._thing(i) for i in w.game.items(number)], [])
        if now:  # what it carries the server knows best; the warehouse is in the database alone
            things = [self._live_thing(i) for i in now["items"]] + [t for t in things if t["at"] not in ("INVENTORY", "PAPERDOLL")]
        extras = part("extras", lambda: w.game.extras(number), {})
        quests = part("quests", lambda: w.game.quests(number), {})
        skills = part("skills", lambda: w.game.skills(number), [])
        line = w.line(row, live, offline["type"] if offline else None)
        agent = w.roster().get(row["char_name"])
        player = part("agent", lambda: w.agents.agent(agent["agent_id"], agent["character"]), None) if agent else None
        people = part("names", lambda: w.game.names([n for n in (row["apprentice"], row["sponsor"]) if n]), {})
        bag = [t for t in things if t["at"] == "INVENTORY"]
        worn = {SLOTS.get(t["slot_no"], str(t["slot_no"])): t for t in things if t["at"] == "PAPERDOLL"}
        return {
            **line, "missing": missing, "live_age": w.age() if live else None,
            "about": self._about({**row, **({"exp": now["exp"], "sp": now["sp"]} if now else {}), "level": line["level"]}, extras), "state": self._state(row, live),
            "clan": self._clan(row, people), "worn": worn, "set": self.names.whole_set({t["item"] for t in worn.values()}),
            "adena": sum(t["count"] for t in bag if t["item"] == ADENA),
            "bag": [t for t in bag if t["item"] != ADENA and not t.get("quest")], "quest_bag": [t for t in bag if t.get("quest")],
            "warehouse": [t for t in things if t["at"] in ("WAREHOUSE", "FREIGHT")],
            "pet_bag": [t for t in things if t["at"].startswith("PET")],
            "quests": self._quests(quests, {t["item"]: t["count"] for t in bag}, player),
            "skills": [{**self.names.skill(s["skill_id"]), "level": s["skill_level"]} for s in skills if s["class_index"] == 0],
            "store_goods": self._live_store(now.get("store")) if now else self._store(offline) if offline else None, "now": self._now(now), **self._extras(extras),
            "player": self._player(agent, player),
            "history": part("history", lambda: w.agents.milestones(agent["character"]), []) if agent else [],
        }

    def _thing(self, i: dict) -> dict:
        augment = i["augAttributes"]
        return {**self.names.item(i["item_id"]), "object": i["object_id"], "count": int(i["count"]), "enchant": i["enchant_level"] or 0,
                "at": i["loc"], "slot_no": i["loc_data"], **({"augment": augment} if augment not in (None, -1) else {}),
                **({"mana": int(i["mana_left"])} if i["mana_left"] is not None and i["mana_left"] >= 0 else {})}

    def _live_thing(self, i: dict) -> dict:
        return {**self.names.item(i["item"]), "object": i["object"], "count": i["count"], "enchant": i["enchant"], "at": i["loc"], "slot_no": i["slot"],
                **{k: i[k] for k in ("augment", "mana") if k in i}}

    def _now(self, now: dict | None) -> dict | None:
        """What only the running server knows: stats, effects, party."""
        if not now:
            return None
        party = now.get("party")
        return {
            **{k: now.get(k) for k in ("load", "maxLoad", "slots", "charges", "stats", "target")},
            "effects": [{**self.names.skill(e["skill"]), **e} for e in now["effects"]],
            "party": party and {**party, "members": [{**m, "class": self.names.class_name(m["classId"])} for m in party["members"]]},
        }

    def _good(self, kind: str, number: int) -> dict:
        """What stands on the list of a store: a thing, a recipe or a buff."""
        if kind == "craft":
            return {**self.names.item(self.names.recipes.get(number, [0])[0]), "recipe": number}
        return self.names.skill(number) if kind == "buffs" else self.names.item(number)

    def _live_store(self, store: dict | None) -> dict | None:
        return store and {"kind": store["kind"], "title": store["title"], "since": None, "goods": [
            {**self._good(store["kind"], number), "enchant": enchant, "count": count, "price": price} for number, enchant, count, price in store["goods"]]}

    def _about(self, row: dict, extras: dict) -> dict:
        return {
            "account": row["account_name"], "race": RACES.get(row["race"], ""), "female": bool(row["sex"]),
            "tier": self.names.tier(row["classid"]), "base_class": self.names.class_name(row["base_class"]),
            "exp": row["exp"], "exp_share": self.names.level_share(row["level"], row["exp"]), "sp": row["sp"],
            "made": str(row["createDate"]), "hours": round((row["onlinetime"] or 0) / 3600, 1),
            "last": (row["lastAccess"] or 0) / 1000 or None, "gm": (row["accesslevel"] or 0) > 0, "banned": (row["accesslevel"] or 0) < 0,
            "noble": bool(row["nobless"]), "hero": bool((extras.get("hero") or {}).get("played")), "title_color": row["title_color"],
            "pvp": row["pvpkills"] or 0, "pk": row["pkkills"] or 0, "karma": row["karma"] or 0,
            "recommended": row["rec_have"], "recommends_left": row["rec_left"], "death_penalty": row["death_penalty_level"],
            "deleted_at": row["deletetime"] / 1000 if row["deletetime"] else None,
        }

    def _state(self, row: dict, live: dict | None) -> dict:
        """What the exporter says now; else what the server wrote down last, up to a quarter of an hour ago and more."""
        live = live or {}
        return {"cp": [live.get("cp", row["curCp"]), live.get("maxCp", row["maxCp"])], "heading": live.get("heading", row["heading"]),
                "target": live.get("targetId"), "pvp_flag": bool(live.get("pvpFlag")), "summon": live.get("summon")}

    def _clan(self, row: dict, people: dict[int, str]) -> dict | None:
        try:
            clan = self.world.clans().get(row["clanid"] or 0)
        except DbAway:
            clan = None
        if clan is None:
            return None
        leader, unit = clan["leader_id"] == row["charId"], row["subpledge"]
        leads = next((u["sub_pledge_id"] for u in clan["units"] if u["leader_id"] == row["charId"]), 0)
        title = next((u["name"] for u in clan["units"] if u["sub_pledge_id"] == unit), "")
        return {
            "id": clan["clan_id"], "name": clan["clan_name"], "level": clan["clan_level"], "crest": clan["crest_id"] or 0,
            "reputation": clan["reputation_score"], "members": clan["members"], "leader": leader, "unit": UNITS.get(unit, str(unit)),
            "unit_name": title, "leads": UNITS.get(leads) if leads else None, "grade": row["power_grade"],
            "rank": RANKS[rank(clan["clan_level"], leader, unit, leads)],
            "ally": {"id": clan["ally_id"], "name": clan["ally_name"]} if clan["ally_id"] else None,
            "sponsor": people.get(row["sponsor"]), "apprentice": people.get(row["apprentice"]),
        }

    def _quests(self, quests: dict[str, dict], bag: dict[int, int], player: dict | None) -> dict:
        active, done = [], []
        for key, said in quests.items():
            number = QUEST_NAME.match(key)
            if not number:
                continue  # a script that keeps its variables among the quests
            quest = int(number[1])
            known = self.names.quests.get(quest, {})
            head = {"quest": quest, "name": known.get("name") or key[7:]}
            if said.get("<state>") == "Completed":
                done.append(head)
            elif said.get("<state>") == "Started":
                step = int(said["cond"]) if said.get("cond", "").isdecimal() else 1
                title, text, needs = known.get("steps", {}).get(str(step), ["", "", []])
                active.append({**head, "step": step, "steps": len(known.get("steps", {})), "title": title, "text": text,
                               "needs": [{**self.names.item(i), "need": n, "have": bag.get(i, 0)} for i, n in needs]})
        seen = {q["quest"] for q in done}
        for quest in (player or {}).get("done_quests", []):  # the server forgets a quest that may be repeated
            if quest not in seen:
                done.append({"quest": quest, "name": self.names.quests.get(quest, {}).get("name", str(quest))})
        return {"active": active, "done": done}

    def _store(self, store: dict) -> dict:
        kind, goods = STORES.get(store["type"], str(store["type"])), []
        for g in store["goods"]:
            # what is sold is named by the thing, what is bought by its kind
            number = g["item_id"] if kind == "sell" and g["item_id"] else g["item"]
            thing = {**self._good(kind, number), "enchant": g["enchant_level"] or 0}
            goods.append({**thing, "count": int(g["count"]), "price": int(g["price"])})
        return {"kind": kind, "title": store["title"] or "", "since": store["time"] / 1000 if store["time"] else None, "goods": goods}

    def _extras(self, e: dict) -> dict:
        friends = e.get("friends", [])
        return {
            "subclasses": [{**s, "class": self.names.class_name(s["class_id"])} for s in e.get("subclasses", [])],
            "dyes": [{**self.names.item(d["item"]), "stats": d["stats"]} for h in e.get("dyes", []) if (d := self.names.dyes.get(h["symbol_id"]))],
            "recipes": [{**self.names.item(r[0]), "recipe": b["id"], "craft_level": r[1], "dwarven": bool(b["type"])}
                        for b in e.get("recipes", []) if (r := self.names.recipes.get(int(b["id"])))],
            "friends": [{"id": f["id"], "name": f["name"], "online": bool(f["online"])} for f in friends if f["relation"] != BLOCKED],
            "blocked": [{"id": f["id"], "name": f["name"]} for f in friends if f["relation"] == BLOCKED],
            "signs": e.get("signs") and {k: int(v) if k not in ("cabal",) else v for k, v in e["signs"].items()},
            "raid_points": sum(r["points"] for r in e.get("raids", [])),
            "noble": e.get("noble") and {k: int(v) for k, v in e["noble"].items()},
            "pets": [{**p, **{"item": self.names.item(p["item_id"])}} for p in e.get("pets", [])],
        }

    def _player(self, agent: dict | None, player: dict | None) -> dict | None:
        if agent is None:
            return None
        return {"agent": agent["agent"], "agent_id": agent["agent_id"], "main": agent["main"], "kind": agent["kind"], "runs": agent["runs"], "area": agent["area"],
                "step": agent["step"], "result": agent["result"], "seen": agent["seen"],
                **({k: v for k, v in player.items() if k not in ("done_quests", "others")} if player else {}),
                "others": [{**o, "class": self.names.class_name(o["class_id"])} for o in (player or {}).get("others", [])]}
