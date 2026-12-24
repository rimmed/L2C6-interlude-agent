"""
What happened on the map in a playeraction log: where the characters walked and stood, where the monsters were, and
the stops before a target, each with what the geodata says of the way to it.

    python -m geo.replay ../l2_playeractions/playeraction20017.log --names Gardric Vexara --out party.html

The page is one file: the floor of the level the party played on with the walls of the geodata (the closed sides of a
cell, NSWE), the tracks, the monsters, the stops and a slider for the time.
"""

from __future__ import annotations

import argparse
import base64
import bisect
import json
import math
import sys
import tempfile
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from l2_agent.geomap import CELL, GeoMap
from l2_agent.knowledge import Point
from l2_NN.tools import playeraction_v2 as v2

from .townmap import write_rgb

#: a stop: an order to attack a target farther than this, no step and no hit for so long
FAR, STOP_S = 75.0, 2.5
#: a step shorter than this is none (the last bit of a walk, a correction by the server)
STEP = 30.0
#: a line of the character's own this long after the last one: it was away, not standing
GAP_S = 25.0
#: a monster's place is kept again when it moved this far
MOB_STEP = 24.0
#: Ultimate Defense: whoever casts it cannot move until it ends
ROOTED = 110
#: an attacker strikes from this far (the weapon's reach and the two bodies)
REACH = 40.0
#: height around the played level that still belongs to it
LEVEL = 200
#: pixels of a cell on the page's map
PX = 6
SHUT = ((1, "right"), (2, "left"), (4, "bottom"), (8, "top"))  # NSWE bits: east, west, south, north


@dataclass
class Stop:
    """A character that stood before its target: where, how long, and the way to the target on the geodata."""

    name: str
    at: str
    t: float
    seconds: float
    x: int
    y: int
    z: int
    target: int
    #: where the target was at the longest look at it, and how far
    tx: int
    ty: int
    distance: float
    #: the server saw the target from there (``sel ... los``)
    los: bool
    orders: int
    moves: int
    #: straight: the server lets a character walk there; attack: an attack order gets there (``GeoMap.last_free``);
    #: margin: a free line of 16 units on each side as well
    straight: bool | None = None
    attack: bool | None = None
    margin: bool | None = None
    #: how far an attack order walks before the server stops it
    free: float | None = None
    #: what held the character, by the log and the geodata
    cause: str = ""
    #: length of the way round, ``None`` when there is none; how near to the target it ends
    way: float | None = None
    way_end: float | None = None
    route: list[tuple[int, int]] = field(default_factory=list)


class MapReplay:
    """The tracks of a log over the geodata."""

    def __init__(self, geomap: GeoMap | None = None):
        self.geomap = geomap or GeoMap()
        #: name -> [(time, x, y, z)], where the character was seen, a place once at its first and last line there
        self.tracks: dict[str, list[tuple]] = defaultdict(list)
        #: monster -> [(time, x, y)]
        self.mobs: dict[int, list[tuple]] = defaultdict(list)
        self.kinds: dict[int, int] = {}
        #: name -> its lines: (time, event, x, y, z, target, distance, los, place of the target)
        self.lines: dict[str, list[tuple]] = defaultdict(list)
        #: name -> [(from, until)] of its Ultimate Defense
        self.rooted: dict[str, list[tuple[float, float]]] = defaultdict(list)
        self.start = 0.0

    def load(self, log: Path | str) -> "MapReplay":
        """Read the character tracks and the monsters' places."""
        with open(log, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = v2.LINE.match(line.rstrip("\n"))
                if m is None or m["event"] not in v2.EVENTS or not m["rest"]:
                    continue
                payload, blocks = v2.split_tail(m["rest"])
                if "me" not in blocks:
                    continue
                me = v2.parse_me(blocks["me"])
                t = datetime.strptime(f"{m['date']} {m['time']}", "%Y.%m.%d %H:%M:%S.%f").timestamp()
                self.start = self.start or t
                if m["event"] == "EFFECT" and f"[{ROOTED}] " in payload:
                    self.rooted[m["character"]].append((t, t + float(payload.rpartition(" ")[2].rstrip("s"))))
                self._step(self.tracks[m["character"]], (t, me["x"], me["y"], me["z"]))
                places = self._monsters(t, me, blocks.get("env", ""))
                target, sel = self._target(m["event"], payload), v2.parse_sel(blocks.get("sel", ""))
                self.lines[m["character"]].append((t, m["event"], me["x"], me["y"], me["z"], target, sel.get("distance"),
                                                   sel.get("los"), places.get(target), me["sit"]))
        return self

    @staticmethod
    def _step(track: list[tuple], place: tuple) -> None:
        if len(track) > 1 and track[-1][1:] == track[-2][1:] == place[1:]:
            track[-1] = place
        else:
            track.append(place)

    def _monsters(self, t: float, me: dict, env: str) -> dict[int, tuple[int, int]]:
        """The monsters' places from their distance and bearing (0 north, 90 east) as this character saw them."""
        out = {}
        for mob in v2.parse_env(env)["monsters"] if env else ():
            oid, far, bearing = mob["object_id"], mob["distance"], mob["bearing"]
            if oid is None or far is None or bearing is None:
                continue
            a = math.radians(bearing)
            spot = out[oid] = (round(me["x"] + far * math.sin(a)), round(me["y"] - far * math.cos(a)))
            track = self.mobs[oid]
            self.kinds[oid] = mob["npc_id"]
            if not track or math.dist(track[-1][1:], spot) > MOB_STEP + far / 60:  # a whole degree is far/57 units
                track.append((t, *spot))
        return out

    @staticmethod
    def _target(event: str, payload: str) -> int | None:
        ref = {"ATTACK": payload, "TARGET": payload, "SKILL": payload.partition(" -> ")[2]}.get(event)
        parsed = v2.parse_ref(ref) if ref else None
        return parsed.get("object_id") if parsed and parsed["kind"] == "npc" else None

    def stops(self, names: list[str] | None = None) -> list[Stop]:
        """The stops before a target, without the geodata's word on them."""
        out = []
        for name in names or list(self.lines):
            lines, i = self.lines[name], 0
            while i < len(lines):
                first = lines[i]
                if first[1] != "ATTACK" or (first[6] or 0) <= FAR or first[8] is None:
                    i += 1
                    continue
                j = i  # the lines at this spot without a blow
                while j + 1 < len(lines) and lines[j + 1][0] - lines[j][0] <= GAP_S and lines[j][1] != "DMG" \
                        and math.dist(lines[j + 1][2:4], first[2:4]) <= STEP:
                    j += 1
                # it ended when the character was seen elsewhere, or hit something
                end = lines[j][0] if lines[j][1] == "DMG" or j + 1 == len(lines) or lines[j + 1][0] - lines[j][0] > GAP_S \
                    else lines[j + 1][0]
                seen = [q for q in lines[i:j + 1] if q[1] == "ATTACK" and (q[6] or 0) > FAR and q[8] is not None]
                if end - first[0] >= STOP_S:
                    stop = self._stop(name, end - first[0], first, seen, lines[i:j + 1])
                    stop.cause = self._other_cause(name, first, lines[i:j + 1])
                    out.append(stop)
                i = j + 1
        return sorted(out, key=lambda s: s.t)

    def _other_cause(self, name: str, first: tuple, lines: list[tuple]) -> str:
        """What but the map could hold the character."""
        if any(a <= first[0] <= b for a, b in self.rooted[name]):
            return "cannot move (Ultimate Defense)"
        if first[9]:
            return "was getting up"
        if any(k[1] == "SKILL" for k in lines) or len({k[5] for k in lines if k[5]}) > 1:
            return "a cast, or it went from one target to another"
        return "unknown"

    @staticmethod
    def _stop(name: str, seconds: float, first: tuple, seen: list[tuple], lines: list[tuple]) -> Stop:
        q = seen[len(seen) // 2]
        x, y = q[2:4]
        far, (mx, my) = q[6], q[8]
        near = math.dist((x, y), (mx, my)) or 1.0  # the distance is exact, the bearing a whole degree
        return Stop(name, datetime.fromtimestamp(first[0]).strftime("%H:%M:%S"), first[0], round(seconds, 1), x, y, q[4],
                    q[5], round(x + (mx - x) * far / near), round(y + (my - y) * far / near), far, bool(q[7]),
                    sum(k[1] == "ATTACK" for k in lines), sum(k[1] == "MOVE" for k in lines))

    def stalls(self, names: list[str] | None = None) -> list[Stop]:
        """The stops before a target, each with the way to it on the geodata."""
        out = self.stops(names)
        for s in out:
            self.judge(s)
        return out

    def judge(self, s: Stop) -> None:
        geomap = self.geomap
        here = Point(s.x, s.y, s.z)
        spot = Point(s.tx, s.ty, geomap.height_near(s.tx, s.ty, s.z) or s.z)
        s.straight = geomap.straight(here, spot, strict=False)
        end, s.attack = geomap.last_free(here, spot, REACH)
        s.free = round(here.distance(end.x, end.y), 1)
        if not s.attack:
            s.cause = "the map: a wall or a cell beside a wall on the straight line"
        dx, dy = (spot.x - s.x) * CELL / (s.distance or 1), (spot.y - s.y) * CELL / (s.distance or 1)
        s.margin = s.straight and all(
            geomap.straight(Point(round(s.x + k * dy), round(s.y - k * dx), s.z),
                            Point(round(spot.x + k * dy), round(spot.y - k * dx), spot.z), strict=False) for k in (-1, 1))
        route = geomap.find_path(here, spot)
        if route:
            points = [here, *route]
            s.way = round(sum(a.distance(b.x, b.y) for a, b in zip(points, points[1:])), 1)
            s.way_end = round(route[-1].distance(spot.x, spot.y), 1)
            s.route = [(p.x, p.y) for p in points]

    # ------------------------------------------------------------------
    # The page
    # ------------------------------------------------------------------

    def box(self, names: list[str]) -> tuple[int, int, int, int, int]:
        """The cells x0, y0, x1, y1 the characters walked over (with room around) and the height of their level."""
        places = np.array([p[1:] for n in names for p in self.tracks[n]])
        level = int(np.median(places[:, 2]))
        places = places[np.abs(places[:, 2] - level) <= LEVEL]
        lo, hi = np.percentile(places[:, :2], 1, axis=0), np.percentile(places[:, :2], 99, axis=0)
        x0, y0 = ((lo - 600) // CELL).astype(int)
        x1, y1 = ((hi + 600) // CELL).astype(int)
        return int(x0), int(y0), int(x1), int(y1), level

    def floor(self, x0: int, y0: int, x1: int, y1: int, level: int) -> np.ndarray:
        """The floor of the level as an RGB image, ``PX`` pixels a cell, with the closed sides of the cells drawn."""
        img = np.full(((y1 - y0) * PX, (x1 - x0) * PX, 3), 24, np.uint8)
        for cx in range(x0, x1):
            for cy in range(y0, y1):
                here = self.geomap.layer(cx, cy, level)
                if here is None or abs(here[0] - level) > LEVEL:
                    continue
                height, nswe = here
                px, py = (cx - x0) * PX, (cy - y0) * PX
                cell = img[py:py + PX, px:px + PX]
                if nswe == 0:
                    cell[:] = (70, 45, 45)
                    continue
                shade = max(-40, min(40, (height - level) // 3))
                cell[:] = (150 + shade, 150 + shade, 142 + shade) if nswe == 15 else (118 + shade, 112 + shade, 96 + shade)
                for bit, side in SHUT:
                    if not nswe & bit:
                        part = {"right": cell[:, -1:], "left": cell[:, :1], "bottom": cell[-1:], "top": cell[:1]}[side]
                        part[:] = (200, 60, 40)
        return img

    def page(self, out: Path | str, names: list[str] | None = None, stops: list[Stop] | None = None) -> Path:
        """Write the page; ``names``: the characters whose stops are shown (default all)."""
        stops = self.stalls(names) if stops is None else stops
        shown = list(self.tracks)
        x0, y0, x1, y1, level = self.box(shown)
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "floor.png"
            write_rgb(png, self.floor(x0, y0, x1, y1, level))
            picture = base64.b64encode(png.read_bytes()).decode()
        t0 = self.start
        inside = lambda x, y: x0 * CELL <= x < x1 * CELL and y0 * CELL <= y < y1 * CELL  # noqa: E731
        data = {
            "box": [x0 * CELL, y0 * CELL, x1 * CELL, y1 * CELL], "scale": PX / CELL,
            "start": datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M:%S"),
            "clock": (datetime.fromtimestamp(t0) - datetime.fromtimestamp(t0).replace(hour=0, minute=0, second=0,
                                                                                    microsecond=0)).total_seconds(),
            "tracks": {n: [[round(p[0] - t0, 1), p[1], p[2]] for p in self.tracks[n]] for n in shown},
            "mobs": {oid: [[round(p[0] - t0, 1), p[1], p[2]] for p in track] for oid, track in self.mobs.items()
                     if any(inside(*p[1:]) for p in track)},
            "stops": [{**asdict(s), "t": round(s.t - t0, 1)} for s in stops],
        }
        text = PAGE.replace("__PICTURE__", picture).replace("__DATA__", json.dumps(data, separators=(",", ":")))
        out = Path(out)
        out.write_text(text, encoding="utf-8")
        return out

    def place(self, name: str, t: float) -> tuple[int, int, int] | None:
        """Where the character was last seen at the time ``t``."""
        track = self.tracks[name]
        i = bisect.bisect_right(track, t, key=lambda p: p[0])
        return track[i - 1][1:] if i else None


def table(stops: list[Stop]) -> str:
    """The stops as a Markdown table."""
    def yes(v):
        return "-" if v is None else "yes" if v else "no"

    rows = ["| time | who | at | s | target | server sight | straight | margin 16 | attack order | gets | way round | cause |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for s in stops:
        way = "none" if s.way is None else f"{s.way:.0f} (ends {s.way_end:.0f} from it)"
        rows.append(f"| {s.at} | {s.name} | {s.x},{s.y} | {s.seconds} | {s.tx},{s.ty} d{s.distance:.0f} | {yes(s.los)} | "
                    f"{yes(s.straight)} | {yes(s.margin)} | {yes(s.attack)} | {s.free:.0f} | {way} | {s.cause} |")
    return "\n".join(rows)


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Map replay</title>
<meta name="claude:search" content="Replay of a party play log on the server's geodata: the floor plan with walls, the
tracks of the characters, the monsters, the places where an attacker stood before its target, and a time slider.">
<meta name="viewport" content="width=device-width"><style>
:root{color-scheme:dark;font:14px/1.4 system-ui,sans-serif;background:#181818;color:#ddd}
body{margin:0;display:grid;grid-template-columns:1fr 21rem;height:100vh}
#view{overflow:auto;position:relative}#view canvas{position:absolute;left:0;top:0}
aside{padding:.8rem;overflow:auto;background:#222}input[type=range]{width:100%}
.stop{display:block;width:100%;text-align:left;background:none;border:0;border-bottom:1px solid #333;color:inherit;
padding:.35rem 0;font:inherit;cursor:pointer}.stop:hover{background:#2c2c2c}small{color:#999}
label{display:block;margin:.3rem 0}@media(max-width:50rem){body{grid-template:55vh 45vh/1fr}}b.no{color:#ff7a5c}
</style></head><body><div id="view"><canvas id="floor"></canvas><canvas id="over"></canvas></div>
<aside><div id="clock"></div><input type="range" id="time" min="0" step="0.5">
<label>Trail, s <input type="number" id="trail" value="60" min="0" style="width:5rem"></label>
<label><input type="checkbox" id="whole"> whole tracks</label>
<p><small>Light: open cells. Brown: cells with a closed side (red line) - an attack order stops there. Dashed: the
straight way to the target, green: the way round on the geodata.</small></p><div id="stops"></div></aside>
<script>
const D=__DATA__,S=D.scale,[X0,Y0,X1,Y1]=D.box,$=i=>document.getElementById(i);
const W=(X1-X0)*S,H=(Y1-Y0)*S,colors=["#ffd54a","#4fc3f7","#ba68c8","#81c784","#ff8a65","#f06292"];
for(const c of["floor","over"]){$(c).width=W;$(c).height=H}
const img=new Image;img.onload=()=>$("floor").getContext("2d").drawImage(img,0,0);
img.src="data:image/png;base64,__PICTURE__";
const g=$("over").getContext("2d"),P=(x,y)=>[(x-X0)*S,(y-Y0)*S],names=Object.keys(D.tracks);let picked=null;
const last=(tr,t)=>{let a=0,b=tr.length;while(a<b){const m=a+b>>1;tr[m][0]<=t?a=m+1:b=m}return a-1};
const clock=t=>{const s=Math.floor(D.clock+t);return[s/3600|0,s/60%60|0,s%60].map(v=>String(v).padStart(2,"0")).join(":")};
$("time").max=Math.max(...names.map(n=>D.tracks[n].at(-1)[0]));
function path(points,color,width,dash){g.setLineDash(dash||[]);g.strokeStyle=color;g.lineWidth=width;g.beginPath();
points.forEach((p,i)=>{const q=P(p[0],p[1]);i?g.lineTo(...q):g.moveTo(...q)});g.stroke();g.setLineDash([])}
function dot(x,y,r,color,text){const q=P(x,y);g.fillStyle=color;g.beginPath();g.arc(...q,r,0,7);g.fill();
if(text){g.font="12px system-ui";g.fillStyle="#000";g.fillText(text,q[0]+7,q[1]+5);g.fillStyle=color;g.fillText(text,q[0]+6,q[1]+4)}}
function draw(){const t=+$("time").value,trail=$("whole").checked?1e9:+$("trail").value;g.clearRect(0,0,W,H);
$("clock").textContent=D.start.slice(0,10)+" "+clock(t);
for(const id in D.mobs){const tr=D.mobs[id],i=last(tr,t);if(i>=0&&t-tr[i][0]<120)dot(tr[i][1],tr[i][2],3,"#e53935")}
names.forEach((n,k)=>{const tr=D.tracks[n],i=last(tr,t);if(i<0)return;const pts=[];
for(let j=i;j>=0&&t-tr[j][0]<=trail;j--)pts.push(tr[j].slice(1));path(pts,colors[k%6],1.5);
dot(tr[i][1],tr[i][2],5,colors[k%6],n)});
D.stops.forEach(s=>{const q=P(s.x,s.y);g.strokeStyle=s.attack?"#ffb300":"#ff1744";g.lineWidth=s===picked?3:1.5;
g.beginPath();g.arc(...q,9,0,7);g.stroke()});
if(picked){path([[picked.x,picked.y],[picked.tx,picked.ty]],"#fff",1.5,[5,4]);path(picked.route,"#00e676",2);
dot(picked.tx,picked.ty,4,"#ff1744","target")}}
D.stops.forEach(s=>{const b=document.createElement("button");b.className="stop";const no=v=>v?"yes":"<b class=no>no</b>";
b.innerHTML=`${s.at} ${s.name} - ${s.seconds} s<br><small>${s.distance|0} from the target; attack order gets there: ${no(s.attack)}
(${s.free} units), straight: ${no(s.straight)}, server sight: ${no(s.los)}, way round: ${s.way??"none"}<br>${s.cause}</small>`;
b.onclick=()=>{picked=s;$("time").value=s.t;draw();const q=P(s.x,s.y);
$("view").scrollTo(q[0]-$("view").clientWidth/2,q[1]-$("view").clientHeight/2)};$("stops").append(b)});
for(const i of["time","trail","whole"])$(i).oninput=draw;$("time").value=0;draw();
if(D.stops.length)$("stops").firstChild.click();
</script></body></html>
"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--names", nargs="+", help="whose stops to look for (default: everybody's)")
    ap.add_argument("--out", help="write the page here")
    ap.add_argument("--json", help="write the stops here")
    args = ap.parse_args()
    replay = MapReplay().load(args.log)
    stops = replay.stalls(args.names)
    print(table(stops))
    print(f"\n{len(stops)} stop(s), {sum(s.seconds for s in stops):.0f} s", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps([asdict(s) for s in stops], indent=1))
    if args.out:
        print(replay.page(args.out, args.names, stops), file=sys.stderr)


if __name__ == "__main__":
    main()
