"""One game server as the site knows it: its live picture, its database and, where they play on it, the agents."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from .agentdb import AgentDb
from .config import ServerConfig
from .db import Cache, DbAway
from .feed import ServerFeed
from .gamedb import GameDb
from .names import Names

#: how long an answer of a database serves all who ask
ONLINE_S, AGENTS_S, CLANS_S, STORES_S, DETAIL_S = 15.0, 15.0, 60.0, 20.0, 2.0
#: private stores by the number the server gives them (``PrivateStoreType``)
STORES = {1: "sell", 3: "buy", 5: "craft", 8: "sell", 9: "buffs"}
DONE_STEPS = ("offline_shop", "finished")


@dataclass
class World:
    config: ServerConfig
    names: Names
    feed: ServerFeed
    game: GameDb
    agents: AgentDb | None = None
    cache: Cache = field(default_factory=Cache)

    def __post_init__(self):
        self._rl = re.compile(self.config.rl_accounts) if self.config.rl_accounts else None

    # -- what many pages ask, kept for some seconds -----------------------------------------------------------------------

    def roster(self) -> dict[str, dict]:
        """The agents' characters by name; empty while their database is away."""
        def ask():
            try:
                return self.agents.roster() if self.agents else {}
            except DbAway:
                return {}
        return self.cache.get("roster", AGENTS_S, ask)

    def clans(self) -> dict[int, dict]:
        return self.cache.get("clans", CLANS_S, self.game.clans)

    def _in_db(self) -> list[dict]:
        return self.cache.get("online", ONLINE_S, self.game.online)

    def _unmarked(self, ids: frozenset[int]) -> dict[int, dict]:
        """Who is there though the database says offline: the stores the server brings back when it starts."""
        rows = self.cache.get("unmarked", ONLINE_S, lambda: self.game.heads(sorted(ids)))
        return {i: rows[i] for i in ids & rows.keys()}

    def _stores(self) -> dict[int, int]:
        return self.cache.get("stores", STORES_S, self.game.offline_stores)

    def detail(self, number: int) -> dict | None:
        return self.cache.get(("detail", number), DETAIL_S, lambda: self.feed.detail(number))

    # -- who is there ------------------------------------------------------------------------------------------------------

    def online(self) -> list[dict]:
        """A line for everybody online. The exporter says who is there, if it lives; clan and title come from the database."""
        live = self.feed.live
        try:
            known = {r["charId"]: r for r in self._in_db()}
            known |= self._unmarked(frozenset((live or {}).keys() - known.keys()))
            stores = self._stores()
        except DbAway:
            if live is None:
                raise
            known, stores = {}, {}
        ids = known if live is None else live
        return [self.line(known.get(i), (live or {}).get(i), stores.get(i)) for i in ids]

    def line(self, row: dict | None, live: dict | None = None, offline_store: int | None = None) -> dict:
        """A character in a list. ``row``: of the database, ``live``: of the exporter; one of them may be missing."""
        row, live = row or {}, live or {}
        name = live.get("name") or row.get("char_name") or "?"
        agent = self.roster().get(name)
        x, y, z = (live.get(k, row.get(k)) or 0 for k in "xyz")
        if not live and agent and agent["runs"] and agent["at"][0] is not None:  # it says every minute where it is, the server writes it down every quarter of an hour
            x, y, z = (v or 0 for v in agent["at"])
        clan = self._clan_of(live.get("clanId", row.get("clanid")))
        store = live.get("store") or (STORES.get(offline_store) if offline_store is not None else None)
        online = bool(live) or bool(row.get("online"))
        offline_shop = online and bool(live.get("offline", offline_store is not None and not (agent and agent["runs"])))
        step = agent["step"] if agent and agent["step"] else None
        return {
            "id": live.get("objectId") or row.get("charId"), "server": self.config.id, "name": name,
            "group": self._group(row, live, agent), "agent": agent["agent"] if agent else None,
            "level": live.get("level", row.get("level")), "class_id": live.get("classId", row.get("classid")),
            "class": self.names.class_name(live.get("classId", row.get("classid"))),
            "title": live.get("title", row.get("title")) or "",
            "clan": clan and {"id": clan["clan_id"], "name": clan["clan_name"], "crest": clan["crest_id"] or 0},
            "x": x, "y": y, "z": z, "place": self.names.place(x, y, z) if x or y else None,
            "hp": [live.get("hp", row.get("curHp")), live.get("maxHp", row.get("maxHp"))],
            "mp": [live.get("mp", row.get("curMp")), live.get("maxMp", row.get("maxMp"))],
            "online": online, "live": bool(live), "dead": bool(live.get("dead")), "fights": bool(live.get("inCombat")),
            "sits": bool(live.get("sitting")), "karma": live.get("karma", row.get("karma")) or 0,
            "party": live.get("partyId"), "store": store, "offline_shop": offline_shop,
            "step": step, "last": (row.get("lastAccess") or 0) / 1000 or None,
        }

    def _clan_of(self, number: int | None) -> dict | None:
        if not number:
            return None
        try:
            return self.clans().get(number)
        except DbAway:
            return None

    def _group(self, row: dict, live: dict, agent: dict | None) -> str:
        """``agent``, ``rl`` or ``player``. The server knows who came through the agents' port, the database who is an agent's."""
        if agent or live.get("group") == "agent":
            return "agent"
        if live.get("group") == "rl" or (self._rl and self._rl.fullmatch(row.get("account_name") or "")):
            return "rl"
        return "player"

    def counts(self) -> dict[str, int]:
        out = {"online": 0, "agent": 0, "player": 0, "rl": 0, "offline_shop": 0}
        for line in self.online():
            out["online"] += 1
            out["offline_shop" if line["offline_shop"] else line["group"]] += 1
        return out

    def age(self) -> float | None:
        """How old the live picture is."""
        return round(time.time() - self.feed.picture.received, 1) if self.feed.picture.received else None
