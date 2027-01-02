import { useEffect, useState } from "react";
import { type Board, type Line, type Online as Answer, usePoll } from "../api";
import { Badge, Bar, Crest, Note } from "../parts";
import { Go, go, useAddress } from "../router";
import { doing, GROUPS, num, place, plural, state, STORES } from "../words";

const COLUMNS = [["name", "Ім'я"], ["level", "Рівень"], ["class", "Клас"], ["clan", "Клан"], ["place", "Місце"], ["doing", "Що робить"]] as const;
const FIRST_DOWN = new Set(["level"]);

export function Online() {
  const url = useAddress();
  const query = url.searchParams;
  const board = usePoll<Board>("/api/status", 30).data;
  const server = query.get("server") ?? board?.servers[0]?.id;
  const order = query.get("order") ?? "level";
  const down = (query.get("down") ?? "true") === "true";

  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(query);
    if (!("page" in changes)) next.delete("page");
    for (const [k, v] of Object.entries(changes)) v ? next.set(k, v) : next.delete(k);
    go(`/online?${next}`, true);
  };
  const [text, setText] = useState(query.get("q") ?? "");
  useEffect(() => {
    if (text === (query.get("q") ?? "")) return;
    const timer = window.setTimeout(() => set({ q: text }), 300);
    return () => window.clearTimeout(timer);
  });

  const asked = new URLSearchParams(query);
  asked.delete("server");
  asked.delete("place");
  const { data, error } = usePoll<Answer>(server ? `/api/online/${server}?${asked}` : null, 5);
  const level = (key: string) => (
    <input type="number" min={1} max={99} aria-label={key === "level_from" ? "Рівень від" : "Рівень до"} placeholder={key === "level_from" ? "від" : "до"}
      value={query.get(key) ?? ""} onChange={(e) => set({ [key]: e.target.value })} />
  );
  return (
    <main>
      <div className="filters">
        {(board?.servers.length ?? 0) > 1 && (
          <select aria-label="Сервер" value={server} onChange={(e) => set({ server: e.target.value })}>
            {board!.servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>)}
        <input type="search" placeholder="Ім'я, титул, клан, місце, код агента" value={text} onChange={(e) => setText(e.target.value)} />
        <select aria-label="Хто" value={query.get("group") ?? ""} onChange={(e) => set({ group: e.target.value })}>
          <option value="">Усі</option>{Object.entries(GROUPS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <select aria-label="Торгівля" value={query.get("store") ?? ""} onChange={(e) => set({ store: e.target.value })}>
          <option value="">Торгує чи ні</option><option value="any">Торгує</option>{Object.entries(STORES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <select aria-label="Місто поруч" value={query.get("town") ?? ""} onChange={(e) => set({ town: e.target.value })}>
          <option value="">Усі околиці</option>{data?.towns.map((t) => <option key={t}>{t}</option>)}</select>
        <span className="range">Рівень {level("level_from")}{level("level_to")}</span>
        {query.get("clan") && <button type="button" onClick={() => set({ clan: "" })}>Один клан ✕</button>}
        {query.get("near") && <button type="button" onClick={() => set({ near: "", place: "" })}>Поруч: {query.get("place") ?? query.get("near")} ✕</button>}
      </div>
      {error && <Note kind="bad">{error.message}{data && ". Показую останнє відоме."}</Note>}
      {!data ? !error && <Note>Завантажую…</Note> : (
        <>
          <p className="summary">
            {num(data.total)} {plural(data.total, "персонаж", "персонажі", "персонажів")}{data.total !== data.all && ` з ${num(data.all)} онлайн`}.{" "}
            {data.feed === "live" ? "Дані наживо." : "Місце і здоров'я з бази: вони можуть відставати на 15 хвилин і більше."}
          </p>
          <div className="scroll">
            <table className="people">
              <thead><tr>{COLUMNS.map(([key, name]) => (
                <th key={key} aria-sort={order === key ? (down ? "descending" : "ascending") : undefined}>
                  <button type="button" onClick={() => set({ order: key, down: String(order === key ? !down : FIRST_DOWN.has(key)) })}>
                    {name}{order === key && (down ? " ↓" : " ↑")}</button></th>))}<th>Стан</th></tr></thead>
              <tbody>{data.rows.map((r) => <Row key={r.id} r={r} />)}</tbody>
            </table>
          </div>
          {!data.rows.length && <p className="empty">Нікого не знайдено.</p>}
          {data.pages > 1 && (
            <nav className="pages">
              <button type="button" disabled={data.page <= 1} onClick={() => set({ page: String(data.page - 1) })}>Назад</button>
              Сторінка {data.page} з {data.pages}
              <button type="button" disabled={data.page >= data.pages} onClick={() => set({ page: String(data.page + 1) })}>Далі</button>
            </nav>)}
        </>
      )}
    </main>
  );
}

export function Who({ r }: { r: Line }) {
  return (
    <>
      <Go to={`/character/${r.server}/${r.id}`} className="name">{r.name}</Go>{" "}
      <Badge kind={r.group}>{r.agent ?? GROUPS[r.group]}</Badge>
      {r.title && <small className="title">{r.title}</small>}
    </>
  );
}

function Row({ r }: { r: Line }) {
  return (
    <tr className={r.dead ? "dead" : ""}>
      <td><Who r={r} /></td>
      <td className="n">{r.level}</td>
      <td>{r.class}</td>
      <td>{r.clan && <Go to={`/clan/${r.server}/${r.clan.id}`} className="clan"><Crest server={r.server} number={r.clan.crest} />{r.clan.name}</Go>}</td>
      <td title={`${r.x}, ${r.y}, ${r.z}`}>{place(r.place)}</td>
      <td>{r.store ? STORES[r.store] : doing(r.step)}</td>
      <td className="state">{r.dead || r.fights || r.sits || r.offline_shop || r.store ? <span>{state(r)}</span> : null}
        {r.party && <Badge title={`Паті ${r.party}`}>паті</Badge>}{r.karma > 0 && <Badge kind="bad">PK</Badge>}
        <Bar kind="hp" value={r.hp} /></td>
    </tr>
  );
}
