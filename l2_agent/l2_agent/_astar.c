/*
 * The compiled part of the path finding: A* over the cells of the geodata with the server's own movement rules.
 * Plain C over the arrays the agent maps (no Python headers): built by l2_agent/pathfinder.py with the system's cc and
 * called through ctypes. Line by line the former numba code (l2_agent/testing/pathfinder_numba.py): the same
 * arithmetic, in the same order and the same precisions, so the ways are the same cells.
 *
 * A node is a layer of a cell. A step goes to one of the eight neighbours, onto the layer nearest in height, under
 * the checks of the server's GeoEngine.canMoveToTarget: the cell must be open in that direction, a diagonal needs
 * both cells round the corner open too, and the ground may rise at most max_climb. On top of that the agent takes no
 * deep drops and never walks into the water. Cells that are not open on all sides cost extra: the server refuses a
 * straight walk over them (AvoidObstructedPathNodes), so a route through the open is worth a longer way.
 */

#include <math.h>
#include <stdint.h>
#include <stdlib.h>

#define EAST 1
#define WEST 2
#define SOUTH 4
#define NORTH 8
#define OPEN 15
#define TIGHT_COST 4.0     /* extra cost (cells) of a cell that is not open on all sides */
#define DANGER_COST 8.0    /* extra cost of a cell right at an aggressive monster, 0 at the edge of its sight */
#define WET_COST 6.0       /* swimming costs this much more a cell */
#define SWIM_LEG 40        /* cells of one click while swimming */
#define GREED 1.4          /* how much the search trusts the straight distance */
#define NEAR_BUDGET 60000  /* nodes looked at for the goal itself after the search got near it */
#define BLOCKED (-99999)
#define REGION_SIDE 2048

static const int DX[8] = {1, -1, 0, 0, 1, 1, -1, -1};
static const int DY[8] = {0, 0, 1, -1, 1, -1, 1, -1};

/* The regions of a box: per region the three arrays (layers [2048][2048], height and nswe [2048][2048][k]). */
typedef struct {
    const uint8_t *const *layers;
    const int16_t *const *height;
    const uint8_t *const *nswe;
    const int64_t *depth; /* k of each region */
    const int64_t *grid;  /* [gw][gh]: the region's entry, -1 none */
    int64_t gw, gh, gx0, gy0;
} Regs;

/* Water zones: rows of (kind, x0, x1, y0, y1, z0, z1, radius, first node, last node); nodes: rows of (x, y). */
typedef struct {
    const int64_t *zones;
    int64_t count;
    const int64_t *nodes;
} Water;

/* Aggressive monsters: rows of (cell x, cell y, height, range in cells). */
typedef struct {
    const double *rows;
    int64_t count;
} Danger;

static inline int64_t iabs(int64_t v) { return v < 0 ? -v : v; }
static inline int64_t imax(int64_t a, int64_t b) { return a > b ? a : b; }
static inline int64_t imin(int64_t a, int64_t b) { return a < b ? a : b; }

/* (layer, height, nswe) of the layer of the cell nearest to z; layer -1 off the map. */
int64_t astar_nearest(const Regs *g, int64_t cx, int64_t cy, int64_t z, int64_t *h_out, int64_t *n_out) {
    int64_t rx = (cx >> 11) - g->gx0, ry = (cy >> 11) - g->gy0;
    *h_out = 0;
    *n_out = 0;
    if (rx < 0 || ry < 0 || rx >= g->gw || ry >= g->gh || g->grid[rx * g->gh + ry] < 0) return -1;
    int64_t r = g->grid[rx * g->gh + ry];
    int64_t lx = cx & 2047, ly = cy & 2047;
    int64_t cell = lx * REGION_SIDE + ly, k = g->depth[r];
    int64_t n = imin(g->layers[r][cell], k); /* never past the layers the array has */
    if (n == 0) return -1;
    const int16_t *hs = g->height[r] + cell * k;
    int64_t best = 0, best_d = iabs((int64_t)hs[0] - z);
    for (int64_t i = 1; i < n; i++) {
        int64_t d = iabs((int64_t)hs[i] - z);
        if (d < best_d) {
            best = i;
            best_d = d;
        }
    }
    *h_out = hs[best];
    *n_out = g->nswe[r][cell * k + best];
    return best;
}

/* Whether the spot is inside a water zone. */
int astar_is_wet(const Water *w, int64_t cx, int64_t cy, int64_t z) {
    int64_t x = cx * 16 + 8, y = cy * 16 + 8;
    for (int64_t i = 0; i < w->count; i++) {
        const int64_t *q = w->zones + i * 10;
        if (z < q[5] || z > q[6] || x < q[1] || x > q[2] || y < q[3] || y > q[4]) continue;
        if (q[0] == 0) return 1;
        if (q[0] == 1) {
            int64_t dx = x - w->nodes[q[8] * 2], dy = y - w->nodes[q[8] * 2 + 1];
            if (dx * dx + dy * dy <= q[7] * q[7]) return 1;
            continue;
        }
        int inside = 0;
        int64_t j = q[9] - 1;
        for (int64_t k = q[8]; k < q[9]; k++) {
            int64_t ax = w->nodes[j * 2], ay = w->nodes[j * 2 + 1], bx = w->nodes[k * 2], by = w->nodes[k * 2 + 1];
            if ((ay > y) != (by > y) && (double)x < (double)ax + (double)((y - ay) * (bx - ax)) / (double)(by - ay))
                inside = !inside;
            j = k;
        }
        if (inside) return 1;
    }
    return 0;
}

/* (layer, height, nswe) after a step, layer -1 when the server (or a deep drop) forbids it. */
static int64_t step(const Regs *g, int64_t cx, int64_t cy, int64_t z, int64_t nswe, int64_t dx, int64_t dy,
                    int64_t max_climb, int64_t max_drop, int64_t *h_out, int64_t *n_out) {
    int64_t out = 0, h, n;
    *h_out = 0;
    *n_out = 0;
    if (dx > 0) out |= EAST;
    else if (dx < 0) out |= WEST;
    if (dy > 0) out |= SOUTH;
    else if (dy < 0) out |= NORTH;
    if ((nswe & out) != out) return -1;
    if (dx != 0 && dy != 0) {
        int64_t ew = out & (EAST | WEST), ns = out & (SOUTH | NORTH), ha, na, hb, nb;
        int64_t la = astar_nearest(g, cx, cy + dy, z, &ha, &na);
        int64_t lb = astar_nearest(g, cx + dx, cy, z, &hb, &nb);
        if (la < 0 || lb < 0 || !(na & ew) || !(nb & ns)) return -1;
    }
    int64_t layer = astar_nearest(g, cx + dx, cy + dy, z, &h, &n);
    if (layer < 0 || h - z > max_climb || z - h > max_drop) return -1;
    *h_out = h;
    *n_out = n;
    return layer;
}

/* Extra cost of a spot in sight of aggressive monsters. */
double astar_peril(const Danger *d, double cx, double cy, double z) {
    double out = 0.0;
    for (int64_t i = 0; i < d->count; i++) {
        const double *q = d->rows + i * 4;
        double dx = cx - q[0], dy = cy - q[1], r = q[3];
        double dd = dx * dx + dy * dy;
        if (dd < r * r && fabs(z - q[2]) < 300) {
            double v = DANGER_COST * (1.0 - sqrt(dd) / r);
            if (v > out) out = v;
        }
    }
    return out;
}

/* What peril adds up to on the straight way between two cells. */
double astar_exposure(const Danger *d, int64_t x0, int64_t y0, int64_t x1, int64_t y1, int64_t z) {
    int64_t n = imax(iabs(x1 - x0), iabs(y1 - y0));
    double out = 0.0;
    for (int64_t i = 1; i < n + 1; i++)
        out += astar_peril(d, (double)x0 + (double)((x1 - x0) * i) / (double)n,
                           (double)y0 + (double)((y1 - y0) * i) / (double)n, (double)z);
    return out;
}

/* Height at the end of a straight walk from cell to cell along the server's own line (GridLineIterator2D), or
 * BLOCKED. strict: every cell after the first must be open on all sides. swim: the walk may lead into the water. */
int64_t astar_line(const Regs *g, const Water *w, int64_t x0, int64_t y0, int64_t z0, int64_t x1, int64_t y1,
                   int64_t max_climb, int64_t max_drop, int strict, int swim) {
    int64_t z, nswe;
    int64_t layer = astar_nearest(g, x0, y0, z0, &z, &nswe);
    if (layer < 0) return BLOCKED;
    int64_t ax = iabs(x1 - x0), ay = iabs(y1 - y0);
    int64_t sx = (x1 > x0) - (x1 < x0), sy = (y1 > y0) - (y1 < y0);
    int steep = ay > ax;
    int64_t err = imax(ax, ay) / 2;
    int64_t x = x0, y = y0;
    int wet = astar_is_wet(w, x, y, z);
    while (x != x1 || y != y1) {
        int64_t dx = 0, dy = 0, h, n;
        if (steep) {
            dy = sy;
            err -= ax;
            if (err < 0) {
                dx = sx;
                err += ay;
            }
        } else {
            dx = sx;
            err -= ay;
            if (err < 0) {
                dy = sy;
                err += ax;
            }
        }
        layer = step(g, x, y, z, nswe, dx, dy, max_climb, max_drop, &h, &n);
        if (layer < 0 || (strict && n != OPEN)) return BLOCKED;
        x += dx;
        y += dy;
        z = h;
        nswe = n;
        int now = astar_is_wet(w, x, y, z);
        if (now && !wet && !swim) return BLOCKED;
        wet = now;
    }
    return z;
}

/* Where an attack order ends that goes straight from a to b (world units): 1 when it gets there, 0 when the server stops
 * it on the way, -1 without ground at the start; the last place and its height into last. An attacker gets no way
 * around: every tick the server looks one tick of its run ahead (stride) and stops it before the first cell that is not
 * open on all sides (Creature.updatePosition, GeoEngine.canMoveToTarget with AvoidObstructedPathNodes). */
int astar_last_free(const Regs *g, const Water *w, double ax, double ay, int64_t az, double bx, double by, double stride,
                    int64_t max_climb, int64_t max_drop, int64_t *last) {
    int64_t z, nswe;
    last[0] = (int64_t)ax;
    last[1] = (int64_t)ay;
    last[2] = az;
    if (astar_nearest(g, last[0] >> 4, last[1] >> 4, az, &z, &nswe) < 0) return -1;
    last[2] = z;
    double dx = bx - ax, dy = by - ay, far = sqrt(dx * dx + dy * dy);
    for (double gone = 0.0; gone < far;) {
        gone = gone + stride < far ? gone + stride : far;
        int64_t x = (int64_t)(ax + dx * gone / far), y = (int64_t)(ay + dy * gone / far);
        int64_t end = astar_line(g, w, last[0] >> 4, last[1] >> 4, last[2], x >> 4, y >> 4, max_climb, max_drop, 1, 0);
        if (end == BLOCKED) return 0;
        last[0] = x;
        last[1] = y;
        last[2] = end;
    }
    return 1;
}

/* -- the search ----------------------------------------------------------------------------------------------- */

static inline int64_t slot(const int64_t *keys, int64_t mask, int64_t key) {
    /* numba's int64 product wraps; so does the unsigned one, and the shift is the arithmetic one */
    int64_t i = ((int64_t)((uint64_t)key * 0x9E3779B97F4A7C1ULL) >> 20) & mask;
    while (keys[i] != -1 && keys[i] != key) i = (i + 1) & mask;
    return i;
}

typedef struct {
    float f;
    int32_t i;
} Entry;

/* heapq's order: by the cost, then by the node */
static inline int less(Entry a, Entry b) { return a.f < b.f || (a.f == b.f && a.i < b.i); }

typedef struct {
    Entry *items;
    int64_t size, cap;
} Heap;

static int heap_push(Heap *h, Entry e) {
    if (h->size == h->cap) {
        int64_t cap = h->cap ? h->cap * 2 : 1024;
        Entry *items = realloc(h->items, (size_t)cap * sizeof(Entry));
        if (!items) return 0;
        h->items = items;
        h->cap = cap;
    }
    int64_t k = h->size++;
    while (k > 0) {
        int64_t p = (k - 1) >> 1;
        if (!less(e, h->items[p])) break;
        h->items[k] = h->items[p];
        k = p;
    }
    h->items[k] = e;
    return 1;
}

static Entry heap_pop(Heap *h) {
    Entry top = h->items[0], last = h->items[--h->size];
    int64_t k = 0, n = h->size;
    while (1) {
        int64_t c = 2 * k + 1;
        if (c >= n) break;
        if (c + 1 < n && less(h->items[c + 1], h->items[c])) c++;
        if (!less(h->items[c], last)) break;
        h->items[k] = h->items[c];
        k = c;
    }
    if (n) h->items[k] = last;
    return top;
}

/* The cells of the way (cell x, cell y, height) into *way_out (n_out of them, free with astar_free), and a status:
 * 1 found, 0 no way, -1 the table of nodes (2**bits) is too small, -2 out of memory. box: x0, y0, x1, y1, the cells
 * the search may use. */
int astar_search(const Regs *g, const Water *wt, const Danger *dg, int64_t sx, int64_t sy, int64_t sz, int64_t gx,
                 int64_t gy, int64_t gz, const int64_t *box, int64_t goal_cells, int64_t max_climb,
                 int64_t max_drop, int64_t bits, int32_t **way_out, int64_t *n_out) {
    int64_t size = (int64_t)1 << bits, mask = size - 1;
    int64_t bx = box[0], by = box[1], ex = box[2], ey = box[3];
    int64_t z, nswe, gh, gn;
    *way_out = NULL;
    *n_out = 0;
    int64_t layer = astar_nearest(g, sx, sy, sz, &z, &nswe);
    if (layer < 0) return 0;
    int64_t glayer = astar_nearest(g, gx, gy, gz, &gh, &gn);
    int64_t *keys = malloc((size_t)size * sizeof(int64_t));
    float *cost = malloc((size_t)size * sizeof(float));
    int32_t *parent = malloc((size_t)size * sizeof(int32_t));
    int32_t *info = malloc((size_t)size * sizeof(int32_t)); /* height << 5 | closed << 4 | nswe */
    Heap heap = {0};
    int status = 0;
    if (!keys || !cost || !parent || !info) {
        status = -2;
        goto done;
    }
    for (int64_t k = 0; k < size; k++) keys[k] = -1;
    int64_t w = ex - bx;
    int64_t key = ((sy - by) * w + (sx - bx)) * 64 + layer;
    int64_t i = slot(keys, mask, key);
    keys[i] = key;
    cost[i] = 0.0f;
    parent[i] = -1;
    info[i] = (int32_t)(z * 32) | (int32_t)nswe;
    if (!heap_push(&heap, (Entry){0.0f, (int32_t)i})) {
        status = -2;
        goto done;
    }
    int64_t used = 1, near_left = NEAR_BUDGET;
    int64_t best = -1, best_d = (int64_t)1 << 30, best_h = (int64_t)1 << 30;
    while (heap.size) {
        i = heap_pop(&heap).i;
        if (info[i] & 16) continue;
        info[i] |= 16;
        key = keys[i];
        int64_t cell = key >> 6;
        int64_t cx = cell % w + bx, cy = cell / w + by;
        z = info[i] >> 5;
        nswe = info[i] & 15;
        int64_t d = (cx - gx) * (cx - gx) + (cy - gy) * (cy - gy);
        if (d <= goal_cells * goal_cells) {
            int64_t dh = iabs(glayer >= 0 ? z - gh : z - gz);
            if (dh <= 200 && (d < best_d || (d == best_d && dh < best_h))) {
                best = i;
                best_d = d;
                best_h = dh;
            }
            if (d == 0 && (glayer < 0 || z == gh)) {
                best = i;
                break;
            }
        }
        if (best >= 0) {
            near_left -= 1;
            if (near_left <= 0) break;
        }
        double risk = dg->count ? astar_peril(dg, (double)cx, (double)cy, (double)z) : 0.0;
        for (int m = 0; m < 8; m++) {
            int64_t dx = DX[m], dy = DY[m];
            int64_t nx = cx + dx, ny = cy + dy, h, n;
            if (nx < bx || ny < by || nx >= ex || ny >= ey) continue;
            int64_t nl = step(g, cx, cy, z, nswe, dx, dy, max_climb, max_drop, &h, &n);
            if (nl < 0) continue;
            int64_t nkey = ((ny - by) * w + (nx - bx)) * 64 + nl;
            int64_t j = slot(keys, mask, nkey);
            if (keys[j] == nkey && (info[j] & 16)) continue;
            double c = (double)cost[i] + (m >= 4 ? 1.41421 : 1.0) + (double)iabs(h - z) / 32.0 + risk;
            if (n != OPEN) c += TIGHT_COST;
            if (astar_is_wet(wt, nx, ny, h)) c += WET_COST;
            if (keys[j] == nkey) {
                if (c >= (double)cost[j]) continue;
            } else {
                used += 1;
                if ((double)used > (double)size * 0.7) {
                    status = -1;
                    goto done;
                }
                keys[j] = nkey;
                info[j] = (int32_t)(h * 32) | (int32_t)n;
            }
            cost[j] = (float)c;
            parent[j] = (int32_t)i;
            int64_t ax = iabs(nx - gx), ay = iabs(ny - gy);
            double far = (double)imax(ax, ay) + 0.41421 * (double)imin(ax, ay);
            if (!heap_push(&heap, (Entry){(float)(c + GREED * far), (int32_t)j})) {
                status = -2;
                goto done;
            }
        }
    }
    if (best < 0) {
        status = 0;
        goto done;
    }
    int64_t n = 0;
    for (i = best; i >= 0; i = parent[i]) n++;
    int32_t *way = malloc((size_t)n * 3 * sizeof(int32_t));
    if (!way) {
        status = -2;
        goto done;
    }
    *n_out = n;
    for (i = best; i >= 0; i = parent[i]) {
        n -= 1;
        int64_t cell = keys[i] >> 6;
        way[n * 3] = (int32_t)(cell % w + bx);
        way[n * 3 + 1] = (int32_t)(cell / w + by);
        way[n * 3 + 2] = info[i] >> 5;
    }
    *way_out = way;
    status = 1;
done:
    free(keys);
    free(cost);
    free(parent);
    free(info);
    free(heap.items);
    return status;
}

/* Indices into way (n rows of cell x, cell y, height) of the turn points, into out (room for n): each is in a
 * straight walk of the one before (longest cells). Returns how many; -2 out of memory. */
int64_t astar_turns(const Regs *g, const Water *wt, const Danger *dg, const int32_t *way, int64_t n,
                    int64_t max_climb, int64_t max_drop, int64_t longest, int64_t *out) {
    int64_t count = 0, i = 0, last = n - 1;
    double *risk = calloc((size_t)(n ? n : 1), sizeof(double)); /* a short cut must not lead closer to the monsters */
    int64_t *wets = calloc((size_t)(n ? n : 1), sizeof(int64_t));
    if (!risk || !wets) {
        free(risk);
        free(wets);
        return -2;
    }
    if (dg->count)
        for (int64_t k = 1; k < n; k++)
            risk[k] = risk[k - 1] + astar_peril(dg, way[k * 3], way[k * 3 + 1], way[k * 3 + 2]);
    for (int64_t k = 0; k < n; k++)
        wets[k] = (k ? wets[k - 1] : 0) + astar_is_wet(wt, way[k * 3], way[k * 3 + 1], way[k * 3 + 2]);
    while (i < last) {
        int64_t pick = i + 1;
        for (int strict = 1; strict >= 0; strict--) {
            /* the farthest cell in a straight walk; not every nearer one need be, so a miss is no reason to stop */
            int64_t reach = imin(last, i + longest);
            int64_t j = i + 2, misses = 0;
            while (j <= reach && misses < 24) {
                int swims = wets[j] > wets[i];
                if (swims && j - i > SWIM_LEG) break;
                int64_t end = astar_line(g, wt, way[i * 3], way[i * 3 + 1], way[i * 3 + 2], way[j * 3],
                                         way[j * 3 + 1], max_climb, max_drop, strict, swims);
                if (end == way[j * 3 + 2] &&
                    (dg->count == 0 || astar_exposure(dg, way[i * 3], way[i * 3 + 1], way[j * 3], way[j * 3 + 1],
                                                      way[j * 3 + 2]) <= 1.15 * (risk[j] - risk[i]) + 10)) {
                    pick = j;
                    misses = 0;
                } else {
                    misses += 1;
                }
                j += 1;
            }
            if (pick > i + 1) break;
        }
        out[count++] = pick;
        i = pick;
    }
    free(risk);
    free(wets);
    return count;
}

/* The ways from a cell to every cell within radius (cells along an axis) at once: for the cell (x, y) of the square of
 * side 2 * radius + 1 around it, [x * side + y]: the length of the way in cells (-1: none), its height and the step that
 * led there (1 + the index into DX, DY; 0: the start). The cheapest way as in the search (open cells, no water), one
 * layer a cell: the one the way comes to first. 1 done, 0 no ground at the start, -2 out of memory. */
int astar_spread(const Regs *g, const Water *wt, int64_t sx, int64_t sy, int64_t sz, int64_t radius, int64_t max_climb,
                 int64_t max_drop, float *length, int16_t *height, uint8_t *from) {
    int64_t side = 2 * radius + 1, size = side * side, z, nswe;
    for (int64_t i = 0; i < size; i++) length[i] = -1.0f;
    if (astar_nearest(g, sx, sy, sz, &z, &nswe) < 0) return 0;
    float *cost = malloc((size_t)size * sizeof(float));
    uint8_t *info = calloc((size_t)size, 1); /* closed << 4 | nswe */
    Heap heap = {0};
    int status = 1;
    int64_t start = radius * side + radius;
    if (!cost || !info || !heap_push(&heap, (Entry){0.0f, (int32_t)start})) {
        status = -2;
        goto done;
    }
    cost[start] = length[start] = 0.0f;
    height[start] = (int16_t)z;
    from[start] = 0;
    info[start] = (uint8_t)nswe;
    while (heap.size) {
        int64_t i = heap_pop(&heap).i;
        if (info[i] & 16) continue;
        info[i] |= 16;
        int64_t x = i / side, y = i % side;
        for (int m = 0; m < 8; m++) {
            int64_t nx = x + DX[m], ny = y + DY[m], h, n;
            if (nx < 0 || ny < 0 || nx >= side || ny >= side) continue;
            int64_t j = nx * side + ny;
            if (info[j] & 16) continue;
            int64_t cx = sx - radius + x, cy = sy - radius + y;
            if (step(g, cx, cy, height[i], info[i] & 15, DX[m], DY[m], max_climb, max_drop, &h, &n) < 0) continue;
            float stride = m >= 4 ? 1.41421f : 1.0f;
            float c = cost[i] + stride + (float)iabs(h - height[i]) / 32.0f;
            if (n != OPEN) c += (float)TIGHT_COST;
            if (astar_is_wet(wt, cx + DX[m], cy + DY[m], h)) c += (float)WET_COST;
            if (length[j] >= 0.0f && c >= cost[j]) continue;
            cost[j] = c;
            length[j] = length[i] + stride;
            height[j] = (int16_t)h;
            from[j] = (uint8_t)(m + 1);
            info[j] = (uint8_t)n;
            if (!heap_push(&heap, (Entry){c, (int32_t)j})) {
                status = -2;
                goto done;
            }
        }
    }
done:
    free(cost);
    free(info);
    free(heap.items);
    return status;
}

void astar_free(void *p) { free(p); }
