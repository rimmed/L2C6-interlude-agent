import { useState } from "react";
import { type Board, type Curve as Points, type Feed, type Port, type Up, usePoll } from "../api";
import { Curve } from "../Curve";
import { Note, Panel } from "../parts";
import { Go } from "../router";
import { num, plural, span } from "../words";

const FEEDS: Record<Feed, string> = {
  live: "наживо", stale: "перервані", away: "сервер їх не віддає", off: "не ввімкнені",
};
const RANGES = [[6, "6 год"], [24, "Доба"], [168, "Тиждень"], [720, "Місяць"]] as const;

function Light({ of, yes = "працює", no = "не відповідає" }: { of: Up; yes?: string; no?: string }) {
  const kind = of.up === null ? "unknown" : of.up ? "good" : "bad";
  return <span className={`light ${kind}`}>{of.up === null ? "невідомо" : of.up ? yes : no}</span>;
}

function Ports({ ports }: { ports: Port[] }) {
  return <ul className="ports">{ports.map((p) => <li key={p.port}><Light of={p} yes={`${p.name}, порт ${p.port}`} no={`${p.name}, порт ${p.port}: не відповідає`} />
    {p.up && <small>{num(p.ms)} мс</small>}</li>)}</ul>;
}

/** The site only knows since when it sees a thing so, and it began to look when it was started. */
const since = (u: Up) => (u.since ? `без змін ${span(Date.now() / 1000 - u.since)}` : "");

export function Servers() {
  const { data, error } = usePoll<Board>("/api/status", 5);
  if (!data) return error ? <Note kind="bad">{error.message}</Note> : <Note>Завантажую…</Note>;
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      <div className="cards">
        <Panel title="Логін-сервер">
          <p className="big"><Light of={data.login} /></p>
          <small>{since(data.login)}</small>
          <Ports ports={data.login.ports} />
        </Panel>
        {data.servers.map((s) => (
          <Panel key={s.id} title={`Гейм-сервер ${s.name}`}>
            <p className="big"><Light of={s} /></p>
            <small>{s.java.uptime ? `запущений ${span(s.java.uptime)} тому` : since(s)}</small>
            <Ports ports={s.ports} />
            <dl>
              <dt>База</dt><dd><Light of={s.database} /></dd>
              <dt>Живі дані</dt><dd>{FEEDS[s.feed.state]}{s.feed.state === "live" && s.feed.age != null && `, ${num(s.feed.age)} с тому`}</dd>
              <dt>Усього персонажів</dt><dd>{num(s.characters)}</dd>
              {s.java.memory != null && <><dt>Пам'ять</dt><dd>{num(s.java.memory)} з {num(s.java.memory_max)} МБ</dd></>}
            </dl>
          </Panel>
        ))}
        {data.agents && (
          <Panel title="Агенти">
            <p className="big">{data.agents.agents == null ? <Light of={data.agents} /> : `${num(data.agents.hosts.reduce((n, h) => n + h.runs, 0))} з ${num(data.agents.agents)}`}</p>
            <small>{data.agents.agents != null && "зараз запущено"}</small>
            <dl>
              <dt>База</dt><dd><Light of={data.agents} /></dd>
              {data.agents.hosts.map((h) => <div key={h.host} className="pair"><dt>{h.host || "машина без назви"}</dt>
                <dd>{num(h.runs)} {plural(h.runs, "агент", "агенти", "агентів")}</dd></div>)}
            </dl>
          </Panel>
        )}
      </div>
      {data.servers.map((s) => <Now key={s.id} server={s} />)}
    </main>
  );
}

function Now({ server }: { server: Board["servers"][number] }) {
  const [hours, setHours] = useState(24);
  const curve = usePoll<Points>(`/api/history/${server.id}?hours=${hours}`, 60);
  const to = (group: string) => `/online?server=${server.id}${group && `&group=${group}`}`;
  const c = server.counts;
  return (
    <Panel title={`Онлайн, ${server.name}`} tools={
      <div className="choice">{RANGES.map(([h, name]) => <button key={h} type="button" className={h === hours ? "on" : ""} onClick={() => setHours(h)}>{name}</button>)}</div>}>
      {c ? (
        <div className="tiles">
          <Go to={to("")}><b>{num(c.online)}</b>усього</Go>
          <Go to={to("player")}><b>{num(c.player)}</b>{plural(c.player, "людина", "людини", "людей")}</Go>
          <Go to={to("agent")}><b>{num(c.agent)}</b>{plural(c.agent, "агент", "агенти", "агентів")}</Go>
          <Go to={to("offline_shop")}><b>{num(c.offline_shop)}</b>{plural(c.offline_shop, "офлайн-крамниця", "офлайн-крамниці", "офлайн-крамниць")}</Go>
          {c.rl > 0 && <Go to={to("rl")}><b>{num(c.rl)}</b>{plural(c.rl, "тестовий", "тестові", "тестових")}</Go>}
        </div>
      ) : <Note kind="bad">Хто онлайн, зараз невідомо: база не відповідає.</Note>}
      {curve.data && <Curve points={curve.data} hours={hours} />}
    </Panel>
  );
}
