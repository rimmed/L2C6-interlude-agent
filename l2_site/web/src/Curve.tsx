import { type RefObject, useEffect, useRef, useState } from "react";
import type { Curve as Points } from "./api";
import { num, when } from "./words";

const SERIES = [["agent", "Агенти"], ["offline_shop", "Офлайн-крамниці"], ["player", "Люди"], ["rl", "Тестові"]] as const;
const HEIGHT = 220, LEFT = 44, RIGHT = 12, TOP = 10, BOTTOM = 24;

export function roundUp(n: number) {
  const ten = 10 ** Math.floor(Math.log10(Math.max(n, 4)));
  return [1, 2, 4, 5, 10].map((m) => m * ten).find((v) => v >= n && v >= 4) ?? 10 * ten;
}

export function useWidth(box: RefObject<HTMLDivElement | null>) {
  const [width, setWidth] = useState(600);
  useEffect(() => {
    const eye = new ResizeObserver(([e]) => e && setWidth(Math.max(240, e.contentRect.width)));
    if (box.current) eye.observe(box.current);
    return () => eye.disconnect();
  }, [box]);
  return width;
}

/** How many were online: one line for each group. A gap stays a gap: then the site did not run or did not know. */
export function Curve({ points, hours }: { points: Points; hours: number }) {
  const box = useRef<HTMLDivElement>(null);
  const width = useWidth(box);
  const [at, setAt] = useState<number | null>(null);
  const [table, setTable] = useState(false);

  const rows = points.rows;
  const column = (name: string) => points.columns.indexOf(name);
  const shown = SERIES.filter(([key]) => key !== "rl" || rows.some((r) => r[column(key)]));
  const end = Date.now() / 1000, begin = end - hours * 3600;
  const top = roundUp(Math.max(0, ...rows.flatMap((r) => shown.map(([key]) => r[column(key)] ?? 0))));
  const x = (t: number) => LEFT + ((t - begin) / (end - begin)) * (width - LEFT - RIGHT);
  const y = (v: number) => TOP + (1 - v / top) * (HEIGHT - TOP - BOTTOM);
  const path = (i: number) => rows.map((r, n) => {
    const before = rows[n - 1];
    return `${!before || r[0]! - before[0]! > points.step * 2.5 ? "M" : "L"}${x(r[0]!).toFixed(1)},${y(r[i] ?? 0).toFixed(1)}`;
  }).join("");
  const clock = new Intl.DateTimeFormat("uk-UA", hours > 48 ? { day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit" });
  const near = (px: number) => rows.reduce<number | null>((best, r, n) =>
    best === null || Math.abs(x(r[0]!) - px) < Math.abs(x(rows[best]![0]!) - px) ? n : best, null);
  const hover = at === null ? undefined : rows[at];

  return (
    <div className="curve" ref={box}>
      <div className="legend">
        {shown.map(([key, name]) => <span key={key}><i className={`key s-${key}`} />{name}</span>)}
        <button type="button" className="plain" onClick={() => setTable(!table)}>{table ? "Графік" : "Таблиця"}</button>
      </div>
      {table ? (
        <div className="scroll small"><table><thead><tr><th>Час</th>{shown.map(([k, n]) => <th key={k} className="n">{n}</th>)}</tr></thead>
          <tbody>{[...rows].reverse().map((r) => <tr key={r[0]}><td>{when(r[0])}</td>{shown.map(([k]) => <td key={k} className="n">{num(r[column(k)])}</td>)}</tr>)}</tbody></table></div>
      ) : (
        <svg width={width} height={HEIGHT} role="img" aria-label="Кількість онлайн у часі" onPointerLeave={() => setAt(null)}
          onPointerMove={(e) => setAt(near(e.clientX - e.currentTarget.getBoundingClientRect().left))}>
          {[0, 0.25, 0.5, 0.75, 1].map((s) => <g key={s}><line className="grid" x1={LEFT} x2={width - RIGHT} y1={y(top * s)} y2={y(top * s)} />
            <text x={LEFT - 8} y={y(top * s) + 4} textAnchor="end">{num(top * s)}</text></g>)}
          {[0, 0.25, 0.5, 0.75, 1].map((s) => <text key={s} x={x(begin + (end - begin) * s)} y={HEIGHT - 6}
            textAnchor={s === 0 ? "start" : s === 1 ? "end" : "middle"}>{clock.format((begin + (end - begin) * s) * 1000)}</text>)}
          {shown.map(([key]) => <path key={key} className={`line s-${key}`} d={path(column(key))} />)}
          {hover && <g><line className="cross" x1={x(hover[0]!)} x2={x(hover[0]!)} y1={TOP} y2={HEIGHT - BOTTOM} />
            {shown.map(([key]) => <circle key={key} className={`dot s-${key}`} r={4} cx={x(hover[0]!)} cy={y(hover[column(key)] ?? 0)} />)}</g>}
        </svg>
      )}
      {!table && hover && (
        <div className="tip" style={x(hover[0]!) > width / 2 ? { right: width - x(hover[0]!) + 12 } : { left: x(hover[0]!) + 12 }}>
          <b>{when(hover[0])}</b>
          {shown.map(([key, name]) => <span key={key}><i className={`key s-${key}`} /><b>{num(hover[column(key)])}</b> {name}</span>)}
        </div>
      )}
      {!rows.length && <p className="empty">Історії ще немає: сайт записує точку раз на хвилину.</p>}
    </div>
  );
}
