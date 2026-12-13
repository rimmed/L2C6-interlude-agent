"""
The world map page of the training dashboard (``/map``); its data is ``world_map``'s (``/api/map/*``).

Leaflet (``static/leaflet``, served by the dashboard, so the page works without the internet) shows the relief tiles
in a ``CRS.Simple`` whose latitude is the game's ``y`` (growing south) and longitude its ``x``. Zones and areas are
Leaflet vectors; the characters, NPCs, monster spawns, track and stuck / death spots are drawn on two canvases of
the page's own (the live one redrawn while the characters glide, the other one when the view changes), which keeps
a thousand characters and twenty thousand spawns smooth.
"""

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>World map</title>
<link rel="stylesheet" href="/map/static/leaflet/leaflet.css">
<style>
  :root { --bg:#f6f7f9; --card:#fff; --ink:#1d2433; --muted:#6b7385; --line:#e3e6ec; --accent:#2f6fdb; --bad:#c2410c; }
  @media (prefers-color-scheme: dark) { :root { --bg:#12151b; --card:#1b2029; --ink:#e7eaf0; --muted:#98a0b3; --line:#2b3240;
          --accent:#6ea2ff; --bad:#ff9a5c; } }
  * { box-sizing:border-box; }
  html, body { height:100%; margin:0; }
  body { background:var(--bg); color:var(--ink); font:13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; display:flex; flex-direction:column; }
  header { display:flex; gap:12px; align-items:center; padding:8px 16px; border-bottom:1px solid var(--line); background:var(--card); flex-wrap:wrap; }
  header h1 { font-size:16px; margin:0 8px 0 0; }
  header a { color:var(--muted); }
  .badge { padding:1px 8px; border-radius:999px; font-size:12px; font-weight:600; border:1px solid var(--line); color:var(--muted); font-variant-numeric:tabular-nums; }
  .badge.bad { color:var(--bad); border-color:var(--bad); }
  #wrap { flex:1; display:flex; min-height:0; position:relative; }
  #map { flex:1; background:rgb(24,28,33); }
  #side { width:310px; overflow:auto; border-left:1px solid var(--line); background:var(--card); padding:10px 14px 30px; }
  #side h2 { font-size:12px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); margin:14px 0 6px; }
  #side label { display:flex; align-items:center; gap:6px; margin:2px 0; cursor:pointer; }
  #side .row { display:flex; gap:6px; align-items:center; flex-wrap:wrap; }
  input[type=text], input[type=number] { font:inherit; padding:3px 6px; border-radius:6px; border:1px solid var(--line); background:var(--bg); color:var(--ink); }
  input[type=number] { width:58px; }
  input[type=text] { width:100%; }
  .sw { display:inline-block; width:11px; height:11px; border-radius:50%; flex:none; }
  .sq { border-radius:2px; }
  .count { margin-left:auto; color:var(--muted); font-variant-numeric:tabular-nums; }
  #sel { border:1px solid var(--line); border-radius:8px; padding:8px 10px; display:none; }
  #sel .row { flex-wrap:nowrap; }
  #sel .name { font-weight:650; font-size:14px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  #sel table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }
  #sel td { padding:1px 0; vertical-align:top; }
  #sel td:first-child { color:var(--muted); width:70px; }
  #sel button, #toggle { font:inherit; border:1px solid var(--line); background:var(--bg); color:var(--ink); border-radius:6px; padding:2px 8px; cursor:pointer; }
  #found div { cursor:pointer; padding:1px 0; }
  #found div:hover { color:var(--accent); }
  .muted { color:var(--muted); }
  .canvas { position:absolute; left:0; top:0; pointer-events:none; z-index:450; }
  #tip { position:absolute; z-index:1000; pointer-events:none; background:var(--card); color:var(--ink); border:1px solid var(--line);
         border-radius:6px; padding:5px 8px; font-size:12px; box-shadow:0 2px 8px rgba(0,0,0,.25); display:none; max-width:320px; }
  #tip b { font-weight:650; }
  #coords { position:absolute; left:8px; bottom:8px; z-index:800; background:rgba(0,0,0,.55); color:#e7eaf0; padding:2px 7px; border-radius:5px;
            font:12px ui-monospace, SFMono-Regular, Menlo, monospace; pointer-events:none; }
  #toggle { display:none; position:absolute; right:10px; top:10px; z-index:900; }
  .leaflet-container { font:inherit; }
  @media (max-width:760px) {
    #side { position:absolute; right:0; top:0; bottom:0; z-index:950; width:min(310px, 100%); display:none; }
    #side.open { display:block; }
    #toggle { display:block; }
    header { padding:8px 16px; }
  }
</style>
</head>
<body>
<header>
  <h1>World map</h1>
  <span class="badge" id="online">…</span>
  <span class="badge" id="state">loading</span>
  <a href="/">← training dashboard</a>
</header>
<div id="wrap">
  <div id="map"></div>
  <div id="coords"></div>
  <button id="toggle">Panel</button>
  <aside id="side">
    <div id="sel"></div>

    <h2>Characters</h2>
    <input type="text" id="search" placeholder="Name… (Enter: go to)">
    <div id="found"></div>
    <div id="groups"></div>
    <div id="races" style="margin-top:6px"></div>
    <div class="row" style="margin-top:6px">Level <input type="number" id="lmin" value="1" min="1" max="99"> – <input type="number" id="lmax" value="99" min="1" max="99"></div>
    <label><input type="checkbox" id="onlyDead"> dead only</label>

    <h2>Stuck and deaths (agent logs)</h2>
    <label><input type="checkbox" id="lyStuck"><span class="sw" style="background:#f5b301"></span> stuck <span class="count" id="nStuck"></span></label>
    <label><input type="checkbox" id="lyDied"><span class="sw" style="background:#e5484d"></span> died <span class="count" id="nDied"></span></label>
    <div class="muted">Clusters at low zoom, single spots from zoom 7.</div>

    <h2>Map</h2>
    <label><input type="checkbox" id="lyTowns" checked> towns</label>
    <label><input type="checkbox" id="lyPeace"> peace zones</label>
    <label><input type="checkbox" id="lyCastles"> castles, sieges, clan halls</label>
    <label><input type="checkbox" id="lyOther"> boss, arena, swamp, damage zones</label>
    <label><input type="checkbox" id="lyAreas" checked> agents' starting areas</label>

    <h2>NPCs</h2>
    <div id="npcTypes"></div>

    <h2>Monster spawns</h2>
    <label><input type="checkbox" id="lyMonsters"> monsters <span class="count" id="nMonsters"></span></label>
    <div class="row">Level <input type="number" id="mmin" value="1" min="1" max="90"> – <input type="number" id="mmax" value="90" min="1" max="90"></div>
    <div id="mlegend" class="row muted" style="margin-top:4px"></div>
  </aside>
</div>
<div id="tip"></div>
<script src="/map/static/leaflet/leaflet.js"></script>
<script>
"use strict";
// ---------------------------------------------------------------- the map
const U = 2048, X0 = -163840, Y0 = -262144, X1 = 229376, Y1 = 294912;  // world units per pixel at zoom 0, map box
const CRS = L.extend({}, L.CRS.Simple, {transformation: new L.Transformation(1 / U, -X0 / U, 1 / U, -Y0 / U)});
const ll = (x, y) => L.latLng(y, x);
const map = L.map("map", {crs: CRS, minZoom: 0, maxZoom: 9, zoomSnap: 0.5, attributionControl: false, preferCanvas: true,
                          maxBounds: L.latLngBounds(ll(X0 - 60000, Y0 - 60000), ll(X1 + 60000, Y1 + 60000))});
L.tileLayer("/map/tiles/{z}/{x}/{y}.png", {tileSize: 256, minZoom: 0, maxZoom: 9, maxNativeZoom: 6, noWrap: true,
            bounds: L.latLngBounds(ll(X0, Y0), ll(X1, Y1)), keepBuffer: 3}).addTo(map);
map.setView(ll(20000, 80000), 2);

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = n => Number(n).toLocaleString("en-US");

// Screen position of world (x, y): an affine map recomputed per draw.
function view() {
  const o = map.latLngToContainerPoint(ll(X0, Y0));
  const s = Math.pow(2, map.getZoom()) / U;
  const size = map.getSize();
  return {ox: o.x - X0 * s, oy: o.y - Y0 * s, s, w: size.x, h: size.y};
}

function makeCanvas() {
  const c = document.createElement("canvas");
  c.className = "canvas";
  map.getContainer().appendChild(c);
  return c;
}
const liveCanvas = makeCanvas(), staticCanvas = makeCanvas();
staticCanvas.style.zIndex = 440;
function fit(c) {
  const size = map.getSize(), r = window.devicePixelRatio || 1;
  if (c.width !== Math.round(size.x * r) || c.height !== Math.round(size.y * r)) {
    c.width = Math.round(size.x * r); c.height = Math.round(size.y * r);
    c.style.width = size.x + "px"; c.style.height = size.y + "px";
  }
  const ctx = c.getContext("2d");
  ctx.setTransform(r, 0, 0, r, 0, 0);
  ctx.clearRect(0, 0, size.x, size.y);
  return ctx;
}

// ---------------------------------------------------------------- colours
const GROUPS = {agent: ["Agents (ai*)", "#3b9eff"], rl: ["RL fleet", "#ff8b3e"], player: ["Players", "#d46cff"]};
const RACES = {HUMAN: ["Human", "#f1f1f1"], ELF: ["Elf", "#5fd38a"], DARK_ELF: ["Dark elf", "#9a6cff"], ORC: ["Orc", "#e5484d"], DWARF: ["Dwarf", "#f5b301"]};
const NPC_TYPES = {
  quest: ["quest givers", "#ffd166"], merchant: ["merchants", "#4cc9f0"], teleporter: ["teleporters", "#b388ff"],
  warehouse: ["warehouses", "#90be6d"], trainer: ["trainers, masters", "#f28482"], guard: ["guards, doormen", "#adb5bd"],
  other: ["other NPCs", "#e9c46a"]};
function npcKind(type, quest) {
  if (quest) return "quest";
  if (/^(Merchant|Fisherman|PetManager)$/.test(type)) return "merchant";
  if (/^(Teleporter|DungeonGatekeeper)$/.test(type)) return "teleporter";
  if (type === "Warehouse") return "warehouse";
  if (type === "Trainer" || type.startsWith("VillageMaster")) return "trainer";
  if (/Guard|Doorman/.test(type)) return "guard";
  return "other";
}
// Monster level -> colour: green (low) through yellow to red and violet (high).
const MRAMP = [[1, [80, 200, 120]], [20, [190, 220, 70]], [40, [250, 200, 60]], [60, [240, 110, 60]], [75, [215, 50, 80]], [90, [170, 70, 220]]];
function levelColour(l) {
  for (let i = 1; i < MRAMP.length; i++) {
    if (l <= MRAMP[i][0]) {
      const [a, ca] = MRAMP[i - 1], [b, cb] = MRAMP[i], t = Math.max(0, (l - a) / (b - a));
      return `rgb(${ca.map((v, k) => Math.round(v + (cb[k] - v) * t)).join(",")})`;
    }
  }
  return `rgb(${MRAMP[MRAMP.length - 1][1].join(",")})`;
}

// ---------------------------------------------------------------- panel controls
function checkboxes(target, entries, square) {
  $(target).innerHTML = Object.entries(entries).map(([k, [label, colour]]) =>
    `<label><input type="checkbox" data-k="${k}" checked><span class="sw${square ? " sq" : ""}" style="background:${colour}"></span>${label}<span class="count" id="${target}-${k}"></span></label>`).join("");
  $(target).addEventListener("change", () => {
    groupsOn = checked("groups"); racesOn = checked("races");
    drawLive(); drawStatic(); listFound();
  });
}
let groupsOn = new Set(), racesOn = new Set();
checkboxes("groups", GROUPS);
checkboxes("races", RACES);
checkboxes("npcTypes", NPC_TYPES, true);
for (const k of Object.keys(NPC_TYPES)) $("npcTypes").querySelector(`[data-k=${k}]`).checked = false;
const checked = target => new Set([...$(target).querySelectorAll("input:checked")].map(i => i.dataset.k));
$("mlegend").innerHTML = [1, 20, 40, 60, 75, 90].map(l => `<span class="sw" style="background:${levelColour(l)}"></span>${l}`).join(" ");
for (const id of ["lmin", "lmax", "onlyDead", "search"]) $(id).addEventListener("input", () => { drawLive(); listFound(); });
for (const id of ["mmin", "mmax", "lyMonsters", "lyStuck", "lyDied"]) $(id).addEventListener("input", () => { if (id.startsWith("ly")) loadEvents(); drawStatic(); });
$("toggle").addEventListener("click", () => $("side").classList.toggle("open"));

// ---------------------------------------------------------------- static layers
let classes = {}, npcs = [], monsters = [], kinds = {};
const zoneLayers = {lyTowns: L.layerGroup(), lyPeace: L.layerGroup(), lyCastles: L.layerGroup(), lyOther: L.layerGroup(), lyAreas: L.layerGroup()};
const ZONE_STYLE = {
  TownZone: ["lyTowns", "#ffffff"], PeaceZone: ["lyPeace", "#7bdff2"], CastleZone: ["lyCastles", "#ffd166"], SiegeZone: ["lyCastles", "#ef476f"],
  ClanHallZone: ["lyCastles", "#f4a261"], BossZone: ["lyOther", "#e5484d"], ArenaZone: ["lyOther", "#c77dff"], OlympiadStadiumZone: ["lyOther", "#c77dff"],
  SwampZone: ["lyOther", "#8ac926"], DamageZone: ["lyOther", "#ff595e"], JailZone: ["lyOther", "#adb5bd"], MotherTreeZone: ["lyOther", "#52b788"],
  NoLandingZone: ["lyOther", "#adb5bd"]};
const AREA_COLOUR = {human: "#f1f1f1", elf: "#5fd38a", darkelf: "#9a6cff", orc: "#e5484d", dwarf: "#f5b301", travel: "#4cc9f0"};

async function loadStatic() {
  const data = await (await fetch("/api/map/static")).json();
  if (data.error) throw new Error(data.error);
  classes = data.classes || {};
  kinds = data.monsterKinds || {};
  npcs = data.npcs.map(([x, y, id, name, title, type, level, quest]) => ({x, y, id, name, title, type, level, kind: npcKind(type, quest)}));
  monsters = data.monsters.map(([x, y, id, count]) => ({x, y, id, count, level: (kinds[id] || [])[1] || 0}));
  for (const z of data.zones) {
    const [layer, colour] = ZONE_STYLE[z.type] || ["lyOther", "#ffffff"];
    const opts = {color: colour, weight: z.type === "TownZone" ? 2 : 1.2, fillOpacity: z.type === "TownZone" ? 0.06 : 0.1, dashArray: z.type === "PeaceZone" ? "4 4" : null};
    let shape;
    if (z.shape === "Cylinder") shape = L.circle(ll(...z.nodes[0]), {...opts, radius: z.radius});
    else if (z.shape === "Cuboid") shape = L.rectangle(L.latLngBounds(ll(...z.nodes[0]), ll(...z.nodes[1])), opts);
    else shape = L.polygon(z.nodes.map(n => ll(...n)), opts);
    shape.bindTooltip(`${esc(z.name)} <span class="muted">${esc(z.type)}</span>`, {sticky: true});
    zoneLayers[layer].addLayer(shape);
  }
  for (const a of data.areas) {
    const [x0, y0, x1, y1] = a.box;
    L.rectangle(L.latLngBounds(ll(x0, y0), ll(x1, y1)), {color: AREA_COLOUR[a.race] || "#fff", weight: 1.5, dashArray: "8 6", fill: false, interactive: false})
      .addTo(zoneLayers.lyAreas);
    L.marker(ll(x0, y0), {icon: L.divIcon({className: "", html: `<div style="color:${AREA_COLOUR[a.race] || "#fff"};font-weight:600;white-space:nowrap;text-shadow:0 0 3px #000;transform:translate(4px,2px)">${esc(a.name)}</div>`}), interactive: false})
      .addTo(zoneLayers.lyAreas);
  }
  for (const [id, layer] of Object.entries(zoneLayers)) {
    const sync = () => $(id).checked ? layer.addTo(map) : layer.remove();
    $(id).addEventListener("change", sync);
    sync();
  }
  const counts = {};
  for (const n of npcs) counts[n.kind] = (counts[n.kind] || 0) + 1;
  for (const k of Object.keys(NPC_TYPES)) $("npcTypes-" + k).textContent = fmt(counts[k] || 0);
  $("nMonsters").textContent = fmt(monsters.length);
  drawStatic();
}

// ---------------------------------------------------------------- characters
let players = new Map();   // objectId -> {p (server record), fx, fy (from), tx, ty (to), t0}
let selected = null, track = null, lastFetch = 0, glideUntil = 0;
const GLIDE_MS = 1000, JUMP = 3000;

function visible(p) {
  const name = $("search").value.trim().toLowerCase();
  const lmin = +$("lmin").value || 1, lmax = +$("lmax").value || 99;
  return groupsOn.has(p.group) && (racesOn.has(p.race) || !RACES[p.race]) && p.level >= lmin && p.level <= lmax
    && (!$("onlyDead").checked || p.dead) && (!name || String(p.name).toLowerCase().includes(name));
}
groupsOn = checked("groups"); racesOn = checked("races");

function position(e, now) {
  const t = Math.min(1, (now - e.t0) / GLIDE_MS);
  return [e.fx + (e.tx - e.fx) * t, e.fy + (e.ty - e.fy) * t];
}

async function loadPlayers() {
  let data;
  try {
    data = await (await fetch("/api/map/players")).json();
  } catch (err) {
    setState("dashboard unreachable", true);
    return;
  }
  const now = performance.now();
  if (data.error) setState(data.error, true);
  else setState("live", false);
  const next = new Map();
  for (const p of data.players || []) {
    const old = players.get(p.objectId);
    let fx = p.x, fy = p.y;
    if (old) {
      [fx, fy] = position(old, now);
      if (Math.hypot(p.x - fx, p.y - fy) > JUMP) { fx = p.x; fy = p.y; }
    }
    next.set(p.objectId, {p, fx, fy, tx: p.x, ty: p.y, t0: now});
  }
  players = next;
  glideUntil = now + GLIDE_MS;
  const byGroup = {}, byRace = {};
  for (const {p} of players.values()) {
    byGroup[p.group] = (byGroup[p.group] || 0) + 1;
    byRace[p.race] = (byRace[p.race] || 0) + 1;
  }
  for (const k of Object.keys(GROUPS)) $("groups-" + k).textContent = fmt(byGroup[k] || 0);
  for (const k of Object.keys(RACES)) $("races-" + k).textContent = fmt(byRace[k] || 0);
  $("online").textContent = `${fmt(players.size)} online`;
  if (selected !== null) {
    const e = players.get(selected);
    if (e && track) track.points.push([Math.floor(Date.now() / 1000), e.p.x, e.p.y]);
    showSelected();
  }
  listFound();
  requestAnimationFrame(frame);
}
function setState(text, bad) {
  $("state").textContent = text;
  $("state").classList.toggle("bad", !!bad);
}

function frame() {
  drawLive();
  if (performance.now() < glideUntil) requestAnimationFrame(frame);
}

function drawLive() {
  const ctx = fit(liveCanvas), v = view(), now = performance.now();
  const r = map.getZoom() >= 6 ? 5 : map.getZoom() >= 3 ? 4 : 3;
  for (const e of players.values()) {
    const p = e.p;
    if (!visible(p)) continue;
    const [x, y] = position(e, now);
    const sx = v.ox + x * v.s, sy = v.oy + y * v.s;
    if (sx < -10 || sy < -10 || sx > v.w + 10 || sy > v.h + 10) continue;
    e.sx = sx; e.sy = sy;
    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, 2 * Math.PI);
    ctx.fillStyle = p.dead ? "#1b1f24" : GROUPS[p.group]?.[1] || "#fff";
    ctx.fill();
    ctx.lineWidth = p.dead ? 2 : 1.5;
    ctx.strokeStyle = p.dead ? "#ff3b3b" : (RACES[p.race]?.[1] || "#000");
    ctx.stroke();
    if (p.dead) {
      ctx.beginPath();
      ctx.moveTo(sx - r + 1, sy - r + 1); ctx.lineTo(sx + r - 1, sy + r - 1);
      ctx.moveTo(sx + r - 1, sy - r + 1); ctx.lineTo(sx - r + 1, sy + r - 1);
      ctx.stroke();
    } else if (p.inCombat && map.getZoom() >= 4) {
      ctx.beginPath(); ctx.arc(sx, sy, r + 3, 0, 2 * Math.PI);
      ctx.strokeStyle = "rgba(255,80,80,.8)"; ctx.lineWidth = 1; ctx.stroke();
    }
    if (p.objectId === selected) {
      ctx.beginPath(); ctx.arc(sx, sy, r + 6, 0, 2 * Math.PI);
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 2; ctx.stroke();
    }
    if (map.getZoom() >= 7) {
      ctx.font = "11px system-ui, sans-serif"; ctx.fillStyle = "#fff"; ctx.strokeStyle = "rgba(0,0,0,.7)"; ctx.lineWidth = 3;
      ctx.strokeText(p.name, sx + r + 3, sy + 4); ctx.fillText(p.name, sx + r + 3, sy + 4);
    }
  }
}

// ---------------------------------------------------------------- static canvas: monsters, NPCs, events, track
let events = null, eventsAt = 0;
async function loadEvents(force) {
  if (!$("lyStuck").checked && !$("lyDied").checked && !(selected !== null)) return;
  if (!force && events && Date.now() - eventsAt < 30000) return;
  eventsAt = Date.now();
  events = await (await fetch("/api/map/events")).json();
  let s = 0, d = 0;
  for (const e of events.events) e[3] ? d++ : s++;
  $("nStuck").textContent = fmt(s); $("nDied").textContent = fmt(d);
  drawStatic();
}

function drawStatic() {
  const ctx = fit(staticCanvas), v = view(), z = map.getZoom();
  const inside = (sx, sy) => sx > -8 && sy > -8 && sx < v.w + 8 && sy < v.h + 8;
  hits.static = [];
  if ($("lyMonsters").checked && monsters.length) {
    const lo = +$("mmin").value || 1, hi = +$("mmax").value || 90, r = z >= 6 ? 4 : z >= 4 ? 2.5 : 1.5;
    for (const m of monsters) {
      if (m.level < lo || m.level > hi) continue;
      const sx = v.ox + m.x * v.s, sy = v.oy + m.y * v.s;
      if (!inside(sx, sy)) continue;
      ctx.fillStyle = levelColour(m.level);
      ctx.beginPath(); ctx.arc(sx, sy, r + (z >= 5 ? Math.min(3, m.count - 1) : 0), 0, 2 * Math.PI); ctx.fill();
      if (z >= 5 && (kinds[m.id] || [])[2]) { ctx.strokeStyle = "rgba(0,0,0,.8)"; ctx.lineWidth = 1; ctx.stroke(); }
      if (z >= 4) hits.static.push([sx, sy, "monster", m]);
    }
  }
  const on = checked("npcTypes");
  if (on.size) {
    const r = z >= 6 ? 4 : 3;
    for (const n of npcs) {
      if (!on.has(n.kind)) continue;
      const sx = v.ox + n.x * v.s, sy = v.oy + n.y * v.s;
      if (!inside(sx, sy)) continue;
      ctx.fillStyle = NPC_TYPES[n.kind][1];
      ctx.strokeStyle = "rgba(0,0,0,.8)"; ctx.lineWidth = 1;
      ctx.fillRect(sx - r, sy - r, 2 * r, 2 * r); ctx.strokeRect(sx - r, sy - r, 2 * r, 2 * r);
      hits.static.push([sx, sy, "npc", n]);
      if (z >= 7) {
        ctx.font = "11px system-ui, sans-serif"; ctx.fillStyle = "#ffe9a8"; ctx.strokeStyle = "rgba(0,0,0,.7)"; ctx.lineWidth = 3;
        ctx.strokeText(n.name, sx + r + 3, sy + 4); ctx.fillText(n.name, sx + r + 3, sy + 4);
      }
    }
  }
  if (events && ($("lyStuck").checked || $("lyDied").checked)) drawEvents(ctx, v, z, inside);
  if (track) drawTrack(ctx, v, inside);
}

function drawEvents(ctx, v, z, inside) {
  const want = [$("lyStuck").checked, $("lyDied").checked];
  const colours = ["245,179,1", "229,72,77"];
  if (z >= 7) {
    for (const e of events.events) {
      if (!want[e[3]]) continue;
      const sx = v.ox + e[0] * v.s, sy = v.oy + e[1] * v.s;
      if (!inside(sx, sy)) continue;
      mark(ctx, sx, sy, e[3], 5);
      hits.static.push([sx, sy, "event", e]);
    }
    return;
  }
  // Clusters: counts per screen cell, a circle sized by the count.
  const CELL = 26, bins = new Map();
  for (const e of events.events) {
    if (!want[e[3]]) continue;
    const sx = v.ox + e[0] * v.s, sy = v.oy + e[1] * v.s;
    if (!inside(sx, sy)) continue;
    const key = Math.floor(sx / CELL) + "," + Math.floor(sy / CELL);
    let b = bins.get(key);
    if (!b) bins.set(key, b = {x: 0, y: 0, n: [0, 0]});
    b.x += sx; b.y += sy; b.n[e[3]]++;
  }
  for (const b of bins.values()) {
    const n = b.n[0] + b.n[1], sx = b.x / n, sy = b.y / n, r = Math.min(22, 4 + 3 * Math.sqrt(n));
    const c = colours[b.n[1] > b.n[0] ? 1 : 0];
    ctx.beginPath(); ctx.arc(sx, sy, r, 0, 2 * Math.PI);
    ctx.fillStyle = `rgba(${c},.45)`; ctx.fill();
    ctx.strokeStyle = `rgba(${c},.95)`; ctx.lineWidth = 1.5; ctx.stroke();
    if (n > 1) {
      ctx.font = "600 11px system-ui, sans-serif"; ctx.fillStyle = "#fff"; ctx.textAlign = "center";
      ctx.fillText(n, sx, sy + 4); ctx.textAlign = "start";
    }
    hits.static.push([sx, sy, "cluster", b, r]);
  }
}

function mark(ctx, sx, sy, kind, r) {
  ctx.lineWidth = 2;
  if (kind === 1) {  // died: a red cross
    ctx.strokeStyle = "#000"; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.moveTo(sx - r, sy - r); ctx.lineTo(sx + r, sy + r); ctx.moveTo(sx + r, sy - r); ctx.lineTo(sx - r, sy + r); ctx.stroke();
    ctx.strokeStyle = "#e5484d"; ctx.lineWidth = 2; ctx.stroke();
  } else {           // stuck: an amber triangle
    ctx.beginPath(); ctx.moveTo(sx, sy - r - 1); ctx.lineTo(sx + r, sy + r); ctx.lineTo(sx - r, sy + r); ctx.closePath();
    ctx.fillStyle = "#f5b301"; ctx.fill(); ctx.strokeStyle = "#000"; ctx.lineWidth = 1; ctx.stroke();
  }
}

function drawTrack(ctx, v, inside) {
  const pts = track.points;
  ctx.lineWidth = 2.5; ctx.strokeStyle = "rgba(255,255,255,.9)"; ctx.lineJoin = "round";
  ctx.beginPath();
  for (let i = 0; i < pts.length; i++) {
    const sx = v.ox + pts[i][1] * v.s, sy = v.oy + pts[i][2] * v.s;
    const jump = i > 0 && Math.hypot(pts[i][1] - pts[i - 1][1], pts[i][2] - pts[i - 1][2]) > JUMP;  // a teleport
    if (i === 0 || jump) ctx.moveTo(sx, sy); else ctx.lineTo(sx, sy);
  }
  ctx.shadowColor = "#000"; ctx.shadowBlur = 3; ctx.stroke(); ctx.shadowBlur = 0;
  if (pts.length) {
    const sx = v.ox + pts[0][1] * v.s, sy = v.oy + pts[0][2] * v.s;
    ctx.beginPath(); ctx.arc(sx, sy, 4, 0, 2 * Math.PI); ctx.fillStyle = "#fff"; ctx.fill();
    hits.static.push([sx, sy, "trackStart", pts[0]]);
  }
  for (const e of track.events || []) {  // [time, kind, x, y, z, day]
    const sx = v.ox + e[2] * v.s, sy = v.oy + e[3] * v.s;
    if (!inside(sx, sy)) continue;
    mark(ctx, sx, sy, e[1], 6);
    hits.static.push([sx, sy, "trackEvent", e]);
  }
}

// ---------------------------------------------------------------- hover and click
const hits = {static: []};
function nearestPlayer(px, py) {
  let best = null, bestD = 10;
  for (const e of players.values()) {
    if (e.sx === undefined || !visible(e.p)) continue;
    const d = Math.hypot(e.sx - px, e.sy - py);
    if (d < bestD) { best = e; bestD = d; }
  }
  return best;
}
function nearestStatic(px, py) {
  let best = null, bestD = 9;
  for (const h of hits.static) {
    const d = Math.hypot(h[0] - px, h[1] - py) - (h[4] || 0);
    if (d < bestD) { best = h; bestD = d; }
  }
  return best;
}
function className(id) { return classes[id] || `class ${id}`; }
function playerTip(p) {
  const hp = p.maxHp ? Math.round(100 * p.hp / p.maxHp) : 0;
  let s = `<b>${esc(p.name)}</b> <span class="muted">${esc(GROUPS[p.group]?.[0] || p.group)}</span><br>`
        + `${esc(className(p.classId))}, level ${p.level}<br>HP ${fmt(p.hp)} / ${fmt(p.maxHp)} (${hp}%)`
        + (p.dead ? ' · <b style="color:#ff6b6b">dead</b>' : p.inCombat ? " · in combat" : p.sitting ? " · sitting" : "");
  if (p.agent) s += `<br>Step: ${esc(p.agent.step || "—")}${p.agent.result ? " · " + esc(p.agent.result) : ""}`;
  return s;
}
function staticTip(h) {
  const [, , kind, o] = h;
  if (kind === "monster") {
    const [name, level, aggro, type] = kinds[o.id] || ["?", 0, false, ""];
    return `<b>${esc(name)}</b> level ${level}${aggro ? ' · <span style="color:#ff6b6b">aggressive</span>' : ""}<br>${o.count} × ${esc(type)} · npc ${o.id}`;
  }
  if (kind === "npc") return `<b>${esc(o.name)}</b>${o.title ? " · " + esc(o.title) : ""}<br>${esc(o.type)} · level ${o.level} · npc ${o.id}`;
  if (kind === "cluster") return `${o.n[0] ? `<b>${fmt(o.n[0])}</b> stuck` : ""}${o.n[0] && o.n[1] ? " · " : ""}${o.n[1] ? `<b>${fmt(o.n[1])}</b> died` : ""}<br><span class="muted">zoom in for the spots</span>`;
  if (kind === "event") return `<b>${o[3] ? "Died" : "Stuck"}</b> · ${esc(events.agents[o[4]])}<br>${esc(o[6])} ${esc(o[5])}<br>(${o[0]}, ${o[1]}, ${o[2]})`;
  if (kind === "trackEvent") return `<b>${o[1] ? "Died" : "Stuck"}</b> ${esc(o[5])} ${esc(o[0])}<br>(${o[2]}, ${o[3]}, ${o[4]})`;
  if (kind === "trackStart") return `Track start ${new Date(o[0] * 1000).toLocaleTimeString()}`;
  return "";
}
map.on("mousemove", ev => {
  const pt = ev.containerPoint;
  const ll0 = ev.latlng;
  $("coords").textContent = `x ${Math.round(ll0.lng)}  y ${Math.round(ll0.lat)}`;
  const e = nearestPlayer(pt.x, pt.y);
  const html = e ? playerTip(e.p) : (() => { const h = nearestStatic(pt.x, pt.y); return h ? staticTip(h) : ""; })();
  const tip = $("tip");
  if (!html) { tip.style.display = "none"; map.getContainer().style.cursor = ""; return; }
  tip.innerHTML = html;
  tip.style.display = "block";
  const box = map.getContainer().getBoundingClientRect();
  const x = box.left + pt.x + 14, y = box.top + pt.y + 14;
  tip.style.left = Math.min(x, window.innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = Math.min(y, window.innerHeight - tip.offsetHeight - 8) + "px";
  map.getContainer().style.cursor = e ? "pointer" : "";
});
map.on("mouseout", () => { $("tip").style.display = "none"; });
map.on("click", ev => {
  const e = nearestPlayer(ev.containerPoint.x, ev.containerPoint.y);
  if (e) select(e.p.objectId);
});

async function select(objectId, fly) {
  if (selected !== objectId) track = {points: [], events: []};
  selected = objectId;
  const e = players.get(objectId);
  if (fly && e) map.setView(ll(e.p.x, e.p.y), Math.max(map.getZoom(), 6));
  showSelected();
  drawLive();
  try {
    const data = await (await fetch(`/api/map/track?id=${objectId}`)).json();
    if (selected === objectId) { track = data; drawStatic(); showSelected(); }
  } catch (err) { /* the next refresh tries again */ }
}
function unselect() { selected = null; track = null; showSelected(); drawLive(); drawStatic(); }
setInterval(() => { if (selected !== null) select(selected); }, 15000);

function showSelected() {
  const box = $("sel");
  const e = selected !== null ? players.get(selected) : null;
  if (selected === null) { box.style.display = "none"; return; }
  box.style.display = "block";
  if (!e) { box.innerHTML = `<div class="muted">The character went offline.</div><button onclick="unselect()">Close</button>`; return; }
  const p = e.p, a = p.agent;
  const pts = track ? track.points.length : 0;
  const since = pts ? Math.round((Date.now() / 1000 - track.points[0][0]) / 60) : 0;
  const rows = [
    ["Class", esc(className(p.classId))], ["Level", p.level], ["Race", esc(RACES[p.race]?.[0] || p.race)],
    ["HP / MP", `${fmt(p.hp)} / ${fmt(p.maxHp)} · ${fmt(p.mp)} / ${fmt(p.maxMp)}`],
    ["Position", `${p.x}, ${p.y}, ${p.z}`],
    ["State", [p.dead && "dead", p.inCombat && "in combat", p.sitting && "sitting", p.pvpFlag && "pvp flag", p.karma && `karma ${p.karma}`].filter(Boolean).join(", ") || "—"],
  ];
  if (a) rows.push(["Step", esc(a.step || "—") + (a.result ? ` · ${esc(a.result)}` : "")], ["Area", esc(a.area || "—")],
                   ["Deaths", a.deaths], ["Quests", a.quests.length ? a.quests.join(", ") : "—"]);
  rows.push(["Track", pts ? `${pts} points, ${since} min` : "—"]);
  if (track && track.events && track.events.length) {
    const s = track.events.filter(e => !e[1]).length, d = track.events.length - s;
    rows.push(["Log", `${s} stuck, ${d} died`]);
  }
  box.innerHTML = `<div class="row"><span class="name">${esc(p.name)}</span><span class="badge">${esc(GROUPS[p.group]?.[0] || p.group)}</span>`
    + `<span style="margin-left:auto"></span><button id="goSel">Go</button><button onclick="unselect()">×</button></div>`
    + `<table>${rows.map(r => `<tr><td>${r[0]}</td><td>${r[1]}</td></tr>`).join("")}</table>`;
  $("goSel").onclick = () => map.setView(ll(p.x, p.y), Math.max(map.getZoom(), 6));
}

function listFound() {
  const name = $("search").value.trim().toLowerCase();
  if (!name) { $("found").innerHTML = ""; return; }
  const found = [...players.values()].filter(e => visible(e.p)).slice(0, 12);
  $("found").innerHTML = found.map(e => `<div data-id="${e.p.objectId}">${esc(e.p.name)} <span class="muted">${e.p.level} ${esc(className(e.p.classId))}</span></div>`).join("")
    || '<div class="muted">nobody</div>';
}
$("found").addEventListener("click", ev => {
  const id = ev.target.closest("[data-id]")?.dataset.id;
  if (id) select(+id, true);
});
$("search").addEventListener("keydown", ev => {
  if (ev.key !== "Enter") return;
  const first = [...players.values()].find(e => visible(e.p));
  if (first) select(first.p.objectId, true);
});

// ---------------------------------------------------------------- redraws and refreshes
map.on("zoomstart", () => { liveCanvas.style.display = staticCanvas.style.display = "none"; });
map.on("zoomend", () => { liveCanvas.style.display = staticCanvas.style.display = ""; });
map.on("move zoomend resize", () => { drawLive(); drawStatic(); });
window.unselect = unselect;

loadStatic().catch(err => setState("static layers: " + err.message, true));
loadPlayers();
setInterval(loadPlayers, 1500);
setInterval(() => loadEvents(false), 30000);
</script>
</body>
</html>
"""
