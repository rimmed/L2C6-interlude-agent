"""The questions to a game server's database. Accounts are read for their name alone: no password, mail or address."""

from __future__ import annotations

from collections import defaultdict

from .db import ReadDb, like, many

#: what a line of a list needs
HEAD = ("charId, char_name, account_name, level, classid, race, sex, clanid, title, online, x, y, z, curHp, maxHp, curMp, maxMp, "
        "karma, pvpkills, pkkills, lastAccess, accesslevel")
#: where the things of a character lie
PLACES = ("INVENTORY", "PAPERDOLL", "WAREHOUSE", "PET", "PET_EQUIP", "FREIGHT")
ADENA = 57


class GameDb:
    def __init__(self, db: ReadDb):
        self.db = db

    def online(self) -> list[dict]:
        """Who the database takes for online; the offline stores are among them."""
        return self.db.rows(f"SELECT {HEAD} FROM characters WHERE online = 1")

    def heads(self, ids: list[int]) -> dict[int, dict]:
        out = {}
        for at in range(0, len(ids), 500):
            part = ids[at:at + 500]
            out.update({r["charId"]: r for r in self.db.rows(f"SELECT {HEAD} FROM characters WHERE charId IN ({many(part)})", part)})
        return out

    def count(self) -> int:
        return self.db.row("SELECT COUNT(*) AS n FROM characters")["n"]

    def clans(self) -> dict[int, dict]:
        rows = self.db.rows("SELECT c.clan_id, c.clan_name, c.clan_level, c.reputation_score, c.hasCastle, c.ally_id, c.ally_name, "
                            "c.leader_id, c.crest_id, c.ally_crest_id, m.members FROM clan_data c LEFT JOIN "
                            "(SELECT clanid, COUNT(*) AS members FROM characters WHERE clanid > 0 GROUP BY clanid) m ON m.clanid = c.clan_id")
        units: dict[int, list] = defaultdict(list)
        for u in self.db.rows("SELECT clan_id, sub_pledge_id, name, leader_id FROM clan_subpledges"):
            units[u["clan_id"]].append(u)
        return {r["clan_id"]: {**r, "units": units[r["clan_id"]]} for r in rows}

    def crest(self, number: int) -> bytes | None:
        row = self.db.row("SELECT data FROM crests WHERE crest_id = %s", [number])
        return bytes(row["data"]) if row else None

    def character(self, number: int) -> dict | None:
        return self.db.row(
            "SELECT charId, char_name, account_name, level, maxHp, curHp, maxCp, curCp, maxMp, curMp, face, hairStyle, hairColor, sex, "
            "heading, x, y, z, exp, expBeforeDeath, sp, karma, pvpkills, pkkills, clanid, race, classid, base_class, deletetime, "
            "title, title_color, accesslevel, online, onlinetime, lastAccess, isin7sdungeon, power_grade, nobless, subpledge, "
            "lvl_joined_academy, apprentice, sponsor, clan_join_expiry_time, clan_create_expiry_time, death_penalty_level, createDate, "
            "rec_have, rec_left FROM characters WHERE charId = %s", [number])

    def items(self, number: int) -> list[dict]:
        return self.db.rows("SELECT i.object_id, i.item_id, i.count, i.enchant_level, i.loc, i.loc_data, i.mana_left, a.augAttributes "
                            f"FROM items i LEFT JOIN item_attributes a ON a.itemId = i.object_id WHERE i.owner_id = %s AND i.loc IN ({many(PLACES)})",
                            [number, *PLACES])

    def quests(self, number: int) -> dict[str, dict[str, str]]:
        """Quest -> its variables; ``<state>`` is ``Started`` or ``Completed``."""
        out: dict[str, dict[str, str]] = defaultdict(dict)
        for r in self.db.rows("SELECT name, var, value FROM character_quests WHERE charId = %s", [number]):
            out[r["name"]][r["var"]] = r["value"]
        return dict(out)

    def skills(self, number: int) -> list[dict]:
        return self.db.rows("SELECT skill_id, skill_level, class_index FROM character_skills WHERE charId = %s ORDER BY skill_id", [number])

    def extras(self, number: int) -> dict:
        """The small tables of a character, each with a few rows."""
        ask, me = self.db.rows, [number]
        return {
            "subclasses": ask("SELECT class_id, level, exp, sp, class_index FROM character_subclasses WHERE charId = %s ORDER BY class_index", me),
            "dyes": ask("SELECT symbol_id, slot FROM character_hennas WHERE charId = %s AND class_index = 0 ORDER BY slot", me),
            "recipes": ask("SELECT id, type FROM character_recipebook WHERE charId = %s ORDER BY type, id", me),
            "friends": ask("SELECT f.friendId AS id, c.char_name AS name, f.relation, c.online FROM character_friends f "
                           "JOIN characters c ON c.charId = f.friendId WHERE f.charId = %s ORDER BY c.char_name", me),
            "signs": self.db.row("SELECT cabal, seal, red_stones, green_stones, blue_stones, ancient_adena_amount, contribution_score "
                                 "FROM seven_signs WHERE charId = %s", me),
            "raids": ask("SELECT boss_id, points FROM character_raid_points WHERE charId = %s AND points > 0 ORDER BY points DESC", me),
            "noble": self.db.row("SELECT olympiad_points, competitions_done, competitions_won, competitions_lost FROM olympiad_nobles "
                                 "WHERE charId = %s", me),
            "hero": self.db.row("SELECT count, played FROM heroes WHERE charId = %s", me),
            "pets": ask("SELECT p.name, p.level, p.curHp, p.curMp, p.fed, i.item_id FROM pets p JOIN items i ON i.object_id = p.item_obj_id "
                        "WHERE i.owner_id = %s", me),
        }

    def store(self, number: int) -> dict | None:
        """Its offline store as the server wrote it down."""
        head = self.db.row("SELECT time, type, title FROM character_offline_trade WHERE charId = %s", [number])
        if head is None:
            return None
        goods = self.db.rows("SELECT t.item, t.count, t.price, i.item_id, i.enchant_level FROM character_offline_trade_items t "
                             "LEFT JOIN items i ON i.object_id = t.item WHERE t.charId = %s", [number])
        return {**head, "goods": goods}

    def offline_stores(self) -> dict[int, int]:
        """Character -> the kind of its offline store."""
        return {r["charId"]: r["type"] for r in self.db.rows("SELECT charId, type FROM character_offline_trade")}

    def named(self, names: list[str]) -> list[dict]:
        return self.db.rows(f"SELECT {HEAD} FROM characters WHERE char_name IN ({many(names)})", names) if names else []

    def names(self, ids: list[int]) -> dict[int, str]:
        return {r["charId"]: r["char_name"] for r in
                self.db.rows(f"SELECT charId, char_name FROM characters WHERE charId IN ({many(ids)})", ids)} if ids else {}

    def find(self, text: str, limit: int) -> list[dict]:
        """By a part of the name or the title; by the number of the character, of a thing it owns, or its account."""
        where, args = ["char_name LIKE %s", "title LIKE %s", "account_name LIKE %s"], [like(text), like(text), like(text, False)]
        if text.isdecimal() and int(text) < 2 ** 31:
            where += ["charId = %s", "charId = (SELECT owner_id FROM items WHERE object_id = %s)"]
            args += [int(text)] * 2
        return self.db.rows(f"SELECT {HEAD} FROM characters WHERE {' OR '.join(where)} "
                            "ORDER BY char_name = %s DESC, char_name LIKE %s DESC, online DESC, level DESC, char_name LIMIT %s",
                            [*args, text, like(text, False), limit])
