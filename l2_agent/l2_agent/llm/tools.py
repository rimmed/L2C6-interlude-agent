"""
The model's tools: look-ups in the game's reference (:class:`~l2_agent.kb.KB`) in Ollama's ``tools`` format (a name,
a description, a JSON schema of the arguments). The model calls one, :meth:`Tools.call` answers with a short JSON
(at most ten rows), the answer goes back as a ``tool`` message and the model goes on (the scheduler's loop, at most
:data:`MAX_ROUNDS`).

A tool knows the asking character (:class:`Context`: where it stands, its level and class), so "near me", "for my
level" need no arguments. A name is found by :meth:`KB.find_npc` / :meth:`KB.find_item` (exact, a part, the closest
spellings); when none is found the answer says so with the closest names.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Callable

log = logging.getLogger(__name__)

#: tool calls the model may make for one answer (each is one more generation of 1-2 s)
MAX_ROUNDS = 3
#: NPC types of each function a player looks for
FUNCTIONS = {"shop": ("Merchant",), "teleport": ("Teleporter",), "warehouse": ("Warehouse",),
             "trainer": ("Trainer",), "class_master": ("VillageMasterFighter", "VillageMasterMystic",
                                                       "VillageMasterPriest", "VillageMasterDwarf", "VillageMasterOrc",
                                                       "VillageMasterDElf", "VillageMasterElf"),
             "fisherman": ("Fisherman",), "pet_manager": ("PetManager",)}


@dataclass
class Context:
    """The character that asks."""

    x: float | None = None
    y: float | None = None
    level: int = 1
    class_id: int = 0

    @classmethod
    def of(cls, status: dict | None) -> "Context":
        status = status or {}
        pos = status.get("position") or [None, None]
        return cls(pos[0], pos[1], int(status.get("level") or 1), int(status.get("class_id") or 0))

    @property
    def near(self) -> tuple[float, float] | None:
        return (self.x, self.y) if self.x is not None and self.y is not None else None


def _fn(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": properties,
                                                            "required": list(required)}}}


_S = {"type": "string"}
_I = {"type": "integer"}
_KIND = {"type": "string", "enum": ["drop", "spoil", "any"]}

SCHEMAS = [
    _fn("find_mob", "A monster by name: level, HP, aggressive, experience, where it lives (nearest first).",
        {"name": _S}, ("name",)),
    _fn("mob_drops", "What a monster drops on death and gives to a spoil, with the chance per kill (%).",
        {"name": _S, "kind": _KIND}, ("name",)),
    _fn("who_drops", "Monsters that drop (or give to a spoil) an item, the likeliest first.",
        {"item": _S, "kind": _KIND, "level_max": _I}, ("item",)),
    _fn("where_to_hunt", "Places with many monsters of a level (default: mine), the best and nearest first.",
        {"level": _I, "passive_only": {"type": "boolean"}}),
    _fn("item_info", "An item by name: type, grade, reference price, the merchants that sell it and for how much.",
        {"name": _S}, ("name",)),
    _fn("npc_location", "Where an NPC stands, by its name or by what it does (shop, teleport, warehouse, trainer, "
        "class_master, fisherman, pet_manager), the nearest first.",
        {"name": _S, "function": {"type": "string", "enum": list(FUNCTIONS)}}),
    _fn("teleport_options", "Where the gatekeeper (by name, default: the nearest) sends you and the fee.",
        {"gatekeeper": _S}),
    _fn("quest_info", "Quests for a level (default: mine) whose start NPC is near, or one quest by name.",
        {"name": _S, "level": _I}),
    _fn("skill_info", "The skills of my class I can learn up to a level (default: mine) and their SP.",
        {"level": _I}),
]
NAMES = tuple(s["function"]["name"] for s in SCHEMAS)


class Tools:
    """The tools over one reference; :meth:`call` never raises (an error is the tool's answer)."""

    def __init__(self, kb=None, names: tuple[str, ...] = NAMES):
        self._kb = kb
        self.names = names

    @property
    def kb(self):
        if self._kb is None:
            from ..kb import KB  # noqa: PLC0415 (duckdb and the tables only when a tool is used)

            self._kb = KB.shared()
        return self._kb

    def schemas(self) -> list[dict]:
        return [s for s in SCHEMAS if s["function"]["name"] in self.names]

    def call(self, name: str, args: dict | str | None, ctx: Context | None = None) -> str:
        """The tool's answer as compact JSON."""
        ctx = ctx or Context()
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = {}
        fn: Callable | None = getattr(self, f"_{name}", None) if name in self.names else None
        if fn is None:
            return _json({"error": f"no tool {name}; tools: {', '.join(self.names)}"})
        started = time.perf_counter()
        try:
            out = fn(ctx, **{k: v for k, v in (args or {}).items() if v not in (None, "")})
        except TypeError as exc:
            out = {"error": f"bad arguments: {exc}"}
        except Exception as exc:  # noqa: BLE001 (the model gets the error, the agent goes on)
            log.exception("tool %s", name)
            out = {"error": str(exc)}
        log.debug("tool %s %s in %.0f ms", name, args, 1000 * (time.perf_counter() - started))
        return _json(out)

    def warm(self) -> None:
        """Read the tables now, before the play starts."""
        _ = self.kb

    # ------------------------------------------------------------------

    def _npc_ids(self, name: str, types: tuple[str, ...] | None = None) -> list[int] | dict:
        ids = self.kb.find_npc(name, limit=3, types=types)
        return ids or {"error": f"no such {'monster' if types else 'NPC'}: {name}"}

    def _item_id(self, name: str) -> int | dict:
        ids = self.kb.find_item(name, limit=1)
        return ids[0] if ids else {"error": f"no such item: {name}"}

    def _find_mob(self, ctx: Context, name: str) -> dict | list:
        ids = self._npc_ids(name, ("Monster", "RaidBoss", "GrandBoss"))
        if isinstance(ids, dict):
            return ids
        return [{**self.kb.npc(i), "where": self.kb.npc_where(i, ctx.near, limit=3)} for i in ids[:2]]

    def _mob_drops(self, ctx: Context, name: str, kind: str = "any") -> dict:
        ids = self._npc_ids(name, ("Monster", "RaidBoss", "GrandBoss"))
        if isinstance(ids, dict):
            return ids
        npc = self.kb.npc(ids[0])
        return {"mob": npc["name"], "level": npc["level"], "drops": self.kb.drops_of(ids[0], kind),
                "note": "chance is % per kill; items of one drop group never drop together"}

    def _who_drops(self, ctx: Context, item: str, kind: str = "any", level_max: int = 100) -> dict:
        item_id = self._item_id(item)
        if isinstance(item_id, dict):
            return item_id
        return {"item": self.kb.item(item_id)["name"],
                "mobs": self.kb.who_drops(item_id, kind, level_max=int(level_max))}

    def _where_to_hunt(self, ctx: Context, level: int | None = None, passive_only: bool = False) -> list:
        return self.kb.hunting(int(level or ctx.level), passive_only=bool(passive_only), near=ctx.near)

    def _item_info(self, ctx: Context, name: str) -> dict:
        item_id = self._item_id(name)
        if isinstance(item_id, dict):
            return item_id
        return {**self.kb.item(item_id), "sold_by": self.kb.sellers(item_id, limit=3)}

    def _npc_location(self, ctx: Context, name: str = "", function: str = "") -> dict | list:
        if function:
            types = FUNCTIONS.get(function)
            if types is None:
                return {"error": f"function is one of {list(FUNCTIONS)}"}
            df = self.kb.sql(f"SELECT s.npc_id, s.x, s.y, s.place FROM spawn_at s JOIN npcs n ON n.id = s.npc_id "
                             f"WHERE n.type IN ({', '.join('?' * len(types))})", list(types))
            if ctx.near is not None:
                df["d"] = ((df["x"] - ctx.x) ** 2 + (df["y"] - ctx.y) ** 2) ** 0.5
                df = df.sort_values("d")
            return [{"npc": self.kb.knowledge.npc_name(int(r.npc_id)), "place": r.place,
                     **({"distance": int(r.d)} if "d" in df else {})} for r in df.head(5).itertuples()]
        if not name:
            return {"error": "give name or function"}
        ids = self._npc_ids(name)
        if isinstance(ids, dict):
            return ids
        return [{"npc": self.kb.knowledge.npc_name(i), "where": self.kb.npc_where(i, ctx.near, limit=2)} for i in ids]

    def _teleport_options(self, ctx: Context, gatekeeper: str = "") -> dict:
        if gatekeeper:
            ids = self._npc_ids(gatekeeper)
            if isinstance(ids, dict):
                return ids
            npc_id = ids[0]
        else:
            near = self._npc_location(ctx, function="teleport")
            if not near or isinstance(near, dict):
                return {"error": "no gatekeeper known"}
            npc_id = self.kb.find_npc(near[0]["npc"], limit=1)[0]
        return {"gatekeeper": self.kb.knowledge.npc_name(npc_id), "to": self.kb.teleports_from(npc_id)}

    def _quest_info(self, ctx: Context, name: str = "", level: int | None = None) -> dict | list:
        if name:
            df = self.kb.sql("SELECT id, name, min_level, start_npcs, kill_npcs FROM quests "
                             "WHERE lower(name) LIKE ? LIMIT 3", [f"%{name.lower()}%"])
            if df.empty:
                return {"error": f"no such quest: {name}"}
            out = []
            for r in df.itertuples():
                start = [int(n) for n in (r.start_npcs if r.start_npcs is not None else [])]
                kills = [self.kb.knowledge.npc_name(int(n)) for n in (r.kill_npcs if r.kill_npcs is not None else [])]
                where = self.kb.npc_where(start[0], ctx.near, limit=1) if start else []
                out.append({"quest": r.name, "min_level": int(r.min_level or 1),
                            "start_npc": self.kb.knowledge.npc_name(start[0]) if start else "?",
                            "place": where[0]["place"] if where else "?", "kill": kills[:5]})
            return out
        return self.kb.quests_for(int(level or ctx.level), limit=6, near=ctx.near)

    def _skill_info(self, ctx: Context, level: int | None = None) -> list:
        return self.kb.skills_for(ctx.class_id, int(level or ctx.level))


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class RemoteTools:
    """
    :class:`Tools` answered by the knowledge service (:meth:`l2_agent.knowledge.Knowledge.tool`): the tables and
    DuckDB stay in the service, one copy a machine.
    """

    def __init__(self, knowledge=None, names: tuple[str, ...] = NAMES):
        self._knowledge = knowledge
        self.names = names

    @property
    def knowledge(self):
        if self._knowledge is None:
            from ..knowledge import Knowledge  # noqa: PLC0415

            self._knowledge = Knowledge.shared()
        return self._knowledge

    def schemas(self) -> list[dict]:
        return [s for s in SCHEMAS if s["function"]["name"] in self.names]

    def call(self, name: str, args: dict | str | None, ctx: Context | None = None) -> str:
        if name not in self.names:
            return _json({"error": f"no tool {name}; tools: {', '.join(self.names)}"})
        c = ctx or Context()
        return self.knowledge.tool(name, args, {"x": c.x, "y": c.y, "level": c.level, "class_id": c.class_id})

    def warm(self) -> None:
        """Have the service answer once (its DuckDB built) before the play starts."""
        self.knowledge.tool("item_info", {"name": "Adena"})


def make_tools() -> Tools | RemoteTools:
    """The service's tools, or the tables in this process with ``L2_KB=local``."""
    import os  # noqa: PLC0415

    return Tools() if os.environ.get("L2_KB") == "local" else RemoteTools()
