"""Where the picture looks: it stands until the party leaves its middle, then follows softly, and cuts over a teleport."""

from __future__ import annotations

import math

import numpy as np

from .floor import Area, Floor
from .log import JUMP, PartyLog

#: who is farther than this from the others is not in the picture (the party is where most of it is)
TOGETHER = 4000.0
#: the middle of the party may go so far from the middle of the picture (shares of its width and height)
FREE_X, FREE_Y = 0.115, 0.095
#: a move of the camera is spread over so many seconds of the game to each side, for each unit of speed-up
SOFT = 2.4


class Camera:
    """
    The middle of the picture at any time of the game. ``view``: its width and height in units; ``speed``: how much
    faster than the game the video runs.
    """

    def __init__(self, log: PartyLog, floor: Floor, t0: float, t1: float, view: tuple[float, float], speed: float = 5.0):
        self.times = np.arange(t0, t1 + 1.0, 1.0)
        self._view = view
        found = [self._party(log, floor, t) for t in self.times]
        first = next((f for f in found if f is not None), None)
        if first is None:
            raise ValueError("no character stands on the floor in this time")
        self.areas: list[Area] = []
        middles = []
        for f in found:
            first = f or first
            self.areas.append(first[0])
            middles.append(first[1])
        self.places = np.empty((len(middles), 2))
        cuts = [0, *(i for i in range(1, len(middles)) if self.areas[i] is not self.areas[i - 1]
                     or math.dist(middles[i], middles[i - 1]) > JUMP), len(middles)]
        self._cut = np.repeat(np.arange(len(cuts) - 1), np.diff(cuts))
        for a, b in zip(cuts, cuts[1:], strict=False):
            self.places[a:b] = self._follow(np.array(middles[a:b]), max(1, round(SOFT * speed)))

    @staticmethod
    def _party(log: PartyLog, floor: Floor, t: float) -> tuple[Area, tuple[float, float]] | None:
        """The area and the middle of the most characters that are together."""
        there = []
        for name in log.names:
            place = log.tracks[name].at(t)
            area = floor.area(*place) if place else None
            if area is not None:
                there.append((area, place))
        best: list = []
        for area, place in there:
            near = [(a, p) for a, p in there if a is area and math.dist(p[:2], place[:2]) <= TOGETHER]
            if len(near) > len(best):
                best = near
        if not best:
            return None
        xs, ys = [p[0] for _, p in best], [p[1] for _, p in best]
        return best[0][0], ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)

    def _follow(self, middles: np.ndarray, soft: int) -> np.ndarray:
        free = np.array([self._view[0] * FREE_X, self._view[1] * FREE_Y])
        held, here = np.empty_like(middles), middles[0]
        for i, m in enumerate(middles):
            here = np.clip(here, m - free, m + free)
            held[i] = here
        kernel = np.hanning(2 * soft + 3)[1:-1]
        kernel /= kernel.sum()
        return np.stack([np.convolve(np.pad(held[:, i], soft, "edge"), kernel, "valid") for i in (0, 1)], 1)

    def at(self, t: float) -> tuple[Area, float, float]:
        """The area and the place in the middle of the picture."""
        f = min(max(t - self.times[0], 0.0), len(self.times) - 1.0)
        i = int(f)
        j = min(i + 1, len(self.times) - 1)
        share = f - i if self._cut[i] == self._cut[j] else 0.0
        x, y = self.places[i] + (self.places[j] - self.places[i]) * share
        return self.areas[i], float(x), float(y)
