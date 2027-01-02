"""The market: what stands on the lists of all open stores, and what one kind of thing is worth and who has it."""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from .clans import head
from .db import DbAway
from .playerdb import PlayerDb
from .realmdb import RealmDb
from .world import STORES, World

MARKET_S, STORE_S, OWNERS_S, QUEST_S = 5.0, 45.0, 30.0, 60.0
#: an open store of somebody who is there is known to the running server alone; not more of them are asked for at once
MOST_ASKED = 200
PAGE, DEAL_DAYS, SAME_DEAL_S = 100, 14, 120
ORDER = {"thing": lambda o: o["name"].lower(), "price": lambda o: o["price"], "count": lambda o: o["count"], "who": lambda o: o["who"]["name"].lower(),
         "place": lambda o: (o["place"] or {}).get("name", "")}


def one_side(deals: list[dict]) -> list[dict]:
    """When both are agents, both write the deal down; told is the seller's line. ``deals``: with ``name``, whose line it is."""
    sold: dict[tuple, list[float]] = defaultdict(list)
    for d in deals:
        if d["side"] == "sold":
            sold[d["name"], d["person"], d["count"], d["price"]].append(d["at"])
    return [d for d in deals if d["side"] == "sold"
            or not any(abs(at - d["at"]) <= SAME_DEAL_S for at in sold.get((d["person"], d["name"], d["count"], d["price"]), ()))]


class Market:
    def __init__(self, world: World, players: PlayerDb | None = None):
        self.world, self.names, self.db, self.players = world, world.names, RealmDb(world.game.db), players

    def offers(self) -> dict:
        return self.world.cache.get("market", MARKET_S, self._offers)

    def _offers(self) -> dict:
        listed: dict[int, list[dict]] = defaultdict(list)
        for r in self.db.offers():
            listed[r["charId"]].append(r)
        rows, silent, asked, stores = [], 0, 0, 0
        for line in self.world.online():
            if not line["store"]:
                continue
            stores += 1
            who = {"who": head(line), "place": line["place"]}
            if line["offline_shop"] and line["id"] in listed:
                for r in listed[line["id"]]:
                    kind = STORES.get(r["type"], "sell")
                    number = r["item_id"] if kind == "sell" else r["item"]
                    if number:
                        rows.append({**self.names.good(kind, number), **who, "kind": kind, "count": int(r["count"]), "price": int(r["price"]),
                                     "enchant": r["enchant_level"] or 0, "title": r["title"] or "", "since": r["time"] / 1000 or None})
                continue
            asked += 1
            store = self._ask(line["id"]) if asked <= MOST_ASKED else None
            if store is None:
                silent += 1
                continue
            rows += [{**self.names.good(store["kind"], number), **who, "kind": store["kind"], "count": count, "price": price, "enchant": enchant,
                      "title": store["title"] or "", "since": None} for number, enchant, count, price in store["goods"]]
        return {"rows": rows, "stores": stores, "silent": silent}

    def _ask(self, number: int) -> dict | None:
        """Nobody waits for it: until the server has told, the store counts as silent."""
        return self.world.cache.soon(("store", number), STORE_S, lambda: (self.world.detail(number) or {}).get("store"))

    def page(self, text: str = "", kind: str = "", town: str = "", order: str = "thing", down: bool = False, number: int = 1) -> dict:
        now, text = self.offers(), text.strip().lower()
        found = [o for o in now["rows"] if (not kind or o["kind"] == kind) and (not town or (o["place"] or {}).get("town") == town) and (
            not text or text in o["name"].lower() or text in o["who"]["name"].lower() or text in o["title"].lower() or text == str(o.get("item")))]
        found.sort(key=lambda o: (o["name"].lower(), o["price"]))
        found.sort(key=ORDER.get(order, ORDER["thing"]), reverse=down)
        return {"total": len(found), "all": len(now["rows"]), "stores": now["stores"], "silent": now["silent"], "page": number, "pages": max(1, -(-len(found) // PAGE)),
                "towns": sorted({o["place"]["town"] for o in now["rows"] if o["place"]}), "rows": found[(number - 1) * PAGE:number * PAGE]}

    # -- one kind of thing -------------------------------------------------------------------------------------------------------

    def item(self, number: int) -> dict | None:
        if number not in self.names.items:
            return None
        offers = sorted((o for o in self.offers()["rows"] if o.get("item") == number), key=lambda o: o["price"])
        deals = self._deals(number)
        return {**self.names.item(number), "server": self.world.config.id, "sell": [o for o in offers if o["kind"] == "sell"],
                "buy": [o for o in offers if o["kind"] == "buy"][::-1], "craft": [o for o in offers if o["kind"] == "craft"],
                **self.world.cache.get(("owners", number), OWNERS_S, lambda: self._owners(number)), "days": self._days(deals),
                "deals": deals[:300], "npc": self._npc(number)}

    def _owners(self, number: int) -> dict:
        rows, amount = self.db.owners(number), self.db.amount(number)
        people, clans, live = self.world.game.heads([r["owner_id"] for r in rows]), self.world.clans(), self.world.feed.live or {}
        out = []
        for r in rows:
            have, clan = {"count": int(r["count"]), "enchant": r["enchant"] or 0}, clans.get(r["owner_id"])
            if r["owner_id"] in people:
                out.append({**have, "who": head(self.world.line(people[r["owner_id"]], live.get(r["owner_id"])))})
            elif clan:
                out.append({**have, "clan": {"id": clan["clan_id"], "name": clan["clan_name"], "crest": clan["crest_id"] or 0}})
        return {"owners": out, "holders": amount["owners"], "amount": int(amount["count"])}

    def _deals(self, number: int) -> list[dict]:
        """What agents paid and took for one of them, the latest first. Exchanges have no price."""
        try:
            return one_side(self.players.deals_of(number, DEAL_DAYS)) if self.players else []
        except DbAway:
            return []

    def _npc(self, number: int) -> dict | None:
        try:
            return self.players.npc_deals(number, DEAL_DAYS) if self.players else None
        except DbAway:
            return None

    @staticmethod
    def _days(deals: list[dict]) -> list[dict]:
        days: dict[int, list[dict]] = defaultdict(list)
        for d in deals:
            days[int(d["at"] // 86400)].append(d)
        return [{"day": n * 86400, "deals": len(ds), "count": sum(d["count"] for d in ds), "low": min(d["price"] for d in ds),
                 "middle": median(d["price"] for d in ds), "high": max(d["price"] for d in ds)} for n, ds in sorted(days.items(), reverse=True)]

    # -- one quest ---------------------------------------------------------------------------------------------------------------

    def quest(self, number: int) -> dict | None:
        """Who is on it and at which step, and how many have done it."""
        known = self.names.quests.get(number)
        if known is None:
            return None
        steps = known["steps"]
        found = self.world.cache.get(("quest", number), QUEST_S, lambda: self.db.on_quest(number))
        at = {c: int(v.get("cond") or 1) if (v.get("cond") or "1").isdecimal() else 1 for c, v in found.items() if v.get("<state>") == "Started"}
        live, heads = self.world.feed.live or {}, self.world.game.heads(list(at)[:500])
        rows = []
        for n, row in heads.items():
            line = self.world.line(row, live.get(n))
            rows.append({**head(line), "place": line["place"], "step": at[n], "title": (steps.get(str(at[n])) or [""])[0]})
        rows.sort(key=lambda r: (not r["online"], -r["step"], r["name"]))
        return {"quest": number, "name": known["name"], "server": self.world.config.id, "active": len(at), "rows": rows,
                "done": sum(v.get("<state>") == "Completed" for v in found.values()),
                "steps": [{"step": int(s), "title": t[0], "text": t[1], "people": sum(v == int(s) for v in at.values())} for s, t in sorted(steps.items(), key=lambda p: int(p[0]))]}
