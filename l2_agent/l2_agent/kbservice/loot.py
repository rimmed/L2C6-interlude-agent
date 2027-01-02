"""What one kill brings, item by item: the datapack's drop and spoil lists with the server's rates over them."""

from __future__ import annotations

from ..enchant.rules import SCROLLS
from .tables import KbTables

#: the chests in the fields, and those a key opens: every other is a mimic (``Chest.java``)
TREASURE, BOXES = "Treasure Chest", range(18265, 18287)


class Loot:
    """The lists turned round: from an item to the monsters that give it."""

    def __init__(self, tables: KbTables):
        from ..kb import Rates  # noqa: PLC0415 - reads the server's config

        rates = Rates.load()
        spawned = set(tables.spawns["npc_id"])
        #: item id -> the monsters that spawn and give it: npc id, level, "drop" or "spoil", pieces a kill
        self._by_item: dict[int, list[dict]] = {}
        npcs = tables.npcs
        if "drop_list" not in npcs.columns:
            return
        #: treasure chests: npc id -> [level, whether a key opens it, [[item id, pieces an opening with a key], ...],
        #: how many times more scrolls Unlock finds in it than a key]
        self.chests: dict[int, list] = {}
        for npc in npcs[(npcs["type"] == "Chest") & npcs["id"].isin(spawned)].itertuples():
            gives = []
            for entry in npc.drop_list if npc.drop_list is not None else ():
                chance, amount = rates.multipliers("drop", False, int(entry["item_id"]))
                scrolls = rates.scrolls_key if int(entry["item_id"]) in SCROLLS else 1.0
                gives.append([int(entry["item_id"]), round(
                    min(self._share(entry, "drop", chance) * scrolls, 1.0) * amount * (float(entry["min"]) + float(entry["max"])) / 2.0, 5)])
            if npc.name == TREASURE:
                self.chests[int(npc.id)] = [int(npc.level), int(npc.id) in BOXES, gives,
                                            rates.scrolls_unlock / rates.scrolls_key]
        for npc in npcs[(npcs["type"] == "Monster") & npcs["id"].isin(spawned)].itertuples():
            for kind, entries in (("drop", npc.drop_list), ("spoil", npc.spoil_list)):
                for entry in entries if entries is not None else ():
                    item_id = int(entry["item_id"])
                    chance, amount = rates.multipliers(kind, False, item_id)
                    count = self._share(entry, kind, chance) * amount * (float(entry["min"]) + float(entry["max"])) / 2.0
                    self._by_item.setdefault(item_id, []).append(
                        {"npc_id": int(npc.id), "level": int(npc.level), "item_id": item_id, "kind": kind,
                         "count": round(count, 5)})

    def rows(self) -> list[dict]:
        """Everything every monster gives."""
        return [row for rows in self._by_item.values() for row in rows]

    @staticmethod
    def _share(entry: dict, kind: str, times: float) -> float:
        """The chance (0-1) of one line of a list; of a group of drops only one falls."""
        if kind == "spoil" or entry.get("group_chance") is None or entry.get("item_chance") is None:
            return min(1.0, float(entry["chance"]) * times / 100.0)
        return min(1.0, float(entry["group_chance"]) * times / 100.0) * float(entry["item_chance"]) / 100.0

    def givers(self, item_ids: list[int], level_min: int, level_max: int) -> list[dict]:
        return [row for i in item_ids for row in self._by_item.get(int(i), ()) if level_min <= row["level"] <= level_max]
