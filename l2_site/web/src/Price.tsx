import { useRef, useState } from "react";
import type { Bargain } from "./api";
import { roundUp, useWidth } from "./Curve";
import { num, when } from "./words";

const HEIGHT = 220, LEFT = 76, RIGHT = 14, TOP = 12, BOTTOM = 24;
const clock = new Intl.DateTimeFormat("uk-UA", { day: "numeric", month: "short" });

/** Every deal is a dot: when, and for how much apiece. The table below it says the same by days. */
export function Price({ deals }: { deals: Bargain[] }) {
  const box = useRef<HTMLDivElement>(null);
  const width = useWidth(box);
  const [at, setAt] = useState<Bargain | null>(null);
  const end = Date.now() / 1000, begin = Math.min(end - 86400, ...deals.map((d) => d.at));
  const top = roundUp(Math.max(...deals.map((d) => d.price)));
  const x = (t: number) => LEFT + ((t - begin) / (end - begin)) * (width - LEFT - RIGHT);
  const y = (v: number) => TOP + (1 - v / top) * (HEIGHT - TOP - BOTTOM);
  const near = (px: number, py: number) => deals.reduce((best, d) => (Math.hypot(x(d.at) - px, y(d.price) - py) < Math.hypot(x(best.at) - px, y(best.price) - py) ? d : best), deals[0]!);
  return (
    <div className="curve s-agent" ref={box}>
      <svg width={width} height={HEIGHT} role="img" aria-label="Ціна за штуку в угодах" onPointerLeave={() => setAt(null)}
        onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); setAt(near(e.clientX - r.left, e.clientY - r.top)); }}>
        {[0, 0.25, 0.5, 0.75, 1].map((s) => <g key={s}><line className="grid" x1={LEFT} x2={width - RIGHT} y1={y(top * s)} y2={y(top * s)} />
          <text x={LEFT - 8} y={y(top * s) + 4} textAnchor="end">{num(top * s)}</text></g>)}
        {[0, 0.5, 1].map((s) => <text key={s} x={x(begin + (end - begin) * s)} y={HEIGHT - 6} textAnchor={s === 0 ? "start" : s === 1 ? "end" : "middle"}>{clock.format((begin + (end - begin) * s) * 1000)}</text>)}
        {deals.map((d, i) => <circle key={i} className="dot" r={4} cx={x(d.at)} cy={y(d.price)} />)}
        {at && <circle className="dot" r={7} cx={x(at.at)} cy={y(at.price)} />}
      </svg>
      {at && (
        <div className="tip" style={x(at.at) > width / 2 ? { right: width - x(at.at) + 14 } : { left: x(at.at) + 14 }}>
          <b>{num(at.price)} за штуку</b><span>{num(at.count)} шт., {when(at.at)}</span>
          <span>{at.side === "sold" ? `${at.name} продає` : `${at.name} купує`}{at.person && (at.side === "sold" ? `, купує ${at.person}` : `, продає ${at.person}`)}</span>{at.town && <span>{at.town}</span>}
        </div>)}
    </div>
  );
}
