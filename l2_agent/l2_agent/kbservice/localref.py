"""
What an agent reads of the reference itself: the item and NPC columns it asks every second (the equipment, the bag,
the monsters around), so that these never wait for the service.

They are in a pack (:mod:`l2_client.tools.data.refpack`), one file for all the agents of a machine, which each of them
maps instead of keeping a copy. The service writes the pack of its version when it starts; an agent that finds none (the
service runs on another machine) asks for the columns once (:meth:`l2_agent.kbservice.store.KbStore.localref`) and writes
it. An agent started while the service is down reads the last one on disk.
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path

from l2_client.tools.data import refpack

from .fields import ITEM_COUNT, ITEM_FLAGS, ITEM_STATS, ITEM_STRINGS, LOCALREF_FORMAT, NPC_COLUMNS

log = logging.getLogger(__name__)

#: where the packs are kept
CACHE_DIR = Path(os.environ.get("L2_KB_LOCALREF", Path.home() / ".cache" / "l2kb"))
PREFIX = f"localref-{LOCALREF_FORMAT}.{refpack.FORMAT}-"


class LocalRef:
    """Items and NPCs by id: :meth:`item` and :meth:`npc` give a row as a dict (``None``: not in the datapack)."""

    def __init__(self, pack: refpack.RefPack):
        self.version: str = pack.meta["version"]
        self._items = pack.table("items", _item)
        self._npcs = pack.table("npcs", _npc)

    # -- loading --------------------------------------------------------------------------------------------------

    @classmethod
    def of(cls, payload: dict) -> LocalRef:
        """Of the service's answer itself, with no file."""
        return cls(refpack.RefPack(_pack(payload).to_bytes()))

    @classmethod
    def fetch(cls, client, folder: Path | None = None) -> LocalRef | None:
        """The pack of the service's version (written now if there is none); the service down: the last one on disk."""
        from .client import KbUnavailable  # noqa: PLC0415

        folder = folder or CACHE_DIR
        try:
            ref = cls._open(_file(folder, client.current_version()))
            return ref or cls.keep(client.call("localref"), folder)
        except KbUnavailable as e:
            ref = cls.load(folder)
            if ref is not None:
                log.warning("Knowledge service down (%s): the local reference %s from %s", e, ref.version, folder)
            return ref

    @classmethod
    def keep(cls, payload: dict, folder: Path | None = None) -> LocalRef:
        """Write the pack of the service's answer and read it from there; in memory when the disk does not take it."""
        path = _file(folder or CACHE_DIR, payload["version"])
        pack = _pack(payload)
        try:
            ref = cls._open(pack.write(path))
            refpack.drop_old(path, "localref-")
            if ref is not None:
                return ref
        except OSError as e:
            log.warning("Local reference not kept on disk: %s", e)
        return cls(refpack.RefPack(pack.to_bytes()))

    @classmethod
    def load(cls, folder: Path | None = None) -> LocalRef | None:
        """The newest pack on disk."""
        packs = sorted((folder or CACHE_DIR).glob(f"{PREFIX}*.pack"), key=_written, reverse=True)
        return next((ref for ref in map(cls._open, packs) if ref is not None), None)

    @classmethod
    def _open(cls, path: Path) -> LocalRef | None:
        try:
            return cls(refpack.RefPack(path))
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
        return self._items.get(item_id)

    def npc(self, npc_id: int) -> dict | None:
        """``name``, ``type``, ``level``, ``is_aggressive``."""
        return self._npcs.get(npc_id)

    def item_ids(self) -> list[int]:
        return list(self._items)

    def gear_names(self) -> dict[int, str]:
        """The weapons and the armor of a grade that players trade: item id -> name."""
        return {i: str(row["name"]) for i, row in self._items.items()
                if row["type"] in ("Weapon", "Armor") and row["name"] and str(row["crystal_type"] or "")[:1] in tuple("DCBAS")
                and row["is_questitem"] is not True and row["is_tradable"] is not False}

    def npc_ids(self) -> list[int]:
        return list(self._npcs)


def _file(folder: Path, version: str) -> Path:
    return folder / f"{PREFIX}{version}.pack"


def _written(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # removed meanwhile
        return 0.0


def _pack(payload: dict) -> refpack.RefPackBuilder:
    """The service's columns by row: the values of an item and of an NPC in the order :func:`_item` and :func:`_npc` read."""
    if payload.get("format") != LOCALREF_FORMAT:
        raise ValueError(f"local reference format {payload.get('format')}, expected {LOCALREF_FORMAT}")
    c, npcs = payload["items"], payload["npcs"]
    counts = c.get(ITEM_COUNT) or [None] * len(c["ids"])
    stats = [list(values) if has else None for has, *values in zip(c["has_stats"], *(c[k] for k in ITEM_STATS))]
    items = zip(*(c[k] for k in ITEM_STRINGS), c["price"], *(c[k] for k in ITEM_FLAGS), stats, counts, c["ids"])
    return refpack.RefPackBuilder({"version": payload["version"]}) \
        .table("items", {int(row[-1]): row for row in items}) \
        .table("npcs", {int(row[-1]): row for row in zip(*(npcs[k] for k in NPC_COLUMNS), npcs["ids"])})


def _item(record: list) -> dict:
    row = dict(zip((*ITEM_STRINGS, "price", *ITEM_FLAGS, "stats", ITEM_COUNT, "item_id"), record))
    row["price"] = _float(row["price"])
    if row["stats"] is not None:
        row["stats"] = dict(zip(ITEM_STATS, map(_float, row["stats"])))
    return row


def _npc(record: list) -> dict:
    return dict(zip((*NPC_COLUMNS, "npc_id"), record))


def _float(v) -> float:
    return math.nan if v is None else float(v)
