"""
The agent's knowledge through the service against the old in-process tables, on the real datapack; and the latency.

``python -m l2_agent.kbservice.parity [--tcp]``: starts a service in this process on a temporary socket (and TCP on
127.0.0.1), asks every method on thousands of arguments, compares with what the pandas tables give (what the agent
read before the service), then times the calls. Prints the differences (none expected) and the timings.
"""

from __future__ import annotations

import argparse
import math
import random
import statistics
import tempfile
import time
from pathlib import Path
from unittest import mock

import pandas as pd

from ..knowledge import TALKING_ISLAND, Area, Knowledge, Point
from ..regions import GLUDIN, GLUDIO
from .client import KbClient
from .server import KbServer
from .store import ITEM_FLAGS, ITEM_STATS, ITEM_STRINGS, NPC_COLUMNS, SPAWN_COLUMNS, KbStore
from .tables import KbTables

AREAS = [TALKING_ISLAND, GLUDIN, GLUDIO, Area("Dion", 0, 40000, 130000, 160000),
         Area("Giran", 70000, 100000, 130000, 160000), Area("Oren", 60000, 100000, 0, 60000)]


def _na(v):
    """A missing value as the agent sees it now: None for a string or a flag."""
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def _eq(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_eq(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_eq(x, y) for x, y in zip(a, b))
    return a == b


class Parity:
    """Old answers (the pandas tables) against new ones (the agent's facade through the service)."""

    def __init__(self, k: Knowledge, t: KbTables):
        self.k, self.t = k, t
        self.checked: dict[str, int] = {}
        self.diffs: list[str] = []
        self.notes: list[str] = []

    def check(self, what: str, old, new) -> None:
        self.checked[what] = self.checked.get(what, 0) + 1
        if not _eq(old, new) and len(self.diffs) < 50:
            self.diffs.append(f"{what}: {old!r:.200} != {new!r:.200}")

    def items(self) -> None:
        from ..equipment import _fits, _slot, _strength  # noqa: PLC0415
        from ..market.stock import StockPolicy  # noqa: PLC0415

        items = self.t.items
        last = items[~items.index.duplicated(keep="last")]
        old_stock = StockPolicy(lambda i: last.loc[i] if i in last.index else None)
        new_stock = StockPolicy(self.k.item)
        raw = pd.read_parquet(self.t.data_dir / f"{self.t.prefix}items.parquet", columns=["id"])["id"]
        self.notes.append(f"items listed twice in the Parquet (the old table gave a frame, not a row, and the old "
                          f"agent's item_price / StockPolicy raised on them): {sorted(set(raw[raw.duplicated()]))}")
        dup: set = set()
        for item_id in items.index.unique():
            if item_id in dup:
                old = items.loc[item_id].iloc[-1]
            else:
                old = items.loc[item_id]
            new = self.k.item(int(item_id))
            for c in ITEM_STRINGS:
                self.check(f"item.{c}", _na(old[c]), new[c])
            for c in ITEM_FLAGS:
                self.check(f"item.{c}", _na(old[c]), new[c])
            self.check("item.price", float(old["price"]), new["price"])
            stats = old["stats"] if isinstance(old["stats"], dict) else None
            self.check("item.stats", None if stats is None else {c: float(stats[c]) for c in ITEM_STATS}, new["stats"])
            for mage in (False, True):
                self.check("equipment._fits", bool(_fits(old, mage)), bool(_fits(new, mage)))
                self.check("equipment._strength", _strength(old, mage), _strength(new, mage))
            if isinstance(old["bodypart"], str):
                self.check("equipment._slot", _slot(old), _slot(new))
            self.check("stock.kind", old_stock.kind(int(item_id)), new_stock.kind(int(item_id)))
            self.check("item_name", self.t.item_name(int(item_id)), self.k.item_name(int(item_id)))
            self.check("item_price", self.t.item_price(int(item_id)), self.k.item_price(int(item_id)))

    def npcs(self) -> None:
        npcs = self.t.npcs
        for npc_id in npcs.index:
            old, new = npcs.loc[npc_id], self.k.npc(int(npc_id))
            self.check("npc", {"name": str(old["name"]), "type": _na(old["type"]), "level": int(old["level"]),
                               "is_aggressive": bool(old["is_aggressive"])},
                       {c: new[c] for c in ("name", "type", "level", "is_aggressive")})
            self.check("npc_name", self.t.npc_name(int(npc_id)), self.k.npc_name(int(npc_id)))

    def places(self, rng: random.Random) -> None:
        t, k = self.t, self.k
        ids = sorted({int(n) for n in t.spawns["npc_id"]})
        for npc_id in rng.sample(ids, 400):
            self.check("spawn_points", t.spawn_points(npc_id), k.spawn_points(npc_id))
            area = rng.choice(AREAS)
            self.check("spawn_points/area", t.spawn_points(npc_id, area), k.spawn_points(npc_id, area))
            x, y = rng.uniform(-120000, 120000), rng.uniform(-50000, 260000)
            self.check("nearest_spawn", t.nearest_spawn(npc_id, x, y), k.nearest_spawn(npc_id, x, y))
        for area in AREAS:
            for types in (None, ("Merchant",), ("Teleporter",), ("Folk",), ("Monster",)):
                old = t.npcs_in(area, types)
                self.check("npcs_in", old[[*SPAWN_COLUMNS, *NPC_COLUMNS]].to_dict("records"), k.npcs_in(area, types))
            for level in range(1, 80, 3):
                for passive in (False, True):
                    old = t.hunting_grounds(area, level, 2, 4, 2, passive)
                    self.check("hunting_grounds", old[[*SPAWN_COLUMNS, *NPC_COLUMNS]].to_dict("records"),
                               k.hunting_grounds(area, level, below=4, above=2, passive_only=passive))
                self.check("quests_starting_in", [int(q) for q in t.quests_starting_in(area, level).index],
                           k.quests_starting_in(area, level))
        for _ in range(500):
            x, y, level = rng.uniform(-120000, 120000), rng.uniform(-50000, 260000), rng.randint(1, 80)
            agg = t._aggressive  # the old pandas way
            near = ((agg["cx"] - x) ** 2 + (agg["cy"] - y) ** 2) <= 1200.0 * 1200.0
            self.check("dangerous", bool((agg.loc[near, "level"] > level + 1).any()), k.dangerous(x, y, level))
            a = Point(int(x), int(y), 0)
            b = Point(int(x + rng.uniform(-20000, 20000)), int(y + rng.uniform(-20000, 20000)), 0)
            self.check("threats", [tuple(float(v) for v in r) for r in t.threats(a, b, level)], k.threats(a, b, level))
        spots = [Point(int(rng.uniform(-120000, 120000)), int(rng.uniform(-50000, 260000)), 0) for _ in range(300)]
        self.check("dangerous_at", [t.dangerous(p.x, p.y, 20) for p in spots], k.dangerous_at(spots, 20))
        self.check("fierce_at", t.fierce_at([(p.x, p.y, p.z) for p in spots], 30), k.fierce_at(spots, 30))
        self.check("tough_at", t.tough_at([(p.x, p.y, p.z) for p in spots], 30), k.tough_at(spots, 30))
        self.check("packs_at", t.packs_at([(p.x, p.y, p.z) for p in spots], 30), k.packs_at(spots, 30))
        for x, y in [(rng.uniform(-120000, 120000), rng.uniform(-50000, 260000)) for _ in range(100)]:
            from ..market.relevance import spot_items  # noqa: PLC0415

            self.check("spot_items", spot_items(t.npcs, t.spawns, x, y), k.spot_items(x, y))

    def trade_quests_skills(self, rng: random.Random) -> None:
        t, k = self.t, self.k
        for item_id in rng.sample(sorted({int(i) for i in t.buylists["item_id"]}), 300):
            self.check("sellers_of", t.sellers_of(item_id), k.sellers_of(item_id))
            area = rng.choice(AREAS)
            self.check("sellers_of/area", t.sellers_of(item_id, area), k.sellers_of(item_id, area))
        merchants = sorted({int(n) for ids in t.buylists["npc_ids"] for n in ids})
        for npc_id in merchants:
            old = t.buylists_of(npc_id)
            self.check("buylists_of", [{"list_id": int(r.list_id), "item_id": int(r.item_id)} for r in old.itertuples()],
                       [{"list_id": r["list_id"], "item_id": r["item_id"]} for r in k.buylists_of(npc_id)])
            self.check("buylists_of.price", [float(p) for p in old["price"]], [r["price"] for r in k.buylists_of(npc_id)])
        q = t.quests
        for quest_id in q.index:
            row, new = q.loc[quest_id], k.quest(int(quest_id))
            for c in ("id", "name", "script", "source", "min_level", "repeatable"):
                v = row[c]
                self.check(f"quest.{c}", v.item() if hasattr(v, "item") else v, new[c])
            for c in ("start_npcs", "talk_npcs", "kill_npcs", "quest_items"):
                self.check(f"quest.{c}", [int(x) for x in row[c]], [int(x) for x in new[c]])
            self.check("quest.constants", [{"name": c["name"], "value": c["value"]} for c in row["constants"]],
                       [{"name": c["name"], "value": c["value"]} for c in new["constants"]])
            for html in list(row["htmls"])[:2]:
                self.check("quest_html", t.quest_html(int(quest_id), html["file"]), k.quest_html(int(quest_id), html["file"]))
        tree = t.skill_trees
        for class_id in sorted({int(c) for c in tree["class_id"].dropna()}):
            old = tree[tree["class_id"] == class_id]
            new = k.skill_tree(class_id)
            self.check("skill_tree", [(int(r.skill_id), int(r.skill_level), int(r.get_level), int(r.sp),
                                       bool(r.learned_by_npc)) for r in old.itertuples()],
                       [(r["skill_id"], r["skill_level"], r["get_level"], r["sp"], r["learned_by_npc"]) for r in new])
            self.check("skill_tree.items", [[(int(i["item_id"]), int(i["count"])) for i in (r if r is not None else [])]
                                            for r in old["items"]],
                       [[(int(i["item_id"]), int(i["count"])) for i in (r if r is not None else [])] for r in
                        (x["items"] for x in new)])
        self.check("trainers", [(int(r.npc_id), sorted(int(c) for c in r.class_ids)) for r in t.trainers.itertuples()],
                   [(r["npc_id"], sorted(r["class_ids"])) for r in k.trainers()])
        tp = t.teleports
        for npc_id in sorted({int(n) for n in tp["npc_id"]}):
            old = tp[tp["npc_id"] == npc_id]
            self.check("teleports_of", [(_na(r.type), _na(r.list_name), _na(r.name), int(r.fee_count))
                                        for r in old.itertuples()],
                       [(_na(r["type"]), _na(r["list_name"]), _na(r["name"]), r["fee_count"])
                        for r in k.teleports_of(npc_id)])

    def derived(self) -> None:
        from ..signs.catalog import SignsCatalog  # noqa: PLC0415
        from ..travel import gatekeeper_network  # noqa: PLC0415

        self.check("gatekeepers", gatekeeper_network(self.t), self.k.gatekeepers())
        self.check("signs_dungeons", SignsCatalog(self.t).dungeons, SignsCatalog(self.k).dungeons)


def latency(addr: str, n: int = 2000) -> dict:
    """Milliseconds a call takes: the client's cache emptied each time (the service's cache answers)."""
    client = KbClient(addr)
    rng = random.Random(addr)  # new spots for each address: not in the service's cache
    out = {}
    for name, call in (("npc_name", lambda i: client.call("npc_name", npc_id=20000 + i % 300)),
                       ("spawn_points", lambda i: client.call("spawn_points", npc_id=20000 + i % 300, area=None)),
                       ("dangerous/new", lambda i: client.call("dangerous", x=rng.uniform(-1e5, 1e5),
                                                               y=rng.uniform(0, 2.5e5), level=20, radius=1200.0))):
        times = []
        for i in range(n):
            client.cache.clear()
            started = time.perf_counter()
            call(i)
            times.append(1000 * (time.perf_counter() - started))
        times.sort()
        out[name] = {"p50": round(statistics.median(times), 3), "p99": round(times[int(0.99 * len(times))], 3),
                     "max": round(times[-1], 2)}
    client.close()
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=7)
    args = p.parse_args(argv)
    started = time.perf_counter()
    store = KbStore()
    store.preload()
    print(f"store ready in {time.perf_counter() - started:.1f} s")
    with tempfile.TemporaryDirectory() as d:
        server = KbServer(store, unix=Path(d) / "kb.sock", tcp=("127.0.0.1", 0))
        server.start()
        with mock.patch("l2_agent.kbservice.localref.CACHE_FILE", Path(d) / "ref.json"):
            k = Knowledge(client=KbClient(f"unix://{Path(d) / 'kb.sock'}"))
            par = Parity(k, KbTables())
            rng = random.Random(args.seed)
            for step in (par.items, par.npcs, lambda: par.places(rng), lambda: par.trade_quests_skills(rng),
                         par.derived):
                t0 = time.perf_counter()
                step()
                print(f"  {getattr(step, '__name__', 'step')}: {time.perf_counter() - t0:.1f} s")
        print(f"checked {sum(par.checked.values())} answers: " + ", ".join(f"{m} {n}" for m, n in par.checked.items()))
        print("\n".join(par.notes))
        print("PARITY OK" if not par.diffs else "DIFFERENCES:\n  " + "\n  ".join(par.diffs))
        for addr in (f"unix://{Path(d) / 'kb.sock'}", "tcp://%s:%d" % server.tcp):
            print(addr.split(":")[0], latency(addr))
        server.stop()


if __name__ == "__main__":
    main()
