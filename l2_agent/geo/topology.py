"""
Movement topology of a geodata area as the server walks it: from a layer, a step in a direction is allowed
when the layer's NSWE has that direction open, and lands on the neighbour's layer nearest in height (a step
up of more than 40 is refused). Finds one-way steps and pockets one can enter but not leave.
"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

from . import l2j
from .repair import DIRECTIONS

STEP_UP_LIMIT = 40


def graph(region: l2j.Region, box: tuple[int, int, int, int], band: tuple[int, int]):
    """Directed moves between (cx, cy, layer) nodes of the box (region cells) whose layer is in the z band."""
    cx0, cy0, cx1, cy1 = box
    edges: dict[tuple, list[tuple]] = defaultdict(list)
    nodes = []
    for cx in range(cx0, cx1):
        for cy in range(cy0, cy1):
            k = int(region.layers[cx, cy])
            for li in range(k):
                h = int(region.height[cx, cy, li])
                if not band[0] <= h <= band[1]:
                    continue
                node = (cx, cy, li)
                nodes.append(node)
                ns = int(region.nswe[cx, cy, li])
                for bit, dx, dy, _opp in DIRECTIONS:
                    if not ns & bit:
                        continue
                    a, b = cx + dx, cy + dy
                    if not (cx0 <= a < cx1 and cy0 <= b < cy1):
                        continue
                    n = int(region.layers[a, b])
                    if not n:
                        continue
                    hs = region.height[a, b, :n]
                    m = int(np.argmin(np.abs(hs - h)))
                    if int(hs[m]) - h > STEP_UP_LIMIT or not band[0] <= int(hs[m]) <= band[1]:
                        continue
                    edges[node].append((a, b, m))
    return nodes, edges


def one_way(nodes, edges) -> list[tuple]:
    """Steps A -> B where B cannot step back to A."""
    return [(u, v) for u in nodes for v in edges.get(u, []) if u not in edges.get(v, [])]


def traps(nodes, edges, max_size: int = 400) -> list[set]:
    """
    Pockets: groups of nodes reachable from outside that cannot reach any node outside the group (strongly
    connected components without an exit), at most ``max_size`` nodes (a large one is the main area).
    """
    index, low, stack, on, comps = {}, {}, [], set(), []
    counter = [0]
    import sys
    sys.setrecursionlimit(1_000_000)

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in edges.get(v, []):
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = set()
            while True:
                w = stack.pop()
                on.discard(w)
                comp.add(w)
                if w == v:
                    break
            comps.append(comp)

    for v in nodes:
        if v not in index:
            strong(v)
    comp_of = {v: i for i, c in enumerate(comps) for v in c}
    has_exit = [False] * len(comps)
    has_entry = [False] * len(comps)
    for u in nodes:
        for v in edges.get(u, []):
            if comp_of.get(v) is not None and comp_of[u] != comp_of[v]:
                has_exit[comp_of[u]] = True
                has_entry[comp_of[v]] = True
    return [c for i, c in enumerate(comps) if has_entry[i] and not has_exit[i] and len(c) <= max_size]


def _areas(region: l2j.Region):
    """
    The layers of a whole region as arrays ``cx, cy, height``, the steps between them as arrays of indices ``u, v``
    and for every layer the number of its area: layers one can walk between both ways.
    """
    k = region.height.shape[2]
    valid = np.arange(k)[None, None, :] < region.layers[:, :, None]
    height = np.where(valid, region.height, 1 << 20).astype(np.int32)
    number = np.full(valid.shape, -1, np.int64)
    number[valid] = np.arange(int(valid.sum()))
    cx, cy, li = np.nonzero(valid)
    h, ns = height[valid], region.nswe[valid]
    sources, targets = [], []
    for bit, dx, dy, _opp in DIRECTIONS:
        a, b = cx + dx, cy + dy
        u = np.nonzero((ns & bit > 0) & (a >= 0) & (b >= 0) & (a < l2j.REGION_CELLS) & (b < l2j.REGION_CELLS))[0]
        hs = height[a[u], b[u]]
        m = np.abs(hs - h[u, None]).argmin(1)
        good = hs[np.arange(len(u)), m] - h[u] <= STEP_UP_LIMIT
        sources.append(u[good])
        targets.append(number[a[u], b[u], m][good])
    u, v = np.concatenate(sources), np.concatenate(targets)
    _n, comp = connected_components(csr_matrix((np.ones(len(u), np.int8), (u, v)), (len(h), len(h))), connection="strong")
    return cx, cy, h, u, v, comp


def added_apart(before: l2j.Region, after: l2j.Region, min_size: int = 400) -> set[tuple[int, int, int]]:
    """
    The layers (cx, cy, height) of ``after`` that ``before`` does not have and that one cannot walk to and back from:
    their area holds fewer than ``min_size`` layers of ``before``. Such floor lies behind the rock a cave is lined with.
    """
    cx, cy, h, _u, _v, comp = _areas(after)
    k = np.arange(before.height.shape[2])[None, :] < before.layers[cx, cy][:, None]
    old = ((before.height[cx, cy] == h[:, None]) & k).any(1)
    apart = ~old & (np.bincount(comp, weights=old)[comp] < min_size)
    return set(zip(cx[apart].tolist(), cy[apart].tolist(), h[apart].tolist()))


def region_pockets(region: l2j.Region, max_size: int = 400) -> list[set[tuple[int, int, int]]]:
    """The pockets (see ``traps``) of a whole region as sets of (cx, cy, height)."""
    cx, cy, h, u, v, comp = _areas(region)
    n = int(comp.max(initial=-1)) + 1
    across = comp[u] != comp[v]
    entry, leave = np.zeros(n, bool), np.zeros(n, bool)
    leave[comp[u[across]]] = True
    entry[comp[v[across]]] = True
    pocket = entry & ~leave & (np.bincount(comp, minlength=n) <= max_size)
    out: dict[int, set] = defaultdict(set)
    for node in np.nonzero(pocket[comp])[0]:
        out[int(comp[node])].add((int(cx[node]), int(cy[node]), int(h[node])))
    return list(out.values())


def close_pockets(region: l2j.Region, box: tuple[int, int, int, int], band: tuple[int, int], rounds: int = 20) -> dict[str, int]:
    """
    Close the steps into every pocket (clear the direction bit on the outside layer), repeating while
    closing them leaves new pockets: a character can then no longer walk into a place it cannot leave.
    """
    closed = pockets_total = 0
    for _ in range(rounds):
        nodes, edges = graph(region, box, band)
        pockets = traps(nodes, edges)
        if not pockets:
            break
        pockets_total += len(pockets)
        inside = {v for p in pockets for v in p}
        for u in nodes:
            if u in inside:
                continue
            for v in edges.get(u, []):
                if v in inside:
                    bit = next(b for b, dx, dy, _o in DIRECTIONS if (u[0] + dx, u[1] + dy) == (v[0], v[1]))
                    region.nswe[u[0], u[1], u[2]] &= ~bit
                    closed += 1
    return {"pockets": pockets_total, "steps_closed": closed}
