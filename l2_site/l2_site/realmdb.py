"""The questions about what belongs to nobody alone: clans, stores, castles, bosses, Seven Signs, the Olympiad. All from the game's database."""

from __future__ import annotations

from .db import ReadDb
from .gamedb import HEAD


class RealmDb:
    def __init__(self, db: ReadDb):
        self.db = db

    # -- clans ---------------------------------------------------------------------------------------------------------------

    def members(self, clan: int) -> list[dict]:
        return self.db.rows(f"SELECT {HEAD}, subpledge, power_grade FROM characters WHERE clanid = %s", [clan])

    def levels(self) -> dict[int, float]:
        return {r["clanid"]: float(r["level"]) for r in self.db.rows("SELECT clanid, AVG(level) AS level FROM characters WHERE clanid > 0 GROUP BY clanid")}

    def wars(self) -> list[tuple[int, int]]:
        """Who declared war on whom."""
        return [(int(r["clan1"]), int(r["clan2"])) for r in self.db.rows("SELECT clan1, clan2 FROM clan_wars")]

    def skills(self, clan: int) -> list[dict]:
        return self.db.rows("SELECT skill_id, MAX(skill_level) AS level FROM clan_skills WHERE clan_id = %s GROUP BY skill_id ORDER BY skill_id", [clan])

    def warehouse(self, clan: int) -> list[dict]:
        return self.db.rows("SELECT object_id, item_id, count, enchant_level FROM items WHERE owner_id = %s AND loc = 'CLANWH' ORDER BY item_id", [clan])

    # -- land ------------------------------------------------------------------------------------------------------------------

    def castles(self) -> list[dict]:
        return self.db.rows("SELECT id, name, taxPercent, treasury, siegeDate FROM castle ORDER BY id")

    def sieges(self) -> list[dict]:
        return self.db.rows("SELECT castle_id, clan_id, type FROM siege_clans")

    def halls(self) -> list[dict]:
        return self.db.rows("SELECT id, name, ownerId, lease, location, paidUntil, Grade AS grade FROM clanhall ORDER BY location, id")

    def auctions(self) -> list[dict]:
        """The halls under the hammer. ``clan_data.auction_bid_at`` names a clan's auction, so the bids are counted by the auction."""
        return self.db.rows("SELECT a.id, a.itemId, a.itemName, a.startingBid, a.currentBid, a.endDate, b.bids, b.best FROM auction a LEFT JOIN "
                            "(SELECT auctionId, COUNT(*) AS bids, MAX(maxBid) AS best FROM auction_bid GROUP BY auctionId) b ON b.auctionId = a.id "
                            "WHERE a.itemType = 'ClanHall'")

    # -- bosses ----------------------------------------------------------------------------------------------------------------

    def raids(self) -> list[dict]:
        return self.db.rows("SELECT boss_id, loc_x AS x, loc_y AS y, loc_z AS z, respawn_time, currentHp AS hp FROM raidboss_spawnlist")

    def grand(self) -> list[dict]:
        return self.db.rows("SELECT boss_id, loc_x AS x, loc_y AS y, loc_z AS z, respawn_time, currentHP AS hp, status FROM grandboss_data")

    def cursed(self) -> list[dict]:
        return self.db.rows("SELECT itemId, charId, playerKarma, nbKills, endTime FROM cursed_weapons")

    # -- Seven Signs and the Olympiad --------------------------------------------------------------------------------------------

    def signs(self) -> dict | None:
        return self.db.row("SELECT * FROM seven_signs_status WHERE id = 0")

    def sides(self) -> list[dict]:
        return self.db.rows("SELECT cabal, seal, COUNT(*) AS people FROM seven_signs WHERE cabal IN ('dawn', 'dusk') GROUP BY cabal, seal")

    def festivals(self, cycle: int) -> list[dict]:
        return self.db.rows("SELECT festivalId, cabal, score, members FROM seven_signs_festival WHERE cycle = %s ORDER BY festivalId, cabal", [cycle])

    def olympiad(self) -> dict | None:
        return self.db.row("SELECT current_cycle, period, olympiad_end, validation_end FROM olympiad_data WHERE id = 0")

    def nobles(self, limit: int = 100) -> list[dict]:
        return self.db.rows("SELECT charId, class_id, olympiad_points, competitions_done, competitions_won, competitions_lost FROM olympiad_nobles "
                            "ORDER BY olympiad_points DESC, competitions_won DESC LIMIT %s", [limit])

    def heroes(self) -> list[dict]:
        return self.db.rows("SELECT charId, class_id, count FROM heroes WHERE played = 1 ORDER BY class_id")

    def fights(self, limit: int = 30) -> list[dict]:
        return self.db.rows("SELECT charOneId, charTwoId, winner, start, time, classed FROM olympiad_fights ORDER BY start DESC LIMIT %s", [limit])

    # -- things and quests -------------------------------------------------------------------------------------------------------

    def offers(self) -> list[dict]:
        """What stands on the lists of the offline stores. ``item`` is a thing of its own in a selling store, else the number of a kind."""
        return self.db.rows("SELECT h.charId, h.time, h.type, h.title, t.item, t.count, t.price, i.item_id, i.enchant_level FROM character_offline_trade h "
                            "JOIN character_offline_trade_items t USING (charId) LEFT JOIN items i ON i.object_id = t.item AND h.type IN (1, 8)")

    def owners(self, item: int, limit: int = 100) -> list[dict]:
        return self.db.rows("SELECT owner_id, SUM(count) AS count, MAX(enchant_level) AS enchant FROM items WHERE item_id = %s GROUP BY owner_id "
                            "ORDER BY count DESC, enchant DESC LIMIT %s", [item, limit])

    def amount(self, item: int) -> dict:
        return self.db.row("SELECT COUNT(DISTINCT owner_id) AS owners, CAST(COALESCE(SUM(count), 0) AS SIGNED) AS count FROM items WHERE item_id = %s", [item])

    def on_quest(self, quest: int) -> dict[int, dict[str, str]]:
        """Character -> what is written of this quest. The table has no index by the quest, so this reads all of it: ask seldom."""
        out: dict[int, dict[str, str]] = {}
        for r in self.db.rows("SELECT charId, var, value FROM character_quests WHERE name LIKE %s AND var IN ('<state>', 'cond')", [f"Q{quest:05d}\\_%"]):
            out.setdefault(r["charId"], {})[r["var"]] = r["value"]
        return out
