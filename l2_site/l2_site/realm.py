"""The world around the players: bosses, Seven Signs, castles and sieges, clan halls, the Olympiad, cursed weapons."""

from __future__ import annotations

import time

from .clans import Clans
from .db import DbAway
from .playerdb import PlayerDb
from .realmdb import RealmDb
from .world import World

REALM_S = 20.0
#: ``status`` of ``grandboss_data``: these four know only alive and dead; the others wait for who comes, fight, and then are dead
SIMPLE = {29001, 29006, 29014, 29022}
FAR = {1: "waits", 2: "fights", 3: "dead"}
DR_CHAOS = 25512
SEALS = ("avarice", "gnosis", "strife")
CABALS = {0: None, 1: "dusk", 2: "dawn"}
#: ``type`` of ``siege_clans``
SIDES = {-1: "owner", 0: "defender", 1: "attacker", 2: "waiting"}
#: agents who report the same boss within this time won together
SAME_FIGHT_S = 1800


class Realm:
    def __init__(self, world: World, players: PlayerDb | None = None):
        self.world, self.names, self.db, self.players = world, world.names, RealmDb(world.game.db), players
        self.clans = Clans(world, players)

    def now(self) -> dict:
        return self.world.cache.get("realm", REALM_S, lambda: {
            "bosses": self._bosses(), "signs": self._signs(), "castles": self._castles(), "halls": self._halls(), "olympiad": self._olympiad(),
            "cursed": self._cursed()})

    # -- bosses ----------------------------------------------------------------------------------------------------------------

    def _bosses(self) -> list[dict]:
        now, won = time.time(), self._won()
        rows = [self._boss(b, "dead" if b["respawn_time"] / 1000 > now else "alive", False, won) for b in self.db.raids()]
        for b in self.db.grand():
            simple = b["boss_id"] in SIMPLE
            state = ("dead" if b["status"] == 1 else "alive") if simple else "dead" if b["boss_id"] == DR_CHAOS and b["status"] == 2 else FAR.get(b["status"], "alive")
            rows.append(self._boss(b, state, True, won))
        return sorted(rows, key=lambda b: (b["level"] or 0, b["name"]))

    def _boss(self, b: dict, state: str, grand: bool, won: dict[int, dict]) -> dict:
        name, level = self.names.bosses.get(b["boss_id"], (f"Бос {b['boss_id']}", None))
        return {"id": b["boss_id"], "name": name, "level": level, "grand": grand, "state": state, "back": b["respawn_time"] / 1000 if state == "dead" and b["respawn_time"] else None,
                "x": b["x"], "y": b["y"], "place": self.names.place(b["x"], b["y"], b["z"]) if b["x"] or b["y"] else None, "won": won.get(b["boss_id"])}

    def _won(self) -> dict[int, dict]:
        """Boss -> when agents beat it last, and who they were."""
        out: dict[int, dict] = {}
        try:
            told = self.players.raids() if self.players else []
        except DbAway:
            return out
        for r in told:
            last = out.setdefault(r["boss"], {"at": r["at"], "who": []})
            if last["at"] - r["at"] < SAME_FIGHT_S and r["name"] not in last["who"]:
                last["who"].append(r["name"])
        return out

    # -- Seven Signs -------------------------------------------------------------------------------------------------------------

    def _signs(self) -> dict | None:
        s = self.db.signs()
        if s is None:
            return None
        people = {(r["cabal"], r["seal"]): r["people"] for r in self.db.sides()}
        stones = {c: int(s[f"{c}_stone_score"]) for c in ("dawn", "dusk")}
        both = sum(stones.values()) or 1
        sides = {c: {"score": round(stones[c] / both * 500) + s[f"{c}_festival_score"], "stones": stones[c], "festival": s[f"{c}_festival_score"],
                     "people": sum(n for (cabal, _), n in people.items() if cabal == c)} for c in stones}
        return {"cycle": s["current_cycle"], "period": s["active_period"], "winner": CABALS.get(s["previous_winner"]), "sides": sides,
                "seals": [{"seal": n, "owner": CABALS.get(s[f"{k}_owner"]), **{c: {"votes": s[f"{k}_{c}_score"], "people": people.get((c, n), 0)} for c in stones}}
                          for n, k in enumerate(SEALS, 1)],
                "festivals": [{"festival": f["festivalId"], "cabal": f["cabal"], "score": f["score"], "members": [m for m in (f["members"] or "").split(",") if m]}
                              for f in self.db.festivals(s["festival_cycle"]) if f["score"]]}

    # -- land --------------------------------------------------------------------------------------------------------------------

    def _castles(self) -> list[dict]:
        owners = {c["hasCastle"]: n for n, c in self.world.clans().items() if c["hasCastle"]}
        sides: dict[int, list[dict]] = {}
        for s in self.db.sieges():
            sides.setdefault(s["castle_id"], []).append({**self.clans.brief(s["clan_id"]), "side": SIDES.get(s["type"], "waiting")})
        return [{"id": c["id"], "name": c["name"], "tax": c["taxPercent"], "treasury": int(c["treasury"]), "siege": c["siegeDate"] / 1000 or None,
                 "owner": self.clans.brief(owners[c["id"]]) if c["id"] in owners else None, "clans": sides.get(c["id"], [])} for c in self.db.castles()]

    def _halls(self) -> list[dict]:
        sale = {a["itemId"]: a for a in self.db.auctions()}
        return [{"id": h["id"], "name": h["name"], "town": h["location"], "lease": h["lease"], "owner": self.clans.brief(h["ownerId"]) if h["ownerId"] else None,
                 "paid": h["paidUntil"] / 1000 or None, "auction": self._auction(sale[h["id"]]) if h["id"] in sale else None} for h in self.db.halls()]

    @staticmethod
    def _auction(a: dict) -> dict:
        return {"start": int(a["startingBid"]), "best": int(a["best"] or 0), "bids": a["bids"] or 0, "until": a["endDate"] / 1000 or None}

    # -- the Olympiad and cursed weapons ------------------------------------------------------------------------------------------

    def _olympiad(self) -> dict:
        head, nobles, heroes, fights = self.db.olympiad(), self.db.nobles(), self.db.heroes(), self.db.fights()
        people = self.world.game.names(list({n for r in (*nobles, *heroes) for n in [r["charId"]]} | {n for f in fights for n in (f["charOneId"], f["charTwoId"])}))

        def who(number: int) -> dict:
            return {"id": number, "name": people.get(number, "?")}
        return {
            "cycle": head and head["current_cycle"], "validation": bool(head and head["period"]),
            "until": head and ((head["validation_end"] if head["period"] else head["olympiad_end"]) / 1000 or None),
            "heroes": [{**who(h["charId"]), "class": self.names.class_name(int(h["class_id"])), "times": int(h["count"])} for h in heroes],
            "nobles": [{**who(n["charId"]), "class": self.names.class_name(int(n["class_id"])), "points": int(n["olympiad_points"]),
                        "done": int(n["competitions_done"]), "won": int(n["competitions_won"]), "lost": int(n["competitions_lost"])} for n in nobles],
            "fights": [{"at": f["start"] / 1000, "one": who(f["charOneId"]), "two": who(f["charTwoId"]), "winner": f["winner"], "seconds": f["time"] / 1000} for f in fights]}

    def _cursed(self) -> list[dict]:
        rows = self.db.cursed()
        people = self.world.game.names([r["charId"] for r in rows if r["charId"]])
        return [{**self.names.item(r["itemId"]), "who": {"id": r["charId"], "name": people.get(r["charId"], "?")} if r["charId"] else None,
                 "kills": r["nbKills"], "until": r["endTime"] / 1000 or None} for r in rows]
