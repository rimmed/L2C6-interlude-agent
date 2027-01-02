import { type QuestPage, usePoll, useWorld } from "../api";
import { Note, Panel, Person, Table } from "../parts";
import { num, place, plural } from "../words";

export function Quest({ id }: { id: string }) {
  const server = useWorld();
  const { data: q, error } = usePoll<QuestPage>(server && `/api/quests/${server}/${id}`, 30);
  if (!q || !server) return <main><Note kind={error ? "bad" : ""}>{error ? error.status === 404 ? "Такого квесту немає." : error.message : "Завантажую…"}</Note></main>;
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      <section className="hero"><div><h1>{q.name}<small>квест {q.quest}</small></h1>
        <p className="summary">Проходять зараз: {num(q.active)}. Виконали: {num(q.done)} {plural(q.done, "персонаж", "персонажі", "персонажів")}.</p></div></section>
      <div className="columns">
        <div><Panel title="Хто проходить" count={q.active}>
          {q.rows.length ? <Table rows={q.rows} id={(r) => r.id} columns={[
            { name: "Ім'я", sort: (r) => r.name.toLowerCase(), show: (r) => <Person r={r} server={server} /> },
            { name: "Рівень", n: true, sort: (r) => r.level ?? 0, show: (r) => r.level },
            { name: "Крок", sort: (r) => r.step, show: (r) => `${r.step}${r.title ? `. ${r.title}` : ""}` },
            { name: "Де", sort: (r) => (r.online ? r.place?.name ?? "" : "~"), show: (r) => (r.online ? place(r.place) : <small>не в грі</small>) },
          ]} /> : <p className="empty">Зараз ніхто.</p>}
          {q.active > q.rows.length && <p className="empty">Показано перших {num(q.rows.length)}.</p>}
        </Panel></div>
        <div><Panel title="Кроки" count={q.steps.length}>
          {q.steps.map((s) => <article key={s.step} className="quest"><h3>{s.step}. {s.title}{s.people > 0 && <small>тут {num(s.people)}</small>}</h3><p>{s.text}</p></article>)}
          {!q.steps.length && <p className="empty">Опису кроків немає.</p>}
        </Panel></div>
      </div>
    </main>
  );
}
