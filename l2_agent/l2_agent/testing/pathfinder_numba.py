"""
The former numba A* (``l2_agent/_astar.c`` replaced it): kept as the reference of the parity test, never in the agent.

A node is a layer of a cell. A step goes to one of the eight neighbours, onto the layer nearest in height, under the
checks of the server's ``GeoEngine.canMoveToTarget``: the cell must be open in that direction, a diagonal needs both
cells round the corner open too, and the ground may rise at most ``max_climb``. On top of that the agent takes no deep
drops and never walks into the water. Cells that are not open on all sides cost extra: the server refuses a straight
walk over them (``AvoidObstructedPathNodes``), so a route through the open is worth a longer way.

The regions come as three lists (layers, heights, nswe) and a grid that says which list entry holds which region; the
arrays stay in the shared memory map and only the cells the search looks at are read.
"""

from __future__ import annotations

import heapq

import numpy as np
from numba import njit

EAST, WEST, SOUTH, NORTH = 1, 2, 4, 8
OPEN = 15
#: extra cost (cells) of a cell that is not open on all sides
TIGHT_COST = 4.0
#: extra cost (cells) of a cell right at an aggressive monster, falling to 0 at the edge of its sight
DANGER_COST = 8.0
#: swimming costs this much more a cell: it is slow and the breath lasts for some 50 s, so only where the dry way is far
WET_COST = 6.0
#: cells of one click while swimming: the server cuts longer ones short (700 units)
SWIM_LEG = 40
#: how much the search trusts the straight distance: above 1 it is faster (1.4: 2-5 times, the ways 2-10 % longer at
GREED = 1.4
#: after the search got near the goal it may look at this many more nodes for the goal itself (shut in by a counter)
NEAR_BUDGET = 60000
DX = (1, -1, 0, 0, 1, 1, -1, -1)
DY = (0, 0, 1, -1, 1, -1, 1, -1)


@njit(cache=True, nogil=True)
def nearest(regs, cx, cy, z):
    """(layer, height, nswe) of the layer of the cell nearest to ``z``; layer -1 off the map."""
    layers, height, nswe, grid, gx0, gy0 = regs
    rx, ry = (cx >> 11) - gx0, (cy >> 11) - gy0
    if rx < 0 or ry < 0 or rx >= grid.shape[0] or ry >= grid.shape[1] or grid[rx, ry] < 0:
        return -1, 0, 0
    r = grid[rx, ry]
    lx, ly = cx & 2047, cy & 2047
    n = int(layers[r][lx, ly])
    if n == 0:
        return -1, 0, 0
    hs = height[r]
    best, best_d = 0, abs(int(hs[lx, ly, 0]) - z)
    for i in range(1, n):
        d = abs(int(hs[lx, ly, i]) - z)
        if d < best_d:
            best, best_d = i, d
    return best, int(hs[lx, ly, best]), int(nswe[r][lx, ly, best])


@njit(cache=True, nogil=True)
def is_wet(water, cx, cy, z):
    """Whether the spot is inside a water zone. Zones: (kind, x0, x1, y0, y1, z0, z1, radius, first, last node)."""
    zones, nodes = water
    x, y = cx * 16 + 8, cy * 16 + 8
    for i in range(zones.shape[0]):
        q = zones[i]
        if z < q[5] or z > q[6] or x < q[1] or x > q[2] or y < q[3] or y > q[4]:
            continue
        if q[0] == 0:
            return True
        if q[0] == 1:
            dx, dy = x - nodes[q[8], 0], y - nodes[q[8], 1]
            if dx * dx + dy * dy <= q[7] * q[7]:
                return True
            continue
        inside = False
        j = q[9] - 1
        for k in range(q[8], q[9]):
            ax, ay, bx, by = nodes[j, 0], nodes[j, 1], nodes[k, 0], nodes[k, 1]
            if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
                inside = not inside
            j = k
        if inside:
            return True
    return False


@njit(cache=True, nogil=True)
def step(regs, cx, cy, z, nswe, dx, dy, max_climb, max_drop):
    """(layer, height, nswe) after a step, layer -1 when the server (or a deep drop) forbids it."""
    out = 0
    if dx > 0:
        out |= EAST
    elif dx < 0:
        out |= WEST
    if dy > 0:
        out |= SOUTH
    elif dy < 0:
        out |= NORTH
    if nswe & out != out:
        return -1, 0, 0
    if dx != 0 and dy != 0:
        ew, ns = out & (EAST | WEST), out & (SOUTH | NORTH)
        la, _, na = nearest(regs, cx, cy + dy, z)
        lb, _, nb = nearest(regs, cx + dx, cy, z)
        if la < 0 or lb < 0 or not na & ew or not nb & ns:
            return -1, 0, 0
    layer, h, n = nearest(regs, cx + dx, cy + dy, z)
    if layer < 0 or h - z > max_climb or z - h > max_drop:
        return -1, 0, 0
    return layer, h, n


@njit(cache=True, nogil=True)
def peril(danger, cx, cy, z):
    """Extra cost of a cell in sight of aggressive monsters. ``danger``: (cell x, cell y, height, range in cells)."""
    out = 0.0
    for i in range(danger.shape[0]):
        dx, dy, r = cx - danger[i, 0], cy - danger[i, 1], danger[i, 3]
        d = dx * dx + dy * dy
        if d < r * r and abs(z - danger[i, 2]) < 300:
            out = max(out, DANGER_COST * (1.0 - np.sqrt(d) / r))
    return out


@njit(cache=True, nogil=True)
def exposure(danger, x0, y0, x1, y1, z):
    """What ``peril`` adds up to on the straight way between two cells."""
    n = max(abs(x1 - x0), abs(y1 - y0))
    out = 0.0
    for i in range(1, n + 1):
        out += peril(danger, x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n, z)
    return out


@njit(cache=True, nogil=True)
def line(regs, water, x0, y0, z0, x1, y1, max_climb, max_drop, strict, swim=False):
    """
    Height at the end of a straight walk from cell to cell along the server's own line (``GridLineIterator2D``), or
    -99999 when it is blocked. ``strict``: every cell after the first must be open on all sides, as the server wants it
    for a walk without its own path search. ``swim``: the walk may lead into the water.
    """
    layer, z, nswe = nearest(regs, x0, y0, z0)
    if layer < 0:
        return -99999
    ax, ay = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (x1 > x0) - (x1 < x0), (y1 > y0) - (y1 < y0)
    steep = ay > ax
    err = max(ax, ay) // 2
    x, y = x0, y0
    wet = is_wet(water, x, y, z)
    while x != x1 or y != y1:
        dx, dy = 0, 0
        if steep:
            dy = sy
            err -= ax
            if err < 0:
                dx = sx
                err += ay
        else:
            dx = sx
            err -= ay
            if err < 0:
                dy = sy
                err += ax
        layer, h, n = step(regs, x, y, z, nswe, dx, dy, max_climb, max_drop)
        if layer < 0 or (strict and n != OPEN):
            return -99999
        x, y, z, nswe = x + dx, y + dy, h, n
        w = is_wet(water, x, y, z)
        if w and not wet and not swim:
            return -99999
        wet = w
    return z


@njit(cache=True, nogil=True)
def _slot(keys, key):
    mask = keys.shape[0] - 1
    i = ((key * 0x9E3779B97F4A7C1) >> 20) & mask
    while keys[i] != -1 and keys[i] != key:
        i = (i + 1) & mask
    return i


@njit(cache=True, nogil=True)
def search(regs, water, danger, sx, sy, sz, gx, gy, gz, box, goal_cells, max_climb, max_drop, bits):
    """
    The cells of the way, an array (n, 3) of cell x, cell y, height, and a status: 1 found, 0 no way, -1 the table of
    nodes (``2**bits``) is too small. ``box``: (x0, y0, x1, y1), the cells the search may use.
    """
    size = 1 << bits
    empty = np.zeros((0, 3), np.int32)
    bx, by, ex, ey = box
    layer, z, nswe = nearest(regs, sx, sy, sz)
    if layer < 0:
        return empty, 0
    glayer, gh, _ = nearest(regs, gx, gy, gz)
    keys = np.full(size, -1, np.int64)
    cost = np.empty(size, np.float32)
    parent = np.empty(size, np.int32)
    info = np.empty(size, np.int32)  # height << 5 | closed << 4 | nswe
    w = ex - bx
    key = (np.int64(sy - by) * w + (sx - bx)) * 64 + layer
    i = _slot(keys, key)
    keys[i], cost[i], parent[i], info[i] = key, 0.0, -1, (z << 5) | nswe
    heap = [(np.float32(0.0), np.int32(i))]
    used, near_left = 1, NEAR_BUDGET
    best, best_d, best_h = -1, 1 << 30, 1 << 30
    while heap:
        _, i = heapq.heappop(heap)
        if info[i] & 16:
            continue
        info[i] |= 16
        key = keys[i]
        layer = key & 63
        cell = key >> 6
        cx, cy = int(cell % w) + bx, int(cell // w) + by
        z, nswe = int(info[i]) >> 5, int(info[i]) & 15
        d = (cx - gx) ** 2 + (cy - gy) ** 2
        if d <= goal_cells * goal_cells:
            dh = abs(z - gh if glayer >= 0 else z - gz)
            if dh <= 200 and (d < best_d or (d == best_d and dh < best_h)):
                best, best_d, best_h = int(i), d, dh
            if d == 0 and (glayer < 0 or z == gh):
                best = int(i)
                break
        if best >= 0:
            near_left -= 1
            if near_left <= 0:
                break
        risk = peril(danger, cx, cy, z) if danger.shape[0] else 0.0
        for m in range(8):
            dx, dy = DX[m], DY[m]
            nx, ny = cx + dx, cy + dy
            if nx < bx or ny < by or nx >= ex or ny >= ey:
                continue
            nl, h, n = step(regs, cx, cy, z, nswe, dx, dy, max_climb, max_drop)
            if nl < 0:
                continue
            nkey = (np.int64(ny - by) * w + (nx - bx)) * 64 + nl
            j = _slot(keys, nkey)
            if keys[j] == nkey and info[j] & 16:
                continue
            c = cost[i] + (1.41421 if m >= 4 else 1.0) + abs(h - z) / 32.0 + risk
            if n != OPEN:
                c += TIGHT_COST
            if is_wet(water, nx, ny, h):
                c += WET_COST
            if keys[j] == nkey:
                if c >= cost[j]:
                    continue
            else:
                used += 1
                if used > size * 0.7:
                    return empty, -1
                keys[j] = nkey
                info[j] = (h << 5) | n
            cost[j], parent[j] = c, i
            ax, ay = abs(nx - gx), abs(ny - gy)
            far = max(ax, ay) + 0.41421 * min(ax, ay)
            heapq.heappush(heap, (np.float32(c + GREED * far), np.int32(j)))
    if best < 0:
        return empty, 0
    n = 0
    i = best
    while i >= 0:
        n += 1
        i = parent[i]
    way = np.empty((n, 3), np.int32)
    i = best
    while i >= 0:
        n -= 1
        cell = keys[i] >> 6
        way[n, 0], way[n, 1], way[n, 2] = cell % w + bx, cell // w + by, info[i] >> 5
        i = parent[i]
    return way, 1


@njit(cache=True, nogil=True)
def turns(regs, water, danger, way, max_climb, max_drop, longest):
    """Indices into ``way`` of the turn points: each is in a straight walk of the one before (``longest`` cells)."""
    out = []
    i, last = 0, way.shape[0] - 1
    risk = np.zeros(way.shape[0])  # adds up along the way: a short cut must not lead closer to the monsters
    if danger.shape[0]:
        for k in range(1, way.shape[0]):
            risk[k] = risk[k - 1] + peril(danger, way[k, 0], way[k, 1], way[k, 2])
    wets = np.zeros(way.shape[0], np.int64)
    for k in range(way.shape[0]):
        wets[k] = (wets[k - 1] if k else 0) + is_wet(water, way[k, 0], way[k, 1], way[k, 2])
    while i < last:
        pick = i + 1
        for strict in (True, False):
            # The farthest cell in a straight walk; not every nearer one need be, so a miss is no reason to stop.
            reach = min(last, i + longest)
            j, misses = i + 2, 0
            while j <= reach and misses < 24:
                swims = wets[j] > wets[i]
                if swims and j - i > SWIM_LEG:
                    break
                end = line(regs, water, way[i, 0], way[i, 1], way[i, 2], way[j, 0], way[j, 1], max_climb, max_drop,
                           strict, swims)
                if end == way[j, 2] and (danger.shape[0] == 0 or exposure(
                        danger, way[i, 0], way[i, 1], way[j, 0], way[j, 1], way[j, 2]) <= 1.15 * (risk[j] - risk[i]) + 10):
                    pick, misses = j, 0
                else:
                    misses += 1
                j += 1
            if pick > i + 1:
                break
        out.append(pick)
        i = pick
    return out
