import { type ReactNode, useState } from "react";
import type { Head, Pair, Thing } from "./api";
import { Go } from "./router";
import { GROUPS, num } from "./words";

export function Icon({ name, size = 32 }: { name?: string; size?: number }) {
  const [broken, setBroken] = useState("");
  const style = { width: size, height: size };
  return name && broken !== name
    ? <img className="icon" src={`/icons/${encodeURIComponent(name)}.png`} alt="" loading="lazy" style={style} onError={() => setBroken(name)} />
    : <span className="icon none" style={style} aria-hidden />;
}

export function Crest({ server, number }: { server: string; number: number }) {
  return number ? <img className="crest" src={`/crests/${server}/${number}.png`} alt="" onError={(e) => e.currentTarget.remove()} /> : null;
}

export function Bar({ kind, value, label }: { kind: "hp" | "mp" | "cp" | "exp"; value: Pair; label?: string }) {
  const [now, most] = value;
  const share = most ? Math.min(100, Math.max(0, ((now ?? 0) / most) * 100)) : 0;
  return (
    <div className={`bar ${kind}`}>
      <i style={{ width: `${share}%` }} />
      <span>{label ?? `${kind.toUpperCase()} ${num(now)} / ${num(most)}`}</span>
    </div>
  );
}

export function Panel({ title, count, children, tools, className = "" }: {
  title: string; count?: number; children: ReactNode; tools?: ReactNode; className?: string;
}) {
  return (
    <section className={`panel ${className}`}>
      <header><h2>{title}{count != null && <small>{num(count)}</small>}</h2>{tools}</header>
      {children}
    </section>
  );
}

export function Badge({ kind = "", children, title }: { kind?: string; children: ReactNode; title?: string }) {
  return <span className={`badge ${kind}`} title={title}>{children}</span>;
}

export const thingName = (t: Thing) => `${t.enchant ? `+${t.enchant} ` : ""}${t.name}`;

export function ThingRow({ thing, more }: { thing: Thing; more?: ReactNode }) {
  return (
    <li className="thing" title={`${thingName(thing)}${thing.item ? `\nid ${thing.item}` : ""}${thing.object ? `, предмет ${thing.object}` : ""}`}>
      <Icon name={thing.icon} />
      <span className="what">
        <b>{thing.item ? <Go to={`/item/${thing.item}`}>{thingName(thing)}</Go> : thingName(thing)}{thing.grade && thing.grade !== "NONE" && <em className="grade">{thing.grade}</em>}</b>
        {more ?? ((thing.count ?? 1) > 1 && <small>{num(thing.count)} шт.</small>)}
      </span>
    </li>
  );
}

export function Note({ children, kind = "" }: { children: ReactNode; kind?: string }) {
  return <p className={`note ${kind}`}>{children}</p>;
}

/** Names and values; those without a value are left out. */
export function Pairs({ rows }: { rows: [string, ReactNode][] }) {
  return <dl>{rows.filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false)
    .map(([k, v]) => <div key={k} className="pair"><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

export function Traits({ of, words }: { of?: Record<string, number>; words: Record<string, string> }) {
  return <ul className="traits">{Object.entries(of ?? {}).map(([k, v]) =>
    <li key={k}><span>{words[k] ?? k}</span><i><b style={{ width: `${Math.round(v * 100)}%` }} /></i><small>{Math.round(v * 100)}</small></li>)}</ul>;
}

/** A character in somebody else's list: its name, and whose it is. */
export function Person({ r, server }: { r: Head; server: string }) {
  return <><Go to={`/character/${server}/${r.id}`} className="name">{r.name}</Go> <Badge kind={r.group}>{r.agent ?? GROUPS[r.group]}</Badge></>;
}

type Column<T> = { name: string; show: (r: T) => ReactNode; sort?: (r: T) => string | number; n?: boolean };
/** A table the reader can put in order. Until then it stays as it came. */
export function Table<T>({ rows, columns, id, empty }: { rows: T[]; columns: Column<T>[]; id: (r: T) => string | number; empty?: string }) {
  const [by, setBy] = useState<{ column: number; down: boolean } | null>(null);
  const value = by && columns[by.column]?.sort;
  const shown = value ? [...rows].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    return (typeof x === "string" && typeof y === "string" ? x.localeCompare(y) : Number(x) - Number(y)) * (by.down ? -1 : 1);
  }) : rows;
  return (
    <>
      <div className="scroll"><table>
        <thead><tr>{columns.map((c, i) => <th key={c.name} className={c.n ? "n" : ""} aria-sort={by?.column === i ? (by.down ? "descending" : "ascending") : undefined}>{c.sort
          ? <button type="button" onClick={() => setBy({ column: i, down: by?.column === i ? !by.down : !!c.n })}>{c.name}{by?.column === i && (by.down ? " ↓" : " ↑")}</button> : c.name}</th>)}</tr></thead>
        <tbody>{shown.map((r) => <tr key={id(r)}>{columns.map((c) => <td key={c.name} className={c.n ? "n" : ""}>{c.show(r)}</td>)}</tr>)}</tbody>
      </table></div>
      {!rows.length && empty && <p className="empty">{empty}</p>}
    </>
  );
}
