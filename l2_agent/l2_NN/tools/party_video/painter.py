"""One frame of the video: the floor, the characters with their trails, the monsters, and the panel beside them."""

from __future__ import annotations

import math
from collections import OrderedDict
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np

from l2_agent.geomap import CELL
from l2_agent.llm.prompts import CLASSES
from l2_agent.rooms.map import PASSAGE, WALL

from .camera import Camera
from .floor import Area, Floor
from .log import JUMP, PartyLog

try:
    import skia
except ImportError as e:  # the package is missing, or the libraries of the system it needs
    raise ImportError(f"{e}. The video needs skia-python (uv sync --group video) and, on a machine without a screen, "
                      "the system's libEGL and libGL (apt install libegl1 libgl1)") from e

WIDTH, HEIGHT = 1920, 1080
#: the map takes the left part, the panel the rest
MAP_WIDTH = 1500
MARGIN = 24
#: pixels of a cell
ZOOM = 11
#: the server lets so many into a party: a colour for each
COLORS = (0x4CC9F0, 0xFF6B57, 0xFFD23F, 0x5BD68A, 0xFF9F43, 0x7C9BFF, 0xC6E377, 0xF2F5F8, 0xB08968)
GROUND, PANEL, HALL, ROOM, EDGE, NUMBER = 0x0E1116, 0x161B22, 0x2A313C, 0x3A4350, 0x8A97A8, 0x5A6676
INK, SOFT, MARK, MOB, FIGHT, HP, MP = 0xF2F5F8, 0x9AA6B5, 0xC9D1DB, 0x9A86B8, 0xE58AD8, 0xE5534B, 0x4A8DF0
#: seconds of the game: a trail, a killed monster's cross, a monster nobody sees any more
TRAIL_S, CROSS_S, UNSEEN_S = 60.0, 6.0, 45.0
#: cells of a side of a map tile, how many are kept drawn
TILE, TILES = 64, 48
FAMILIES = ("Inter", "Noto Sans", "DejaVu Sans", "Liberation Sans", "Arial")


def _paint(color: int, alpha: float = 1.0, width: float = 0.0) -> skia.Paint:
    p = skia.Paint(AntiAlias=True, Color=color | round(255 * min(max(alpha, 0.0), 1.0)) << 24)
    if width:
        p.setStyle(skia.Paint.kStroke_Style)
        p.setStrokeWidth(width)
        p.setStrokeCap(skia.Paint.kRound_Cap)
        p.setStrokeJoin(skia.Paint.kRound_Join)
    return p


def _typeface(bold: bool) -> skia.Typeface:
    """A typeface of the system with Cyrillic."""
    style = skia.FontStyle.Bold() if bold else skia.FontStyle.Normal()
    fonts = skia.FontMgr()
    for family in FAMILIES:
        face = fonts.matchFamilyStyle(family, style)
        if face is not None and face.getFamilyName() == family and face.unicharToGlyph(ord("ї")):
            return face
    raise RuntimeError(f"none of the fonts {', '.join(FAMILIES)} is installed")


def spread_out(circles: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
    """Move circles (x, y, radius) that would cover each other apart a little."""
    out = [[x, y] for x, y, _ in circles]
    for _ in range(8):
        for i, p in enumerate(out):
            for j, q in enumerate(out[:i]):
                dx, dy = p[0] - q[0], p[1] - q[1]
                far, need = math.hypot(dx, dy), circles[i][2] + circles[j][2]
                if far >= need:
                    continue
                if far < 0.5:  # on one spot: each its own way
                    dx, dy, far = math.cos(2.4 * i), math.sin(2.4 * i), 1.0
                push = (need - far) / 2 / far
                p[0] += dx * push
                p[1] += dy * push
                q[0] -= dx * push
                q[1] -= dy * push
    return [(x, y) for x, y in out]


class Painter:
    """
    Draws the game of a log at a time. ``player``: the character of the live player (the others are agents, when it is
    given); ``since``: from when the kills are counted.
    """

    def __init__(self, log: PartyLog, floor: Floor, camera: Camera, since: float, speed: float = 5.0,
                 player: str | None = None, tz: str = "Europe/Kyiv", zoom: int = ZOOM):
        if len(log.names) > len(COLORS):
            raise ValueError(f"{len(log.names)} characters, at most {len(COLORS)} can be drawn: name them")
        self.log, self.floor, self.camera, self.since = log, floor, camera, since
        self.speed, self.player, self.tz, self.zoom = speed, player, ZoneInfo(tz), zoom
        self.colors = dict(zip(log.names, COLORS, strict=False))
        plain, bold = _typeface(False), _typeface(True)
        self._fonts = {k: skia.Font(bold if b else plain, size) for k, (size, b) in {
            "clock": (54, True), "name": (26, True), "label": (20, True), "room": (82, True), "text": (18, False)}.items()}
        for font in self._fonts.values():
            font.setEdging(skia.Font.Edging.kAntiAlias)
        self._tiles: OrderedDict[tuple[int, int, int], skia.Image] = OrderedDict()
        self._rooms: dict[int, dict[int, tuple[float, float]]] = {}
        self._minis: dict[tuple[int, int], tuple[skia.Image, float]] = {}

    @staticmethod
    def view(zoom: int = ZOOM) -> tuple[float, float]:
        """The width and height of the map in units."""
        return MAP_WIDTH / zoom * CELL, HEIGHT / zoom * CELL

    def draw(self, c: skia.Canvas, t: float) -> None:
        """The frame at the time ``t``."""
        c.clear(GROUND | 0xFF << 24)
        area, x, y = self.camera.at(t)
        cx, cy = area.cell(x, y)
        corner = cx * self.zoom - MAP_WIDTH / 2, cy * self.zoom - HEIGHT / 2
        c.save()
        c.clipRect(skia.Rect.MakeWH(MAP_WIDTH, HEIGHT))
        self._map(c, area, corner)
        self._scene(c, t, area, corner)
        c.restore()
        far = 500 / CELL * self.zoom
        c.drawLine(32, HEIGHT - 36, 32 + far, HEIGHT - 36, _paint(MARK, 1, 3))
        self._text(c, "500 одиниць", 32, HEIGHT - 48, "text", MARK, halo=5)
        self._panel(c, t, area, corner)

    # ------------------------------------------------------------------
    # The map
    # ------------------------------------------------------------------

    def _map(self, c: skia.Canvas, area: Area, corner: tuple[float, float]) -> None:
        side = TILE * self.zoom
        w, h = area.labels.shape
        for i in range(max(int(corner[0] // side), 0), min(int((corner[0] + MAP_WIDTH) // side) + 1, -(-w // TILE))):
            for j in range(max(int(corner[1] // side), 0), min(int((corner[1] + HEIGHT) // side) + 1, -(-h // TILE))):
                c.drawImage(self._tile(area, i, j), i * side - corner[0], j * side - corner[1])
        for n, (x, y) in self._middles(area).items():
            self._text(c, str(n), x * self.zoom - corner[0], y * self.zoom - corner[1] + 28, "room", NUMBER, anchor=0.5)

    def _middles(self, area: Area) -> dict[int, tuple[float, float]]:
        if id(area) not in self._rooms:
            self._rooms[id(area)] = area.rooms()
        return self._rooms[id(area)]

    @staticmethod
    def _cells(labels: np.ndarray) -> skia.Image:
        """A picture with a pixel for a cell."""
        colors = np.empty((*labels.shape, 4), np.uint8)
        for where, color in ((labels == WALL, GROUND), (labels == PASSAGE, HALL),
                             ((labels != WALL) & (labels != PASSAGE), ROOM)):
            colors[where] = (color >> 16, color >> 8 & 255, color & 255, 255)
        return skia.Image.fromarray(np.ascontiguousarray(colors.transpose(1, 0, 2)), colorType=skia.kRGBA_8888_ColorType)

    def _tile(self, area: Area, i: int, j: int) -> skia.Image:
        key = (id(area), i, j)
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        surface = skia.Surface(TILE * self.zoom, TILE * self.zoom)
        c = surface.getCanvas()
        c.scale(self.zoom, self.zoom)
        # a cell more on every side: the edges between two tiles
        around = np.zeros((TILE + 2, TILE + 2), np.uint8)
        x0, y0 = i * TILE - 1, j * TILE - 1
        part = area.labels[max(x0, 0):x0 + TILE + 2, max(y0, 0):y0 + TILE + 2]
        a, b = max(-x0, 0), max(-y0, 0)
        around[a:a + part.shape[0], b:b + part.shape[1]] = part
        c.drawImage(self._cells(around[1:-1, 1:-1]), 0, 0, skia.SamplingOptions())
        free, path = around != WALL, skia.Path()
        for x, y in zip(*np.nonzero(free[:-1] != free[1:]), strict=True):  # a wall to the east or west
            path.moveTo(float(x), float(y) - 1)
            path.lineTo(float(x), float(y))
        for x, y in zip(*np.nonzero(free[:, :-1] != free[:, 1:]), strict=True):  # north or south
            path.moveTo(float(x) - 1, float(y))
            path.lineTo(float(x), float(y))
        c.drawPath(path, _paint(EDGE, 1, 3 / self.zoom))
        image = self._tiles[key] = surface.makeImageSnapshot()
        while len(self._tiles) > TILES:
            self._tiles.popitem(last=False)
        return image

    def _mini(self, area: Area, side: int) -> tuple[skia.Image, float]:
        """The whole area in a square of ``side`` pixels, and the pixels of a cell in it."""
        key = (id(area), side)
        if key not in self._minis:
            scale = side / max(area.labels.shape)
            surface = skia.Surface(side, side)
            c = surface.getCanvas()
            c.clear(GROUND | 0xFF << 24)
            c.scale(scale, scale)
            c.drawImage(self._cells(area.labels), 0, 0, skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear))
            self._minis[key] = surface.makeImageSnapshot(), scale
        return self._minis[key]

    # ------------------------------------------------------------------
    # The characters and the monsters
    # ------------------------------------------------------------------

    def _on(self, area: Area, place: tuple[float, float, float]) -> bool:
        return self.floor.area(*place) is area

    def _scene(self, c: skia.Canvas, t: float, area: Area, corner: tuple[float, float]) -> None:
        def spot(x: float, y: float) -> tuple[float, float]:
            cx, cy = area.cell(x, y)
            return cx * self.zoom - corner[0], cy * self.zoom - corner[1]

        who = []
        for name in self.log.names:
            way = [p for p in self.log.tracks[name].since(t - TRAIL_S, t)]
            for (_, *p), (t1, *q) in zip(way, way[1:], strict=False):
                if p[:2] != q[:2] and math.dist(p[:2], q[:2]) < JUMP and self._on(area, tuple(q)):
                    c.drawLine(*spot(*p[:2]), *spot(*q[:2]), _paint(self.colors[name], 0.55 * (1 - (t - t1) / TRAIL_S), 3))
            if way and self._on(area, tuple(way[-1][1:])):
                who.append((name, *spot(*way[-1][1:3])))
        mobs = []
        for life in self.log.mobs:
            if t < life.born or t > life.end + (UNSEEN_S if life.died is None else CROSS_S):
                continue
            place = life.track.at(min(t, life.end))
            x, y = spot(*place[:2])
            if not (-60 < x < MAP_WIDTH + 60 and -60 < y < HEIGHT + 60) or not self._on(area, place):
                continue
            if life.died is not None and t >= life.died:
                self._cross(c, x, y, 7, MARK, 1 - (t - life.died) / CROSS_S)
            else:
                mobs.append((life, x, y))
        spots = spread_out([(x, y, 14) for _, x, y in who] + [(x, y, 13) for _, x, y in mobs])
        where = {life.oid: p for (life, *_), p in zip(mobs, spots[len(who):], strict=True)}
        who = [(name, *p) for (name, *_), p in zip(who, spots, strict=False)]
        for name, x, y in who:
            target = self.log.target(name, t)
            if target in where and not self.log.dead(name, t):
                c.drawLine(x, y, *where[target], _paint(self.colors[name], 0.8, 2.5))
        for life, *_ in mobs:
            self._mob(c, t, life, *where[life.oid])
        for name, x, y in who:
            c.drawCircle(x, y, 14.5, _paint(GROUND))
            if self.log.dead(name, t):
                c.drawCircle(x, y, 11, _paint(self.colors[name], 1, 3))
                self._cross(c, x, y, 5, self.colors[name])
            else:
                c.drawCircle(x, y, 12, _paint(self.colors[name]))
        self._names(c, who)

    def _mob(self, c: skia.Canvas, t: float, life, x: float, y: float) -> None:
        alpha = min(1.0, (t - life.born) / 1.5 + 0.2) * (1.0 if t <= life.end else 1 - (t - life.end) / UNSEEN_S)
        hp = life.hp_at(t)
        fights = hp < 1 or self.log.strikes(life.oid, t)
        c.drawCircle(x, y, 9, _paint(GROUND, 0.9 * alpha))
        c.drawCircle(x, y, 7.5, _paint(FIGHT if fights else MOB, alpha))
        if hp < 1:
            c.drawArc(skia.Rect.MakeLTRB(x - 11, y - 11, x + 11, y + 11), -90, 360 * hp, False, _paint(FIGHT, alpha, 3))

    @staticmethod
    def _cross(c: skia.Canvas, x: float, y: float, r: float, color: int, alpha: float = 1.0) -> None:
        for s in (-1, 1):
            c.drawLine(x - r, y - r * s, x + r, y + r * s, _paint(color, alpha, 3))

    def _names(self, c: skia.Canvas, who: list[tuple[str, float, float]]) -> None:
        """The names, each where it covers neither another name nor a character."""
        taken: list[tuple[float, float, float, float]] = []
        for name, x, y in sorted(who, key=lambda p: (p[2], p[1])):
            w = self._fonts["label"].measureText(name)
            places = ((x - w / 2, y - 21), (x + 20, y + 7), (x - 20 - w, y + 7), (x - w / 2, y + 34),
                      (x + 20, y - 24), (x + 20, y + 38), (x - 20 - w, y - 24), (x - 20 - w, y + 38))
            for tx, ty in places:
                box = (tx, ty - 17, tx + w, ty + 4)
                if all(box[2] < q[0] or box[0] > q[2] or box[3] < q[1] or box[1] > q[3] for q in taken) and not any(
                        n != name and box[0] - 13 < px < box[2] + 13 and box[1] - 13 < py < box[3] + 13
                        for n, px, py in who):
                    break
            taken.append(box)
            self._text(c, name, tx, ty, "label", self.colors[name], halo=5)

    # ------------------------------------------------------------------
    # The panel
    # ------------------------------------------------------------------

    def _text(self, c: skia.Canvas, text: str, x: float, y: float, font: str, color: int, alpha: float = 1.0,
              anchor: float = 0.0, halo: float = 0.0) -> None:
        f = self._fonts[font]
        x -= f.measureText(text) * anchor
        if halo:
            c.drawString(text, x, y, f, _paint(GROUND, 0.9 * alpha, halo))
        c.drawString(text, x, y, f, _paint(color, alpha))

    def _panel(self, c: skia.Canvas, t: float, area: Area, corner: tuple[float, float]) -> None:
        c.drawRect(skia.Rect.MakeLTRB(MAP_WIDTH, 0, WIDTH, HEIGHT), _paint(PANEL))
        x, wide = MAP_WIDTH + MARGIN, WIDTH - MAP_WIDTH - 2 * MARGIN
        now = datetime.fromtimestamp(t, self.tz)
        shift = now.utcoffset().total_seconds() / 3600
        self._text(c, f"{now:%H:%M:%S}", x, 72, "clock", INK)
        self._text(c, f"{now:%d.%m.%Y}, UTC{shift:+g}, ×{self.speed:g}", x, 104, "text", SOFT)
        # a full party leaves room for short cards and a small map only
        short = len(self.log.names) > 3
        y = 128
        for name in self.log.names:
            y += self._card(c, t, name, x, y, wide, short)
        side = min(wide, HEIGHT - y - 110)
        y += 6
        self._overview(c, t, area, corner, x, y, side)
        self._news(c, t, x, y + side + 34, wide)
        y = HEIGHT - 24
        c.drawCircle(x + 8, y - 6, 7, _paint(MOB))
        self._text(c, "моб", x + 22, y, "text", SOFT)
        c.drawCircle(x + 80, y - 6, 7, _paint(FIGHT))
        self._text(c, "моб у бою", x + 94, y, "text", SOFT)
        self._cross(c, x + 214, y - 6, 6, MARK)
        self._text(c, "убитий", x + 230, y, "text", SOFT)

    def _card(self, c: skia.Canvas, t: float, name: str, x: float, y: float, wide: float, short: bool) -> float:
        """A character: name, kills, class, HP and MP; its height."""
        state, dead = self.log.state(name, t), self.log.dead(name, t)
        c.drawCircle(x + 10, y + 24, 10, _paint(self.colors[name]))
        self._text(c, name, x + 32, y + 32, "name", INK)
        self._text(c, str(self.log.kills(name, self.since, t)), x + wide, y + 32, "name", INK, anchor=1)
        notes = [CLASSES.get(self.log.classes.get(name), "")]
        if self.player is not None:
            notes.append("гравець" if name == self.player else "агент")
        notes.append("смерть" if dead else "сидить" if state and state.sits else "")
        if not short:
            self._text(c, ", ".join(filter(None, notes)), x + 32, y + 58, "text", SOFT)
            self._text(c, "убито", x + wide, y + 58, "text", SOFT, anchor=1)
        top = y + (42 if short else 72)
        for i, (share, color) in enumerate(((0 if dead or not state else state.hp, HP), (state.mp if state else 0, MP))):
            h = 6 if short else 9
            left, w = x + 32, wide - 32
            line = top + i * (h + (3 if short else 5))
            c.drawRoundRect(skia.Rect.MakeXYWH(left, line, w, h), h / 2, h / 2, _paint(HALL))
            if share > 0:
                c.drawRoundRect(skia.Rect.MakeXYWH(left, line, max(h, w * min(share, 1)), h), h / 2, h / 2, _paint(color))
        return 60 if short else 116

    def _overview(self, c: skia.Canvas, t: float, area: Area, corner: tuple[float, float], x: float, y: float,
                  side: int) -> None:
        image, scale = self._mini(area, side)
        c.save()
        c.translate(x, y)
        c.clipRect(skia.Rect.MakeWH(side, side))
        c.drawImage(image, 0, 0)
        k = scale / self.zoom
        c.drawRect(skia.Rect.MakeXYWH(corner[0] * k, corner[1] * k, MAP_WIDTH * k, HEIGHT * k), _paint(INK, 0.8, 2))
        for name in self.log.names:
            place = self.log.tracks[name].at(t)
            if place and self._on(area, place):
                cx, cy = area.cell(*place[:2])
                c.drawCircle(cx * scale, cy * scale, 5, _paint(GROUND))
                c.drawCircle(cx * scale, cy * scale, 4, _paint(self.colors[name]))
        c.restore()

    def _news(self, c: skia.Canvas, t: float, x: float, y: float, wide: float) -> None:
        """The last kills and deaths, the newest first, as many as fit."""
        room = max(int((HEIGHT - 62 - y) // 27) + 1, 0)
        last = [e for e in self.log.events if self.since <= e.t <= t][-room:] if room else []
        for e in reversed(last):
            text = {"kill": f"× {e.what}", "died": "смерть" + (f": {e.what}" if e.what else ""), "revived": "знову в грі"}[e.kind]
            while self._fonts["text"].measureText(text) > wide - 110:
                text = text[:-2] + "…"
            alpha = 1.0 if t - e.t < 20 else 0.6
            self._text(c, f"{datetime.fromtimestamp(e.t, self.tz):%H:%M:%S}", x, y, "text", SOFT, alpha)
            c.drawCircle(x + 94, y - 6, 6, _paint(self.colors[e.who], alpha))
            self._text(c, text, x + 110, y, "text", INK, alpha)
            y += 27
