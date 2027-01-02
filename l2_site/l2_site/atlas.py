"""The map: where everybody is now, where each has been in the last hour, where agents died, and the names of places."""

from __future__ import annotations

import json
import logging
import threading
import time
from array import array
from collections.abc import Callable
from pathlib import Path

from .db import DbAway
from .playerdb import PlayerDb
from .world import World

log = logging.getLogger(__name__)

#: how long one answer serves all who look at the map
NOW_S, DEATHS_S = 2.0, 60.0
TRACK_S, STEP_S = 3600.0, 10.0
#: nearer than this it has not moved
STILL = 40
#: farther than this, and faster than that a second, nobody runs: it was carried there, and the track has a gap
JUMP, FASTEST = 4000, 400
DEATHS = 5000
#: a place of the client so near to a town is the town itself
IN_TOWN = 3000


class Track:
    """The way of one character: a ring of points (time, x, y), 12 bytes each."""

    SIZE = int(TRACK_S / STEP_S)

    def __init__(self):
        self._t, self._x, self._y = array("I"), array("i"), array("i")
        self._next = 0

    @property
    def last(self) -> float:
        return self._t[self._next - 1] if self._t else 0

    def add(self, at: float, x: int, y: int) -> None:
        if len(self._t) >= 2:  # one that stands needs two points: since when, until when
            one, two = self._next - 1, (self._next - 2) % len(self._t)
            if all(abs(self._x[i] - x) < STILL and abs(self._y[i] - y) < STILL for i in (one, two)):
                self._t[one] = int(at)
                return
        if len(self._t) < self.SIZE:
            self._t.append(int(at)), self._x.append(x), self._y.append(y)
            self._next = len(self._t) % self.SIZE
        else:
            self._t[self._next], self._x[self._next], self._y[self._next] = int(at), x, y
            self._next = (self._next + 1) % self.SIZE

    def points(self, since: float) -> list[tuple[int, int, int]]:
        full = len(self._t) == self.SIZE
        order = [*range(self._next, self.SIZE), *range(self._next)] if full else range(len(self._t))
        return [(self._t[i], self._x[i], self._y[i]) for i in order if self._t[i] >= since]


class Atlas:
    """``tiles``: the folder with the relief (``l2_actor.worldmap_tiles`` makes it); the map works without it too."""

    def __init__(self, world: World, tiles: Path, players: PlayerDb | None = None, clock: Callable[[], float] = time.time):
        self.world, self.tiles, self.players, self._clock = world, tiles, players, clock
        self._tracks: dict[int, Track] = {}
        self._stop = threading.Event()

    # -- the tracks --------------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._run, name="tracks", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(STEP_S):
            try:
                self.look()
            except DbAway:
                pass
            except Exception:  # a point that is missed must not end the tracks
                log.exception("A point of the tracks is lost")

    def look(self) -> None:
        """Without the exporter the places come from the databases: the agents tell theirs once a minute, others every quarter of an hour."""
        now = self._clock()
        for number, x, y in self._places():
            if x or y:
                self._tracks.setdefault(number, Track()).add(now, x, y)
        for number in [n for n, t in self._tracks.items() if now - t.last > TRACK_S]:
            del self._tracks[number]

    def _places(self) -> list[tuple[int, int, int]]:
        live = self.world.feed.live
        if live is not None:
            return [(n, int(p["x"]), int(p["y"])) for n, p in live.items()]
        return [(r["id"], r["x"], r["y"]) for r in self.world.online()]

    def track(self, number: int) -> dict:
        """Parts of the way, each without a jump: [[time, x, y], ...]."""
        track, parts = self._tracks.get(number), []
        for point in track.points(self._clock() - TRACK_S) if track else ():
            at, x, y = parts[-1][-1] if parts else point
            if parts and max(abs(x - point[1]), abs(y - point[2])) <= max(JUMP, FASTEST * (point[0] - at)):
                parts[-1].append(point)
            else:
                parts.append([point])
        return {"id": number, "parts": parts}

    # -- who is where ---------------------------------------------------------------------------------------------------------------

    def now(self) -> dict:
        return self.world.cache.get("map", NOW_S, self._now)

    def _now(self) -> dict:
        """Short rows, as there may be thousands: [id, name, group, level, class, x, y, clan, party, flags]."""
        rows, clans = [], {}
        for r in self.world.online():
            clan = r["clan"]
            if clan:
                clans[clan["id"]] = [clan["name"], clan["crest"]]
            flags = (1 if r["dead"] else 0) | (2 if r["fights"] else 0) | (4 if r["store"] else 0)
            rows.append([r["id"], r["name"], "offline_shop" if r["offline_shop"] else r["group"], r["level"], r["class"], r["x"], r["y"],
                         clan["id"] if clan else 0, r["party"] or 0, flags])
        return {"at": self._clock(), "feed": self.world.feed.state, "rows": rows, "clans": clans}

    def deaths(self) -> list[dict]:
        """Where agents died in the last day."""
        return self.world.cache.get("deaths", DEATHS_S, lambda: self.players.places_of_death(24, DEATHS)) if self.players else []

    # -- what does not change --------------------------------------------------------------------------------------------------------------

    def places(self) -> dict:
        n, meta = self.world.names, self.tiles / "meta.json"
        try:
            tiles = json.loads(meta.read_text())
        except (OSError, ValueError):
            tiles = None
        return {
            "towns": [[name, x, y] for name, x, y in n.towns], "grounds": [[g[0], g[1], g[2]] for g in n.grounds if all(max(abs(g[1] - x), abs(g[2] - y)) > IN_TOWN for _, x, y in n.towns)],
            "zones": [{"name": z["name"], "corners": z["corners"]} for z, *_ in n.zones if z["kind"] == "town"],
            "tiles": tiles and {"origin": tiles["origin"], "zoom": tiles["zoom_max"]},
        }
