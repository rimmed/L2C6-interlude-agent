import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { type Board, type Death, type MapNow, type Places, type Spot, usePoll, type Way } from "../api";
import { Badge, Crest, Note } from "../parts";
import { Go, go, useAddress } from "../router";
import { ago, GROUPS, num, plural } from "../words";

/** The regions of the game are 32768 units wide; the one with the number 20_18 begins at zero. */
const REGION = 32768, ZERO = [20, 18] as const, ORIGIN: [number, number] = [15, 10], SIZE = [12, 16] as const;
const [ID, NAME, GROUP, LEVEL, CLASS, X, Y, CLAN, PARTY, FLAGS] = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] as const;
const DEEPEST = 9, LABELS_FROM = 3;

/** At zoom z a pixel is 2048 / 2^z units, as the tiles are cut; y grows to the south, as in the game. */
function crs([ox, oy]: [number, number]) {
  return L.Util.extend({}, L.CRS.Simple, {
    transformation: new L.Transformation(1 / 2048, ((ZERO[0] - ox) * REGION) / 2048, 1 / 2048, ((ZERO[1] - oy) * REGION) / 2048),
  }) as L.CRS;
}
const at = (x: number, y: number) => L.latLng(y, x);

const text = (value: string, className: string) => {
  const html = document.createElement("span");
  html.textContent = value; // names come from players
  return L.divIcon({ html, className: `label ${className}`, iconSize: [0, 0] });
};

export default function Chart() {
  const query = useAddress().searchParams;
  const board = usePoll<Board>("/api/status", 60).data;
  const server = query.get("server") ?? board?.servers[0]?.id;
  const base = server ? `/api/map/${server}` : null;
  const { data: places, error: lost } = usePoll<Places>(base && `${base}/places`, 3600);
  const { data: now, error } = usePoll<MapNow>(base, 5);
  const [showDeaths, setShowDeaths] = useState(false);
  const deaths = usePoll<Death[]>(showDeaths && base ? `${base}/deaths` : null, 60).data;
  const id = Number(query.get("id")) || null;
  const way = usePoll<Way>(base && id ? `${base}/track/${id}` : null, 10).data;

  const group = query.get("group") ?? "", clan = Number(query.get("clan")) || 0, party = Number(query.get("party")) || 0, name = query.get("q") ?? "";
  const shown = useMemo(() => (now?.rows ?? []).filter((r) => (!group || r[GROUP] === group) && (!clan || r[CLAN] === clan) && (!party || r[PARTY] === party)
    && (!name || r[NAME].toLowerCase().includes(name.toLowerCase()))), [now, group, clan, party, name]);
  const chosen = now?.rows.find((r) => r[ID] === id);
  const clans = useMemo(() => Object.entries(now?.clans ?? {}).sort((a, b) => a[1][0].localeCompare(b[1][0])), [now]);
  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(location.search);
    for (const [k, v] of Object.entries(changes)) v ? next.set(k, v) : next.delete(k);
    go(`/map?${next}`, true);
  };

  return (
    <main className="map">
      <div className="filters">
        {(board?.servers.length ?? 0) > 1 && (
          <select aria-label="Сервер" value={server} onChange={(e) => set({ server: e.target.value, id: "", clan: "", party: "" })}>
            {board!.servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>)}
        <input type="search" placeholder="Ім'я" value={name} onChange={(e) => set({ q: e.target.value })} />
        <select aria-label="Хто" value={group} onChange={(e) => set({ group: e.target.value })}>
          <option value="">Усі</option>{Object.entries(GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <select aria-label="Клан" value={clan || ""} onChange={(e) => set({ clan: e.target.value })}>
          <option value="">Усі клани</option>{clan > 0 && !now?.clans[clan] && <option value={clan}>Клан {clan}</option>}
          {clans.map(([k, [title]]) => <option key={k} value={k}>{title}</option>)}</select>
        {party > 0 && <button type="button" onClick={() => set({ party: "" })}>Одна паті ✕</button>}
        <label className="tick"><input type="checkbox" checked={showDeaths} onChange={(e) => setShowDeaths(e.target.checked)} /> смерті агентів за добу</label>
      </div>
      {(error ?? lost) && <Note kind="bad">{(error ?? lost)!.message}{now && ". Показую останнє відоме."}</Note>}
      <p className="summary legend">
        <span>{now ? `${num(shown.length)} ${plural(shown.length, "персонаж", "персонажі", "персонажів")}.` : "Завантажую…"}</span>
        {Object.entries(GROUPS).map(([k, v]) => <span key={k}><i className={`spot s-${k}`} />{v}</span>)}
        {showDeaths && <span><i className="spot death" />Смерть{deaths && `: ${num(deaths.length)}`}</span>}
        {now && now.feed !== "live" && <span>Живих даних немає: агенти показані з точністю до хвилини, люди можуть відставати на 15 хвилин і більше.</span>}
      </p>
      <div className="world">
        {places && <World key={server} places={places} spots={shown} chosen={chosen} way={id && way?.id === id ? way : null} deaths={showDeaths ? deaths : null} choose={(n) => set({ id: n ? String(n) : "" })} />}
        {places && !places.tiles && <p className="bare">Рельєф не встановлено, показую лише назви місць.</p>}
        {id && server && <Chosen r={chosen} id={id} server={server} clans={now?.clans ?? {}} way={way?.id === id ? way : null} set={set} known={!!now} />}
      </div>
    </main>
  );
}

function Chosen({ r, id, server, clans, way, set, known }: {
  r?: Spot; id: number; server: string; clans: MapNow["clans"]; way: Way | null; set: (changes: Record<string, string>) => void; known: boolean;
}) {
  const clan = r && clans[r[CLAN]], first = way?.parts[0]?.[0]?.[0];
  return (
    <aside className="panel">
      <header><h2><Go to={`/character/${server}/${id}`}>{r?.[NAME] ?? "Картка персонажа"}</Go></h2>
        <button type="button" className="plain" onClick={() => set({ id: "" })}>Закрити</button></header>
      {r ? (<>
        <p>{r[LEVEL]} рівень, {r[CLASS]}</p>
        <p className="badges"><Badge kind={r[GROUP]}>{GROUPS[r[GROUP]]}</Badge>{r[FLAGS] & 1 ? <Badge kind="bad">мертвий</Badge> : null}{r[FLAGS] & 2 ? <Badge>б'ється</Badge> : null}
          {r[FLAGS] & 4 ? <Badge>крамниця</Badge> : null}</p>
        {clan && <p><button type="button" className="plain clan" onClick={() => set({ clan: String(r[CLAN]) })}><Crest server={server} number={clan[1]} />Лише клан {clan[0]}</button></p>}
        {r[PARTY] > 0 && <p><button type="button" className="plain" onClick={() => set({ party: String(r[PARTY]) })}>Лише його паті</button></p>}
      </>) : known && <p>Зараз не в грі.</p>}
      <small>{first ? `Слід за останню годину, від ${ago(first)}` : "Сліду ще немає: сайт записує його, поки працює"}</small>
    </aside>
  );
}

type Layers = { map: L.Map; people: L.LayerGroup; way: L.LayerGroup; deaths: L.LayerGroup; paint: L.Canvas; spots: Map<number, L.CircleMarker> };

function World({ places, spots, chosen, way, deaths, choose }: {
  places: Places; spots: Spot[]; chosen?: Spot; way: Way | null; deaths: Death[] | null; choose: (id: number | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const layers = useRef<Layers | null>(null);
  const pick = useRef(choose);
  pick.current = choose;
  const centred = useRef(0);

  useEffect(() => {
    const origin = places.tiles?.origin ?? ORIGIN;
    const corner = (i: number, j: number) => at((origin[0] - ZERO[0] + i) * REGION, (origin[1] - ZERO[1] + j) * REGION);
    const bounds = L.latLngBounds(corner(0, 0), corner(...SIZE));
    const paint = L.canvas({ padding: 0.3, tolerance: 4 });
    const map = L.map(box.current!, { crs: crs(origin), minZoom: 0, maxZoom: DEEPEST, zoomControl: true, attributionControl: false, maxBounds: bounds.pad(0.3), renderer: paint });
    if (places.tiles) L.tileLayer("/tiles/{z}/{x}/{y}.png", { maxNativeZoom: places.tiles.zoom, maxZoom: DEEPEST, bounds, noWrap: true }).addTo(map);
    for (const z of places.zones) L.polygon(z.corners.map(([x, y]) => at(x, y)), { className: "zone", color: "#d8b365", weight: 1, fillOpacity: 0.08, interactive: false }).addTo(map);
    const label = (rows: [string, number, number][], kind: string) => L.layerGroup(rows.map(([n, x, y]) => L.marker(at(x, y), { icon: text(n, kind), interactive: false, keyboard: false })));
    label(places.towns, "town").addTo(map);
    const grounds = label(places.grounds, "ground");
    const labels = () => (map.getZoom() >= LABELS_FROM + 1 ? grounds.addTo(map) : grounds.remove());
    map.on("zoomend", labels).on("click", () => pick.current(null));
    map.setView(at(places.towns.find(([n]) => n.startsWith("Giran"))?.[1] ?? 0, places.towns.find(([n]) => n.startsWith("Giran"))?.[2] ?? 0), 2);
    labels();
    layers.current = { map, paint, deaths: L.layerGroup().addTo(map), way: L.layerGroup().addTo(map), people: L.layerGroup().addTo(map), spots: new Map() };
    return () => {
      layers.current = null;
      map.remove();
    };
  }, [places.tiles?.zoom, places.tiles?.origin.join()]);

  useEffect(() => {
    const l = layers.current;
    if (!l) return;
    const colour = (name: string) => getComputedStyle(box.current!).getPropertyValue(name).trim();
    const colours: Record<string, string> = { agent: colour("--on-map-agent"), player: colour("--on-map-player"), rl: colour("--on-map-rl"), offline_shop: colour("--on-map-shop") };
    const seen = new Set<number>();
    for (const r of chosen && !spots.includes(chosen) ? [...spots, chosen] : spots) {
      if (!r[X] && !r[Y]) continue;
      seen.add(r[ID]);
      const mine = r === chosen;
      const style = { radius: mine ? 9 : 5, color: mine ? "#fff" : "#14161a", weight: mine ? 3 : 1, fillColor: colours[r[GROUP]], fillOpacity: r[FLAGS] & 1 ? 0.35 : 1 };
      const was = l.spots.get(r[ID]);
      if (was) was.setLatLng(at(r[X], r[Y])).setStyle(style).setTooltipContent(tip(r));
      else {
        const spot = L.circleMarker(at(r[X], r[Y]), { ...style, renderer: l.paint, bubblingMouseEvents: false }).bindTooltip(tip(r), { direction: "top", offset: [0, -6] });
        spot.on("click", () => pick.current(r[ID]));
        l.spots.set(r[ID], spot.addTo(l.people));
      }
    }
    for (const [id, spot] of l.spots) {
      if (!seen.has(id)) {
        spot.remove();
        l.people.removeLayer(spot);
        l.spots.delete(id);
      }
    }
    if (chosen) l.spots.get(chosen[ID])?.bringToFront();
    if (chosen && centred.current !== chosen[ID]) l.map.setView(at(chosen[X], chosen[Y]), Math.max(l.map.getZoom(), 5));
    centred.current = chosen?.[ID] ?? 0;
  }, [spots, chosen, places]);

  useEffect(() => {
    const l = layers.current;
    if (!l) return;
    l.way.clearLayers();
    for (const part of way?.parts ?? []) {
      const line = part.map(([, x, y]) => at(x, y));
      L.polyline(line, { color: "#14161a", weight: 5, opacity: 0.6, interactive: false, renderer: l.paint }).addTo(l.way);
      L.polyline(line, { color: "#fff", weight: 2, interactive: false, renderer: l.paint }).addTo(l.way);
    }
  }, [way, places]);

  useEffect(() => {
    const l = layers.current;
    if (!l) return;
    l.deaths.clearLayers();
    for (const d of deaths ?? []) {
      const mark = document.createElement("span");
      mark.textContent = [`Смерть ${ago(d.at)}`, d.level && `${d.level} рівень`, d.by && `від ${d.by}`].filter(Boolean).join(", ");
      L.circleMarker(at(d.x, d.y), { radius: 4, stroke: false, fillColor: "#ff4d4f", fillOpacity: 0.45, renderer: l.paint }).bindTooltip(mark, { direction: "top" }).addTo(l.deaths);
    }
  }, [deaths, places]);

  return <div ref={box} className="sheet" />;
}

function tip(r: Spot) {
  const said = document.createElement("span");
  said.textContent = `${r[NAME]}, ${r[LEVEL]}, ${r[CLASS]}`;
  return said;
}
