import { type Board, type Told, usePoll, type Whose } from "../api";
import { Badge, Note } from "../parts";
import { Go, go, useAddress } from "../router";
import { when } from "../words";
import { useBack, What } from "./Agent";

const FILTERS: [string, string][] = [["", "Усе важливе"], ["death", "Смерті"], ["level", "Рівні"], ["class", "Зміна класу"], ["raid", "Рейди"], ["clan", "Клани"],
  ["enchant", "Заточка"], ["deal", "Угоди"], ["craft", "Крафт"], ["pet", "Улюбленці"], ["party", "Паті"], ["store", "Крамниці"]];

/** The server the agents play on, if none is said. */
export function useServer() {
  const asked = useAddress().searchParams.get("server");
  const board = usePoll<Board>(asked ? null : "/api/status", 60).data;
  return asked ?? board?.agents_server ?? null;
}

export function Of({ r, server }: { r: Whose; server: string }) {
  return (
    <>{r.char_id ? <Go to={`/character/${server}/${r.char_id}`} className="name">{r.name}</Go> : <b>{r.name}</b>}{" "}
      {r.agent && <Go to={`/agent/${server}/${r.agent_id}`} className="tag"><Badge kind="agent">{r.agent}</Badge></Go>}</>
  );
}

export function Events() {
  const kind = useAddress().searchParams.get("kind") ?? "";
  const server = useServer();
  return (
    <main>
      <nav className="chips">{FILTERS.map(([k, name]) =>
        <button key={k} type="button" aria-pressed={kind === k} onClick={() => go(k ? `/events?kind=${k}` : "/events", true)}>{name}</button>)}</nav>
      {server === "" ? <Note>Агенти не підключені.</Note> : server ? <List key={kind} server={server} kind={kind} /> : <Note>Завантажую…</Note>}
    </main>
  );
}

function List({ server, kind }: { server: string; kind: string }) {
  const { rows, loaded, error, more } = useBack<Told>(`/api/events/${server}?kind=${kind}`, 10, (v) => (v as { rows?: Told[] }).rows ?? []);
  return (
    <section className="panel">
      {error && <Note kind="bad">{error.message}</Note>}
      {!loaded && !error && <p className="empty">Завантажую…</p>}
      <ul className="feed wide">{rows.map((h) => (
        <li key={h.id}><time>{when(h.at)}</time><span className="whose"><Of r={h} server={server} /></span>
          <span><What h={h} person={h.person && (h.person_id ? <Go to={`/character/${server}/${h.person_id}`}>{h.person}</Go> : h.person)} /></span></li>))}</ul>
      {more && <button type="button" onClick={more}>Раніші</button>}
      {loaded && !rows.length && <p className="empty">Такого ще не було.</p>}
    </section>
  );
}
