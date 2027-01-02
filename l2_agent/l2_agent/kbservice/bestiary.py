"""
What the datapack tells of the catacombs and necropolises (``dungeons.json``, written by ``geo.dungeons``) and of the raid
bosses (``bosses.json``, written by ``geo.raids``), and what the merchants of the first towns exchange (``exchanges.json``,
written by ``l2_NN/tools/multisell_xml2json.py``). It lies here, once for a machine: with some 2000 agents each megabyte
of theirs counts. An agent asks for the kinds it meets and the boss it goes to (:meth:`l2_agent.knowledge.Knowledge.dungeon_kind`
and the methods beside it).

Plain values only: the agent's side makes its own classes of them.
"""

from __future__ import annotations

import hashlib
import json
from functools import cached_property
from pathlib import Path

DUNGEONS = Path(__file__).with_name("dungeons.json")
BOSSES = Path(__file__).with_name("bosses.json")
EXCHANGES = Path(__file__).with_name("exchanges.json")
#: the Dimensional Rift, written by ``geo.rift``
RIFT = Path(__file__).with_name("rift.json")
#: the pets, written by ``geo.pets``
PETS = Path(__file__).with_name("pets.json")
#: the soul crystals and the special abilities of weapons, written by ``geo.souls``
SOULS = Path(__file__).with_name("souls.json")
#: the repeatable quests whose tokens may turn into enchant scrolls
SCROLL_SOURCES = Path(__file__).with_name("enchant_sources.json")
#: the walls lie this much farther out than the spawn areas, the floor this much above and below their heights
EDGE, EDGE_Z = 800, 300
ADENA = 57


class Bestiary:
    """The books; each is read on first use."""

    @cached_property
    def _dungeons(self) -> dict:
        return json.loads(DUNGEONS.read_text())

    @cached_property
    def _raids(self) -> dict:
        return json.loads(BOSSES.read_text())

    @cached_property
    def _rift(self) -> dict:
        return json.loads(RIFT.read_text())

    @cached_property
    def _pets(self) -> dict:
        return json.loads(PETS.read_text())

    @cached_property
    def _souls(self) -> dict:
        return json.loads(SOULS.read_text())

    @cached_property
    def _exchanges(self) -> dict:
        return json.loads(EXCHANGES.read_text())

    @cached_property
    def _scroll_sources(self) -> dict:
        from ..kb import Rates  # noqa: PLC0415 - reads the server's config

        rates, table = Rates.load(), json.loads(SCROLL_SOURCES.read_text())
        for quest_id, quest in table["quests"].items():
            kills = 1.0 if int(quest_id) in rates.quest_one_kill else rates.quest_kills
            quest["gives"] = {npc: chance * kills for npc, chance in quest["gives"].items()}
            for trade in quest["trades"]:
                trade["out"] = [[p, {i: n * rates.quest_adena if int(i) == ADENA else n for i, n in got.items()}]
                                for p, got in trade["out"]]
        return table

    @staticmethod
    def version() -> str:
        """Changes with the books' content."""
        return hashlib.sha256(DUNGEONS.read_bytes() + BOSSES.read_bytes() + EXCHANGES.read_bytes()
                              + SCROLL_SOURCES.read_bytes() + RIFT.read_bytes() + PETS.read_bytes() + SOULS.read_bytes()).hexdigest()[:16]

    def preload(self) -> None:
        _ = self._dungeons, self._raids, self._exchanges, self._scroll_sources, self._rift, self._pets, self._souls

    # -- the dungeons ------------------------------------------------------------------------------------------------

    def dungeon_places(self) -> list[dict]:
        """Every dungeon: ``name``, ``inside`` (where the gatekeeper puts a character in), ``box`` (x, x, y, y, z, z)."""
        out = []
        for name, d in self._dungeons["dungeons"].items():
            xs, ys = zip(*(p for s in d["spawns"] for p in s["poly"]))
            zs = [sum(s["z"]) // 2 for s in d["spawns"]]
            out.append({"name": name, "inside": d["inside"],
                        "box": [min(xs) - EDGE, max(xs) + EDGE, min(ys) - EDGE, max(ys) + EDGE, min(zs) - EDGE_Z, max(zs) + EDGE_Z]})
        return out

    def dungeon_spawns(self, name: str) -> list[dict] | None:
        """The spawn areas of a dungeon: ``poly``, ``z`` (low, high), ``npcs`` (id, count), ``respawn``."""
        found = self._dungeons["dungeons"].get(name)
        return found["spawns"] if found else None

    def dungeon_kind(self, npc_id: int) -> dict | None:
        """How strong a monster of the dungeons is; ``None``: it is not one of theirs."""
        return self._dungeons["monsters"].get(str(int(npc_id)))

    # -- the raid bosses ---------------------------------------------------------------------------------------------

    def raid_kind(self, npc_id: int) -> dict | None:
        """How strong a raid boss or a guard of one is."""
        return self._raids["kinds"].get(str(int(npc_id)))

    def raid_boss(self, npc_id: int) -> dict | None:
        """``npc_id``, ``at``, ``respawn``, ``drops`` as in the file, ``kind``, ``guards`` ([id, its kind, how many])."""
        b = self._raids["bosses"].get(str(int(npc_id)))
        if b is None:
            return None
        return {"npc_id": int(npc_id), "kind": self.raid_kind(npc_id), "at": b["at"], "respawn": b["respawn"], "drops": b["drops"],
                "guards": [[g, self.raid_kind(g), n] for g, n, _ in b["guards"]]}

    def raid_bosses(self, least: int = 1, most: int = 99) -> list[int]:
        """The ids of the bosses of these levels, the lowest first."""
        kinds = self._raids["kinds"]
        found = sorted((kinds[i]["level"], int(i)) for i in self._raids["bosses"])
        return [i for level, i in found if least <= level <= most]

    # -- the Dimensional Rift ----------------------------------------------------------------------------------------

    def rift(self) -> dict:
        """The Rift as a whole: ``waiting`` (the room before it), ``trip`` (party, rooms, times), ``tiers`` without their rooms."""
        r = self._rift
        return {"waiting": r["waiting"], "trip": r["trip"],
                "tiers": [{k: v for k, v in t.items() if k != "rooms"} for t in r["tiers"]]}

    def rift_rooms(self, tier: int) -> dict | None:
        """One tier: ``rooms`` as in the file, ``kinds`` (the monsters in them: [npc id, its kind]) and the ids of the ``chests``."""
        found = next((t for t in self._rift["tiers"] if t["tier"] == int(tier)), None)
        if found is None:
            return None
        ids = sorted({n[0] for room in found["rooms"] for n in room["npcs"]})
        return {"rooms": found["rooms"], "kinds": [[i, self._rift["kinds"][str(i)]] for i in ids],
                "chests": [i for i in self._rift["chests"] if i in ids]}

    def rift_loot(self, tier: int) -> list | None:
        """What the monsters of a tier give, as the datapack has it: [npc id, ``drop`` and ``spoil``]."""
        rooms = self.rift_rooms(tier)
        return rooms and [[i, self._rift["loot"][str(i)]] for i, _ in rooms["kinds"]]

    # -- the pets ----------------------------------------------------------------------------------------------------

    def pets(self) -> dict:
        """``kinds``: every pet without its levels; ``foods``: [item id, how much it fills]."""
        return {"kinds": [{k: v for k, v in p.items() if k != "levels"} for p in self._pets["kinds"]], "foods": self._pets["foods"]}

    def pet_levels(self, npc_id: int) -> list | None:
        """Level by level what a pet needs and is, as in the file (``columns`` there name the numbers)."""
        return next((p["levels"] for p in self._pets["kinds"] if p["npc_id"] == int(npc_id)), None)

    # -- the merchants' exchange -------------------------------------------------------------------------------------

    # -- the soul crystals ---------------------------------------------------------------------------------------------

    def soul_book(self) -> dict:
        """
        What everybody who has to do with soul crystals knows: ``crystals`` (colour -> the ids by stage), ``from_level``, ``monsters``
        (npc id -> the highest stage it raises, percent), ``bosses``, ``smiths``, ``mammon``, ``trader``; ``takers``: crystal -> how
        many weapons take it.
        """
        takers: dict[str, int] = {}
        for v in self._souls["variants"]:
            takers[str(v["crystal"])] = takers.get(str(v["crystal"]), 0) + 1
        return {**{k: v for k, v in self._souls.items() if k != "variants"}, "takers": takers}

    def soul_variants(self, item_id: int) -> list[dict]:
        """The abilities a weapon can get; for a weapon with one: that one."""
        return [v for v in self._souls["variants"] if int(item_id) in (v["weapon"], v["product"])]

    def gear_exchanges(self) -> dict:
        """``npcs``: the merchants who take gear of no grade for better; ``offers``: [piece given, adena, piece got]."""
        return self._exchanges

    def scroll_sources(self) -> dict:
        """``quests``: quest id -> start, level, tokens, gives (npc id -> tokens a kill) and the trades of the tokens, by the server's rates."""
        return self._scroll_sources
