"""
World map on the training dashboard: ``/map`` (page) with the relief of the geodata and every online character live.

Data, all read-only:

* the relief tiles of ``worldmap_tiles`` (``checkpoints/worldmap_tiles/{z}/{x}/{y}.png``), served as ``/map/tiles/...``;
* the static layers (``/api/map/static``, built once): the towns and other zones of ``l2jc6_zones.parquet``, the
  starting areas of the agents (``l2_agent.regions``), the NPCs and the monster spawns (``l2_agent.knowledge``);
* the online characters (``/api/map/players``): the game server's world map exporter
  (``WorldMapExporter.java``, ``GET /worldmap/players`` with a bearer token) asked once a second by a thread of the
  dashboard - the token stays here, the browser only sees the cleaned snapshot - and joined with the agents' status
  files (``checkpoints/agent/status/<account>.json``: plan step, area, deaths, quests);
* a ring buffer of every character's positions (``TRACK_S`` seconds, a point every ``TRACK_STEP_S``) for the track of
  the one clicked (``/api/map/track?id=<objectId>``);
* where the agents got stuck or died, from their logs (``checkpoints/agent/fleet/<account>.log``, lines
  ``Stuck at (x, y, z) on the way to ...`` and ``Died at (x, y, z)``) read incrementally (``/api/map/events``): the
  layer that shows the bad spots of the geodata.
"""

from __future__ import annotations

import gzip
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from array import array
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
TILES = ROOT / "checkpoints" / "worldmap_tiles"
STATIC = Path(__file__).resolve().parent / "static"
AGENT_DIR = ROOT / "checkpoints" / "agent"
#: seconds between two asks to the game server, and the age past which its snapshot counts as stale
POLL_S = 1.0
STALE_S = 10.0
#: the track kept per character: this many seconds, a point every TRACK_STEP_S
TRACK_S = 3600
TRACK_STEP_S = 2.0
#: a character offline this long loses its track
TRACK_FORGET_S = 3600
#: seconds between rereads of the agents' status files and logs
STATUS_S = 5.0
LOGS_S = 10.0
#: events kept per agent log
EVENTS_PER_ACCOUNT = 3000
EVENT_LINE = re.compile(r"^(\d\d:\d\d:\d\d) \w (\S+): (Stuck|Died) at \((-?\d+), (-?\d+), (-?\d+)\)")
#: fields of a character passed to the browser (anything else from the server is dropped)
PLAYER_FIELDS = ("objectId", "name", "classId", "level", "race", "x", "y", "z", "heading", "hp", "maxHp", "mp",
                 "maxMp", "dead", "inCombat", "sitting", "pvpFlag", "karma", "group", "targetId")
#: zone types drawn on the map (the water is in the relief; the rest are rules, not places)
ZONE_TYPES = ("TownZone", "PeaceZone", "CastleZone", "SiegeZone", "ClanHallZone", "BossZone", "ArenaZone",
              "OlympiadStadiumZone", "SwampZone", "DamageZone", "JailZone", "MotherTreeZone", "NoLandingZone")
#: NPC types that are not shown as NPCs (monsters go to their own layer)
MONSTER_TYPES = ("Monster", "RaidBoss", "GrandBoss", "FeedableBeast", "FriendlyMob")
HIDDEN_TYPES = ("Chest", "FlyTerrainObject", "Artefact", "BroadcastingTower")


def read_token(path: str | None) -> str:
    """The exporter's token: from ``path`` (which must not be readable by others), else ``L2_WORLDMAP_TOKEN``."""
    if path:
        p = Path(path).expanduser()
        if p.stat().st_mode & 0o077:
            raise PermissionError(f"{p} is readable by others: chmod 600 it")
        return p.read_text().strip()
    return os.environ.get("L2_WORLDMAP_TOKEN", "").strip()


class Track:
    """Ring buffer of a character's positions: time (s), x, y."""

    __slots__ = ("t", "x", "y", "next", "size", "seen")

    def __init__(self, capacity: int):
        self.t = array("I", bytes(4 * capacity))
        self.x = array("i", bytes(4 * capacity))
        self.y = array("i", bytes(4 * capacity))
        self.next = self.size = 0
        self.seen = 0.0

    def add(self, t: float, x: int, y: int) -> None:
        cap = len(self.t)
        last = (self.next - 1) % cap
        if self.size and self.x[last] == x and self.y[last] == y:
            self.t[last] = int(t)  # standing still: one point, moved forward in time
        else:
            self.t[self.next], self.x[self.next], self.y[self.next] = int(t), x, y
            self.next = (self.next + 1) % cap
            self.size = min(self.size + 1, cap)
        self.seen = t

    def points(self) -> list[list[int]]:
        cap = len(self.t)
        start = (self.next - self.size) % cap
        return [[self.t[i % cap], self.x[i % cap], self.y[i % cap]] for i in range(start, start + self.size)]


class FleetLogs:
    """Stuck and death spots of the agents, read from the ends of their logs."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.offsets: dict[Path, int] = {}
        #: account -> [[time "HH:MM:SS", kind 0 stuck / 1 died, x, y, z, day "YYYY-MM-DD"], ...]
        self.events: dict[str, list] = {}

    def update(self) -> None:
        if not self.directory.exists():
            return
        for path in self.directory.glob("*.log"):
            try:
                size = path.stat().st_size
                offset = self.offsets.get(path, 0)
                if size < offset:  # a new run truncated the log
                    offset = 0
                    self.events.pop(path.stem, None)
                if size == offset:
                    continue
                day = time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))
                with open(path, "rb") as f:
                    f.seek(offset)
                    chunk = f.read(size - offset)
                end = chunk.rfind(b"\n") + 1  # a line still being written waits for the next read
                self.offsets[path] = offset + end
                found = self.events.setdefault(path.stem, [])
                for line in chunk[:end].decode("utf-8", "replace").splitlines():
                    if "Stuck at" not in line and "Died at" not in line:
                        continue
                    m = EVENT_LINE.match(line)
                    if m:
                        found.append([m[1], 1 if m[3] == "Died" else 0, int(m[4]), int(m[5]), int(m[6]), day])
                del found[:-EVENTS_PER_ACCOUNT]
            except OSError as exc:
                log.debug("Log %s: %s", path, exc)


class WorldMap:
    """The data behind ``/map``; a thread keeps the live part fresh while ``url`` is set."""

    def __init__(self, url: str | None, token: str):
        self.url, self._token = url, token
        self._lock = threading.Lock()
        self._players: list[dict] = []
        self._players_json = gzip.compress(json.dumps({"players": [], "error": "no data yet"}).encode())
        self._fetched = 0.0
        self._error: str | None = None if url else "the game server is not configured (--worldmap-url)"
        self._server_time = 0
        self.tracks: dict[int, Track] = {}
        self._track_at = 0.0
        self._status: dict[str, dict] = {}  # character name -> agent status
        self._status_at = 0.0
        self.logs = FleetLogs(AGENT_DIR / "fleet")
        self._logs_at = 0.0
        self._static: bytes | None = None
        self._static_lock = threading.Lock()
        threading.Thread(target=self._run, name="worldmap", daemon=True).start()

    # ------------------------------------------------------------------
    # The live part
    # ------------------------------------------------------------------

    def _run(self) -> None:
        while True:
            started = time.monotonic()
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 - the thread must live on
                log.warning("World map: %r", exc)
            time.sleep(max(0.05, POLL_S - (time.monotonic() - started)))

    def _tick(self) -> None:
        now = time.time()
        if now - self._status_at >= STATUS_S:
            self._status_at = now
            self._read_status()
        if now - self._logs_at >= LOGS_S:
            self._logs_at = now
            self.logs.update()
        if not self.url:
            return
        try:
            raw = self._fetch()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            with self._lock:
                self._error = _describe(exc)
            return
        players = [self._clean(p) for p in raw.get("players", [])]
        with self._lock:
            self._players = players
            self._server_time = int(raw.get("time", 0))
            self._fetched = now
            self._error = None
            if now - self._track_at >= TRACK_STEP_S:
                self._track_at = now
                for p in players:
                    track = self.tracks.get(p["objectId"])
                    if track is None:
                        track = self.tracks[p["objectId"]] = Track(int(TRACK_S / TRACK_STEP_S))
                    track.add(now, p["x"], p["y"])
                for oid in [o for o, t in self.tracks.items() if now - t.seen > TRACK_FORGET_S]:
                    del self.tracks[oid]
            body = {"time": self._server_time, "fetched": now, "players": players, "error": None}
            self._players_json = gzip.compress(json.dumps(body, separators=(",", ":")).encode(), 5)

    def _fetch(self) -> dict:
        request = urllib.request.Request(self.url, headers={"Authorization": f"Bearer {self._token}",
                                                            "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(request, timeout=3) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
        return json.loads(body)

    def _clean(self, raw: dict) -> dict:
        """The whitelisted fields of a character, plus the agent's plan when it is one of ours."""
        p = {k: raw[k] for k in PLAYER_FIELDS if k in raw}
        p["objectId"], p["x"], p["y"] = int(p.get("objectId", 0)), int(p.get("x", 0)), int(p.get("y", 0))
        summon = raw.get("summon")
        if isinstance(summon, dict):
            p["summon"] = {k: int(summon[k]) for k in ("npcId", "x", "y") if k in summon}
        status = self._status.get(str(p.get("name", "")))
        if status:
            step = status.get("step")
            p["agent"] = {"step": " ".join(str(s) for s in step) if isinstance(step, list) else str(step or ""),
                          "result": str(status.get("result") or ""), "area": str(status.get("area") or ""),
                          "deaths": int(status.get("deaths") or 0),
                          "quests": [int(q) for q in status.get("done_quests") or [] if str(q).isdigit()],
                          "updated": float(status.get("time") or 0)}
        return p

    def _read_status(self) -> None:
        found: dict[str, dict] = {}
        directory = AGENT_DIR / "status"
        if directory.exists():
            for path in directory.glob("*.json"):
                try:
                    status = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if status.get("name"):
                    found[str(status["name"])] = status
        self._status = found

    def players_gz(self) -> bytes:
        """The last snapshot as gzipped JSON (an error and no characters when it is stale)."""
        with self._lock:
            if self._error or (self.url and time.time() - self._fetched > STALE_S):
                body = {"players": self._players if time.time() - self._fetched <= STALE_S else [],
                        "error": self._error or "the snapshot is stale", "fetched": self._fetched}
                return gzip.compress(json.dumps(body, separators=(",", ":")).encode(), 5)
            return self._players_json

    def track(self, object_id: int) -> dict:
        with self._lock:
            track = self.tracks.get(object_id)
            points = track.points() if track else []
            player = next((p for p in self._players if p["objectId"] == object_id), None)
        body: dict = {"objectId": object_id, "points": points, "step": TRACK_STEP_S, "events": []}
        name = player.get("name") if player else None
        status = self._status.get(str(name)) if name else None
        if status:
            body["events"] = self.logs.events.get(str(status.get("account")), [])[-500:]
        return body

    def events(self) -> dict:
        """Every stuck and death spot of the agents' logs: [[x, y, z, kind, agent index, time, day], ...]."""
        names = {str(s.get("account")): n for n, s in self._status.items()}
        agents, rows = [], []
        for i, (account, events) in enumerate(sorted(self.logs.events.items())):
            agents.append(names.get(account, account))
            rows += [[e[2], e[3], e[4], e[1], i, e[0], e[5]] for e in events]
        return {"agents": agents, "events": rows}

    # ------------------------------------------------------------------
    # The static part
    # ------------------------------------------------------------------

    def static_gz(self) -> bytes:
        with self._static_lock:
            if self._static is None:
                self._static = gzip.compress(json.dumps(static_layers(), separators=(",", ":")).encode(), 6)
            return self._static

    @staticmethod
    def tile(z: int, x: int, y: int) -> bytes | None:
        path = TILES / str(z) / str(x) / f"{y}.png"
        return path.read_bytes() if path.is_file() else None

    @staticmethod
    def tiles_meta() -> dict:
        path = TILES / "meta.json"
        return json.loads(path.read_text()) if path.exists() else {}


def static_layers() -> dict:
    """Zones, starting areas, NPCs and monster spawns (one JSON, read once by the page)."""
    import pandas as pd

    from l2_agent.kbservice.tables import KbTables
    from l2_agent.knowledge import TALKING_ISLAND
    from l2_agent.regions import GLUDIN, GLUDIO, RACE_NAMES, REGIONS

    k = KbTables()
    zones = []
    for z in k.zones[k.zones["type"].isin(ZONE_TYPES)].itertuples():
        nodes = [[int(n[0]), int(n[1])] for n in (z.nodes if z.nodes is not None else [])]
        if not nodes:
            continue
        zone = {"name": str(z.name), "type": str(z.type), "shape": str(z.shape), "nodes": nodes}
        if z.shape == "Cylinder" and not pd.isna(z.radius):
            zone["radius"] = int(z.radius)
        zones.append(zone)

    areas = []
    for race, region in REGIONS.items():
        a = region.area
        areas.append({"name": a.name, "race": RACE_NAMES[race], "box": [a.x_min, a.y_min, a.x_max, a.y_max]})
    for a in (GLUDIN, GLUDIO):
        areas.append({"name": a.name, "race": "travel", "box": [a.x_min, a.y_min, a.x_max, a.y_max]})
    if not any(a["name"] == TALKING_ISLAND.name for a in areas):
        t = TALKING_ISLAND
        areas.append({"name": t.name, "race": "human", "box": [t.x_min, t.y_min, t.x_max, t.y_max]})

    quest_npcs: set[int] = set()
    for row in k.quests.itertuples():
        for npc in row.start_npcs if row.start_npcs is not None else []:
            try:
                quest_npcs.add(int(npc))
            except (TypeError, ValueError):
                pass
    npcs = k.npcs
    spawns = k.spawns.merge(npcs[["name", "title", "type", "level", "is_aggressive"]], left_on="npc_id",
                            right_index=True)
    people = spawns[~spawns["type"].isin(MONSTER_TYPES + HIDDEN_TYPES)]
    npc_rows = [[int(r.cx), int(r.cy), int(r.npc_id), str(r.name), str(r.title or ""), str(r.type), int(r.level),
                 int(r.npc_id) in quest_npcs] for r in people.itertuples()]
    monsters = spawns[spawns["type"].isin(MONSTER_TYPES)]
    kinds = {}
    for r in monsters.drop_duplicates("npc_id").itertuples():
        kinds[int(r.npc_id)] = [str(r.name), int(r.level), bool(r.is_aggressive), str(r.type)]
    monster_rows = [[int(r.cx), int(r.cy), int(r.npc_id), int(r.count)] for r in monsters.itertuples()
                    if not (math.isnan(r.cx) or math.isnan(r.cy))]
    from .report import class_names

    return {"zones": zones, "areas": areas, "npcs": npc_rows, "monsters": monster_rows, "monsterKinds": kinds,
            "classes": class_names(), "tiles": WorldMap.tiles_meta()}


def _describe(exc: Exception) -> str:
    """An error for the page, without the URL's secrets (there are none in it, but no header is ever echoed)."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"the game server answered {exc.code}"
    if isinstance(exc, urllib.error.URLError):
        return f"the game server is unreachable ({exc.reason})"
    return f"bad answer from the game server ({type(exc).__name__})"
