import { useState } from "react";
import { type Parties as Answer, usePoll, useWorld } from "../api";
import { Badge, Bar, Note, Person } from "../parts";
import { Go } from "../router";
import { doing, LOOT, num, place, plural } from "../words";

/** Farther than this from the leader a member gets no share of the experience. */
const TOGETHER = 1500;

export function Parties() {
  const server = useWorld();
  const { data, error } = usePoll<Answer>(server && `/api/parties/${server}`, 5);
  const [text, setText] = useState("");
  const low = text.trim().toLowerCase();
  const rows = (data?.rows ?? []).filter((p) => !low || p.place?.name.toLowerCase().includes(low) || p.members.some((m) => `${m.name} ${m.class} ${m.agent ?? ""}`.toLowerCase().includes(low)));
  const people = (data?.rows ?? []).reduce((n, p) => n + p.members.length, 0);
  return (
    <main>
      {error && <Note kind="bad">{error.message}{data && ". Показую останнє відоме."}</Note>}
      {!data || !server ? !error && <Note>Завантажую…</Note> : !data.known ? <Note>Паті видно лише наживо, а живих даних із гейм-сервера зараз немає.</Note> : (
        <>
          <div className="filters"><input type="search" placeholder="Ім'я, клас, код агента, місце" value={text} onChange={(e) => setText(e.target.value)} /></div>
          <p className="summary">{num(data.rows.length)} {plural(data.rows.length, "паті", "паті", "паті")}, у них {num(people)} {plural(people, "персонаж", "персонажі", "персонажів")}. Без паті: {num(data.alone)}.</p>
          <div className="cards wide">{rows.map((p) => (
            <section key={p.id} className="panel">
              <header><h2>{place(p.place)}<small>{p.levels[0] === p.levels[1] ? p.levels[0] : `${p.levels[0]}–${p.levels[1]}`} рівень</small></h2>
                <Go to={`/map?server=${server}&party=${p.id}&id=${p.id}`}>На карті</Go></header>
              <p className="badges">{p.loot && <Badge>здобич: {LOOT[p.loot] ?? p.loot}</Badge>}{p.spread > TOGETHER && <Badge kind="bad" title="Найбільша відстань від лідера">розійшлися на {num(p.spread)}</Badge>}</p>
              <ul className="mates">{p.members.map((m) => (
                <li key={m.id} className={m.dead ? "dead" : ""}>
                  <span><Person r={m} server={server} />{m.leader && <> <Badge kind="gold">лідер</Badge></>}
                    <small className="title">{m.level}, {m.class}{m.dead ? ", мертвий" : m.fights ? ", б'ється" : m.sits ? ", сидить" : ""}{m.step && `. ${doing(m.step)}`}</small></span>
                  <span><Bar kind="hp" value={m.hp} /><Bar kind="mp" value={m.mp} /></span>
                </li>))}</ul>
            </section>))}</div>
          {!rows.length && <p className="empty">{low ? "Такої паті немає." : "Зараз ніхто не грає в паті."}</p>}
        </>
      )}
    </main>
  );
}
