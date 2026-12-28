"""
What an agent keeps of the reference itself: the item and NPC columns it reads every second (the equipment, the bag,
the monsters around), so that these never wait for the service.

It comes from the service once (:meth:`l2_agent.kbservice.store.KbStore.localref`, about a megabyte of JSON) and is
kept on disk next to the agent's checkpoints, so an agent started while the service is down still has it.
"""

from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path

from .fields import ITEM_COUNT, ITEM_FLAGS, ITEM_STATS, ITEM_STRINGS, LOCALREF_FORMAT

log = logging.getLogger(__name__)

#: where the last copy is kept
CACHE_FILE = Path(os.environ.get("L2_KB_LOCALREF", Path.home() / ".cache" / "l2kb" / "localref.json"))


class LocalRef:
    """Items and NPCs by id: :meth:`item` and :meth:`npc` give a row as a dict (``None``: not in the datapack)."""

    def __init__(self, payload: dict):
        if payload.get("format") != LOCALREF_FORMAT:
            raise ValueError(f"local reference format {payload.get('format')}, expected {LOCALREF_FORMAT}")
        self.version: str = payload["version"]
        items, npcs = payload["items"], payload["npcs"]
        self._items = {int(i): n for n, i in enumerate(items["ids"])}
        self._npcs = {int(i): n for n, i in enumerate(npcs["ids"])}
        self._i = items
        self._n = npcs
        self._item_rows: dict[int, dict] = {}
        self._npc_rows: dict[int, dict] = {}

    # -- loading --------------------------------------------------------------------------------------------------

    @classmethod
    def fetch(cls, client, cache_file: Path | None = None) -> LocalRef | None:
        """From the service (kept on disk then), else the copy on disk, else ``None``."""
        from .client import KbUnavailable  # noqa: PLC0415

        cache_file = cache_file or CACHE_FILE
        try:
            payload = client.call("localref")
        except KbUnavailable as e:
            ref = cls.load(cache_file)
            if ref is not None:
                log.warning("Knowledge service down (%s): the local reference from %s", e, cache_file)
            return ref
        ref = cls(payload)
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache_file.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload, separators=(",", ":")))
            tmp.replace(cache_file)
        except OSError as e:
            log.warning("Local reference not kept on disk: %s", e)
        return ref

    @classmethod
    def load(cls, cache_file: Path | None = None) -> LocalRef | None:
        cache_file = cache_file or CACHE_FILE
        try:
            payload = json.loads(cache_file.read_text())
            return cls(payload)
        except (OSError, ValueError, KeyError):
            return None

    # -- rows -------------------------------------------------------------------------------------------------------

    def has_item(self, item_id: int) -> bool:
        return item_id in self._items

    def has_npc(self, npc_id: int) -> bool:
        return npc_id in self._npcs

    def item(self, item_id: int) -> dict | None:
        """
        ``name``, ``type``, ``crystal_type`` ... (``None`` when not set), ``price`` (NaN when not set), the yes / no
        columns (``None`` when not set), ``crystal_count`` and ``stats`` (``pAtk``, ``mAtk``, ``pDef``, ``mDef``; ``None`` when none).
        """
        row = self._item_rows.get(item_id)
        if row is None:
            n = self._items.get(item_id)
            if n is None:
                return None
            c = self._i
            row = {k: c[k][n] for k in ITEM_STRINGS}
            row["price"] = _float(c["price"][n])
            row.update({k: c[k][n] for k in ITEM_FLAGS})
            row["stats"] = {k: _float(c[k][n]) for k in ITEM_STATS} if c["has_stats"][n] else None
            row[ITEM_COUNT] = c[ITEM_COUNT][n] if ITEM_COUNT in c else None
            row["item_id"] = item_id
            self._item_rows[item_id] = row
        return row

    def npc(self, npc_id: int) -> dict | None:
        """``name``, ``type``, ``level``, ``is_aggressive``."""
        row = self._npc_rows.get(npc_id)
        if row is None:
            n = self._npcs.get(npc_id)
            if n is None:
                return None
            c = self._n
            row = {"npc_id": npc_id, "name": c["name"][n], "type": c["type"][n], "level": c["level"][n],
                   "is_aggressive": c["is_aggressive"][n]}
            self._npc_rows[npc_id] = row
        return row

    def item_ids(self) -> list[int]:
        return list(self._items)

    def gear_names(self) -> dict[int, str]:
        """The weapons and the armor of a grade that players trade: item id -> name."""
        c = self._i
        return {i: str(c["name"][n]) for i, n in self._items.items()
                if c["type"][n] in ("Weapon", "Armor") and c["name"][n] and str(c["crystal_type"][n] or "")[:1] in tuple("DCBAS")
                and c["is_questitem"][n] is not True and c["is_tradable"][n] is not False}

    def npc_ids(self) -> list[int]:
        return list(self._npcs)


def _float(v) -> float:
    return math.nan if v is None else float(v)

