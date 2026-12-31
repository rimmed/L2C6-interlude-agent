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
 *
 * With a Taste the ground has a price besides: a person keeps to the roads, off the monsters' fields and the slopes, and
 * each one a little differently. Without one (NULL) every answer is what it was before there was such a thing.
 */

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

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
#define BLOCK 8            /* cells a side of a block of the rough search */
#define NO_GROUND (-32768)
#define OFF_GROUND 500     /* so far from the painted ground its roads do not count */
#define AROUND_END 320     /* so near (cells) to a start or goal up there the rough map does not count either */
#define VOID_COST 20.0     /* a cell length over a block without ground: the rough map may be wrong */
#define PAST 1.15          /* the rough search goes on past the start to so many times its cost */
#define CUT 1.05           /* a straight walk may cost the walker so much more than the way it cuts ... */
#define CUT_FREE 3.0       /* ... and so many cells */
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

/*
 * Aggressive monsters: rows of (cell x, cell y, height, range in cells). The ground they see is cut into gw x gh squares
 * of 2**SQUARE cells from (x0, y0) on; ``near[from[k]]`` to ``near[from[k + 1]]`` are the rows whose sight reaches square k.
 */
#define SQUARE 5
typedef struct {
    const double *rows;
    int64_t count;
    const int64_t *from;
    const int32_t *near;
    int64_t x0, y0, gw, gh;
} Danger;

/* What a walker likes: per region (the entries of Regs) an array [1024][1024][2] of (off the road, among monsters), 0-255,
 * row = y, of 2 x 2 cells; NULL: nothing is known of the region. A cell costs (1 + field * off + wild * among) of its
 * length, times 1 +- drift by a smooth noise of the seed, and slope * grade^2 on top.
 * coarse: per region an array [256][256][5] of blocks of 8 x 8 cells, row = y: (off the road, among monsters, not open on
 * all sides: 0-255; the height, NO_GROUND: none; the height of the painted ground), for the first rough search. The
 * roads and the monsters are those of the painted ground: whoever is far above or below it, in the Elven Village or in a
 * cave, is off the road. */
typedef struct {
    const uint8_t *const *maps;
    const int16_t *const *coarse;
    double field, wild, slope, drift, greed;
    int64_t seed;
} Taste;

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

/* The square of a coordinate, counted from the first one. */
static inline int64_t square(double c, int64_t first) { return (int64_t)floor(c - (double)first) >> SQUARE; }

/*
 * Fills ``from`` (gw * gh + 1) and, when there is one, ``near`` of a Danger: how many entries ``near`` needs. The first
 * call counts them (near NULL), the second writes them.
 */
int64_t astar_squares(const Danger *d, int64_t *from, int32_t *near) {
    int64_t cells = d->gw * d->gh;
    memset(from, 0, (size_t)(cells + 1) * sizeof(int64_t));
    for (int pass = 0; pass < (near ? 2 : 1); pass++) {
        for (int64_t i = 0; i < d->count; i++) {
            const double *q = d->rows + i * 4;
            int64_t ax = square(q[0] - q[3], d->x0), bx = square(q[0] + q[3], d->x0);
            int64_t ay = square(q[1] - q[3], d->y0), by = square(q[1] + q[3], d->y0);
            for (int64_t y = ay; y <= by; y++)
                for (int64_t x = ax; x <= bx; x++) {
                    if (pass) near[from[y * d->gw + x]++] = (int32_t)i;
                    else from[y * d->gw + x + 1]++;
                }
        }
        if (!pass)
            for (int64_t k = 0; k < cells; k++) from[k + 1] += from[k];
    }
    if (near) { /* each start has moved on to its end */
        for (int64_t k = cells; k > 0; k--) from[k] = from[k - 1];
        from[0] = 0;
    }
    return from[cells];
}

/* Extra cost of a spot in sight of aggressive monsters. */
double astar_peril(const Danger *d, double cx, double cy, double z) {
    double out = 0.0;
    if (d->count == 0) return out;
    int64_t x = square(cx, d->x0), y = square(cy, d->y0);
    if (x < 0 || y < 0 || x >= d->gw || y >= d->gh) return out;
    for (int64_t k = d->from[y * d->gw + x], end = d->from[y * d->gw + x + 1]; k < end; k++) {
        const double *q = d->rows + (int64_t)d->near[k] * 4;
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

/* -- the walker's taste --------------------------------------------------------------------------------------------- */

static inline double corner(uint64_t seed, int64_t x, int64_t y) {
    uint64_t v = seed ^ ((uint64_t)x * 0x9E3779B97F4A7C15ULL) ^ ((uint64_t)y * 0xC2B2AE3D27D4EB4FULL);
    v = (v ^ (v >> 30)) * 0xBF58476D1CE4E5B9ULL;
    v = (v ^ (v >> 27)) * 0x94D049BB133111EBULL;
    return (double)((v ^ (v >> 31)) >> 11) / 9007199254740992.0 * 2.0 - 1.0;
}

/* Smooth noise, -1 to 1, between the corners of squares of 2**shift cells. */
static double smooth(uint64_t seed, int64_t cx, int64_t cy, int shift) {
    int64_t x = cx >> shift, y = cy >> shift, side = (int64_t)1 << shift;
    double u = (double)(cx & (side - 1)) / (double)side, v = (double)(cy & (side - 1)) / (double)side;
    u = u * u * (3.0 - 2.0 * u);
    v = v * v * (3.0 - 2.0 * v);
    double a = corner(seed, x, y), b = corner(seed, x + 1, y), c = corner(seed, x, y + 1), d = corner(seed, x + 1, y + 1);
    return (a + (b - a) * u) * (1.0 - v) + (c + (d - c) * u) * v;
}

static inline double wander(const Taste *t, int64_t cx, int64_t cy) {
    if (!(t->drift > 0.0)) return 1.0;
    return 1.0 + t->drift * (0.5 * smooth((uint64_t)t->seed, cx, cy, 7) + 0.5 * smooth((uint64_t)t->seed + 1, cx, cy, 5));
}

/* The block of the rough map at the cell, NULL: not known. */
static inline const int16_t *block_at(const Regs *g, const Taste *t, int64_t cx, int64_t cy) {
    int64_t rx = (cx >> 11) - g->gx0, ry = (cy >> 11) - g->gy0;
    if (rx < 0 || ry < 0 || rx >= g->gw || ry >= g->gh || g->grid[rx * g->gh + ry] < 0) return NULL;
    const int16_t *map = t->coarse[g->grid[rx * g->gh + ry]];
    return map ? map + ((((cy & 2047) >> 3) << 8) + ((cx & 2047) >> 3)) * 5 : NULL;
}

/* What a cell length costs the walker at the spot, 1: a road. */
double astar_price(const Regs *g, const Taste *t, int64_t cx, int64_t cy, int64_t z) {
    double price = 1.0 + t->field;
    int64_t rx = (cx >> 11) - g->gx0, ry = (cy >> 11) - g->gy0;
    if (rx >= 0 && ry >= 0 && rx < g->gw && ry < g->gh && g->grid[rx * g->gh + ry] >= 0) {
        const uint8_t *map = t->maps[g->grid[rx * g->gh + ry]];
        const int16_t *rough = block_at(g, t, cx, cy);
        if (map && rough && iabs(z - rough[4]) < OFF_GROUND) {
            const uint8_t *q = map + ((((cy & 2047) >> 1) << 10) + ((cx & 2047) >> 1)) * 2;
            price = 1.0 + (t->field * q[0] + t->wild * q[1]) / 255.0;
        }
    }
    return price * wander(t, cx, cy);
}

/* ... and the climb or descent of a step. */
static inline double hill(const Taste *t, int64_t dh, double stride) {
    double up = (double)dh / 16.0;
    return t->slope * up * up / stride;
}

/* Height at the end of a straight walk from cell to cell along the server's own line (GridLineIterator2D), or
 * BLOCKED. strict: every cell after the first must be open on all sides. swim: the walk may lead into the water.
 * With a taste: what the walk costs the walker, into price. */
static int64_t walk_line(const Regs *g, const Water *w, int64_t x0, int64_t y0, int64_t z0, int64_t x1, int64_t y1,
                         int64_t max_climb, int64_t max_drop, int strict, int swim, const Taste *t, double *price) {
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
        if (t) {
            double stride = dx != 0 && dy != 0 ? 1.41421 : 1.0;
            *price += stride * astar_price(g, t, x, y, z) + hill(t, h - z, stride);
        }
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

int64_t astar_line(const Regs *g, const Water *w, int64_t x0, int64_t y0, int64_t z0, int64_t x1, int64_t y1,
                   int64_t max_climb, int64_t max_drop, int strict, int swim) {
    return walk_line(g, w, x0, y0, z0, x1, y1, max_climb, max_drop, strict, swim, NULL, NULL);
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

/* The rough search: what the way to the goal costs from each block of the box, in the units of the search below, whose
 * guess it then is. From the goal outwards until the start is reached and a little past it; the blocks it did not come to
 * cost at least as much as the last one. Row major in y; NULL: out of memory. */
static float *outline(const Regs *g, const Water *wt, const Danger *dg, const Taste *t, const int64_t *box, int64_t sx,
                      int64_t sy, int64_t sz, int64_t gx, int64_t gy, int64_t gz, int64_t *w_out, int64_t *h_out) {
    int64_t bx = box[0] >> 3, by = box[1] >> 3, w = ((box[2] - 1) >> 3) - bx + 1, h = ((box[3] - 1) >> 3) - by + 1;
    int64_t size = w * h, start = ((sy >> 3) - by) * w + (sx >> 3) - bx;
    float *togo = malloc((size_t)size * sizeof(float));
    float *price = malloc((size_t)size * sizeof(float)); /* of a cell length in the block, < 0: not looked at yet */
    int16_t *level = malloc((size_t)size * sizeof(int16_t));
    uint8_t *closed = calloc((size_t)size, 1);
    Heap heap = {0};
    int ok = togo && price && level && closed;
    if (ok) {
        for (int64_t i = 0; i < size; i++) {
            togo[i] = INFINITY;
            price[i] = -1.0f;
        }
        int64_t goal = ((gy >> 3) - by) * w + (gx >> 3) - bx;
        togo[goal] = 0.0f;
        ok = heap_push(&heap, (Entry){0.0f, (int32_t)goal});
    }
    const int16_t *at_start = block_at(g, t, sx, sy), *at_goal = block_at(g, t, gx, gy);
    int start_up = at_start && iabs(sz - at_start[4]) >= OFF_GROUND, goal_up = at_goal && iabs(gz - at_goal[4]) >= OFF_GROUND;
    float limit = INFINITY, last = 0.0f;
    while (ok && heap.size) {
        Entry e = heap_pop(&heap);
        int64_t i = e.i;
        if (closed[i]) continue;
        closed[i] = 1;
        last = e.f;
        if (i == start) limit = e.f * (float)PAST + 64.0f;
        if (e.f > limit) break;
        int64_t x = i % w, y = i / w;
        for (int m = -1; m < 8; m++) { /* -1: the block itself, for its price (the goal's) */
            int64_t nx = m < 0 ? x : x + DX[m], ny = m < 0 ? y : y + DY[m];
            if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
            int64_t j = ny * w + nx;
            if (price[j] < 0.0f) {
                int64_t cx = (nx + bx) * BLOCK + BLOCK / 2, cy = (ny + by) * BLOCK + BLOCK / 2;
                const int16_t *q = block_at(g, t, cx, cy);
                level[j] = q ? q[3] : NO_GROUND;
                double c = (1.0 + t->field) * wander(t, cx, cy); /* nothing is known: open ground */
                int up = q && ((start_up && iabs(sz - q[3]) > OFF_GROUND && imax(iabs(cx - sx), iabs(cy - sy)) < AROUND_END) ||
                               (goal_up && iabs(gz - q[3]) > OFF_GROUND && imax(iabs(cx - gx), iabs(cy - gy)) < AROUND_END));
                if (up) {
                    level[j] = NO_GROUND; /* another floor than the walker's */
                } else if (q && level[j] == NO_GROUND) {
                    c = VOID_COST;
                } else if (q) {
                    if (iabs(q[3] - q[4]) < OFF_GROUND)
                        c = (1.0 + (t->field * q[0] + t->wild * q[1]) / 255.0) * wander(t, cx, cy);
                    c += TIGHT_COST * q[2] / 255.0;
                    if (dg->count) c += astar_peril(dg, (double)cx, (double)cy, (double)level[j]);
                    if (astar_is_wet(wt, cx, cy, level[j])) c += WET_COST;
                }
                price[j] = (float)c;
            }
            if (m < 0 || closed[j]) continue;
            double stride = m >= 4 ? 1.41421 : 1.0;
            double c = (double)togo[i] + BLOCK * stride * 0.5 * ((double)price[i] + (double)price[j]);
            if (level[i] != NO_GROUND && level[j] != NO_GROUND) {
                double dh = (double)(level[j] - level[i]);
                c += fabs(dh) / 32.0 + hill(t, 1, stride) * dh * dh / BLOCK;
            }
            if (c >= (double)togo[j]) continue;
            togo[j] = (float)c;
            ok = ok && heap_push(&heap, (Entry){(float)c, (int32_t)j});
        }
    }
    if (ok)
        for (int64_t i = 0; i < size; i++)
            if (!closed[i]) togo[i] = last;
    free(price);
    free(level);
    free(closed);
    free(heap.items);
    if (!ok) {
        free(togo);
        return NULL;
    }
    *w_out = w;
    *h_out = h;
    return togo;
}

/* The rough search's cost at a cell, between the middles of the blocks. */
static inline double guess(const float *togo, int64_t w, int64_t h, const int64_t *box, int64_t cx, int64_t cy) {
    double x = (double)(cx - (box[0] >> 3) * BLOCK) / BLOCK - 0.5, y = (double)(cy - (box[1] >> 3) * BLOCK) / BLOCK - 0.5;
    int64_t x0 = x < 0 ? 0 : imin((int64_t)x, w - 1), y0 = y < 0 ? 0 : imin((int64_t)y, h - 1);
    int64_t x1 = imin(x0 + 1, w - 1), y1 = imin(y0 + 1, h - 1);
    double u = x < 0 ? 0.0 : x - (double)x0, v = y < 0 ? 0.0 : y - (double)y0;
    return (togo[y0 * w + x0] * (1.0 - u) + togo[y0 * w + x1] * u) * (1.0 - v) +
           (togo[y1 * w + x0] * (1.0 - u) + togo[y1 * w + x1] * u) * v;
}

/* The cells of the way (cell x, cell y, height) into *way_out (n_out of them, free with astar_free), and a status:
 * 1 found, 0 no way, -1 the table of nodes (2**bits) is too small, -2 out of memory. box: x0, y0, x1, y1, the cells
 * the search may use. t: the walker's taste, NULL: the shortest way. */
int astar_search(const Regs *g, const Water *wt, const Danger *dg, const Taste *t, int64_t sx, int64_t sy, int64_t sz, int64_t gx,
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
    float *togo = NULL;
    int64_t tw = 0, th = 0;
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
    if (t && !(togo = outline(g, wt, dg, t, box, sx, sy, z, gx, gy, glayer >= 0 ? gh : gz, &tw, &th))) {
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
        double price = t ? astar_price(g, t, cx, cy, z) : 1.0;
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
            if (t) {
                double stride = m >= 4 ? 1.41421 : 1.0;
                c += stride * (price - 1.0) + hill(t, h - z, stride);
            }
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
            double left = GREED * far;
            if (t) {
                left = t->greed * guess(togo, tw, th, box, nx, ny);
                if (left < far) left = far;
            }
            if (!heap_push(&heap, (Entry){(float)(c + left), (int32_t)j})) {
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
    free(togo);
    free(keys);
    free(cost);
    free(parent);
    free(info);
    free(heap.items);
    return status;
}

/* Indices into way (n rows of cell x, cell y, height) of the turn points, into out (room for n): each is in a
 * straight walk of the one before (longest cells); with a taste no walk cuts across what the way went round. Returns how many; -2 out of memory. */
int64_t astar_turns(const Regs *g, const Water *wt, const Danger *dg, const Taste *t, const int32_t *way, int64_t n,
                    int64_t max_climb, int64_t max_drop, int64_t longest, int64_t *out) {
    int64_t count = 0, i = 0, last = n - 1;
    double *risk = calloc((size_t)(n ? n : 1), sizeof(double)); /* a short cut must not lead closer to the monsters */
    int64_t *wets = calloc((size_t)(n ? n : 1), sizeof(int64_t));
    double *spent = t ? calloc((size_t)(n ? n : 1), sizeof(double)) : NULL; /* the price of the way up to each cell */
    if (!risk || !wets || (t && !spent)) {
        free(spent);
        free(risk);
        free(wets);
        return -2;
    }
    if (dg->count)
        for (int64_t k = 1; k < n; k++)
            risk[k] = risk[k - 1] + astar_peril(dg, way[k * 3], way[k * 3 + 1], way[k * 3 + 2]);
    for (int64_t k = 0; k < n; k++)
        wets[k] = (k ? wets[k - 1] : 0) + astar_is_wet(wt, way[k * 3], way[k * 3 + 1], way[k * 3 + 2]);
    if (t)
        for (int64_t k = 1; k < n; k++) {
            const int32_t *a = way + k * 3 - 3, *b = way + k * 3;
            double stride = a[0] != b[0] && a[1] != b[1] ? 1.41421 : 1.0;
            spent[k] = spent[k - 1] + stride * astar_price(g, t, a[0], a[1], a[2]) + hill(t, b[2] - a[2], stride);
        }
    while (i < last) {
        int64_t pick = i + 1;
        for (int strict = 1; strict >= 0; strict--) {
            /* the farthest cell in a straight walk; not every nearer one need be, so a miss is no reason to stop */
            int64_t reach = imin(last, i + longest);
            int64_t j = i + 2, misses = 0;
            while (j <= reach && misses < 24) {
                int swims = wets[j] > wets[i];
                if (swims && j - i > SWIM_LEG) break;
                double price = 0.0;
                int64_t end = walk_line(g, wt, way[i * 3], way[i * 3 + 1], way[i * 3 + 2], way[j * 3],
                                        way[j * 3 + 1], max_climb, max_drop, strict, swims, t, &price);
                if (end == way[j * 3 + 2] && (!t || price <= CUT * (spent[j] - spent[i]) + CUT_FREE) &&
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
    free(spent);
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
