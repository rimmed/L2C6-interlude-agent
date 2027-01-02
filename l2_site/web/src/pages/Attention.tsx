import type { ReactNode } from "react";
import { type Attention as Answer, type Case, usePoll } from "../api";
import { Note, Panel } from "../parts";
import { ago, doing, event, num, PARTS, span, when } from "../words";
import { Of, useServer } from "./Events";

export function Attention() {
  const server = useServer();
  const { data: a, error } = usePoll<Answer>(server ? `/api/attention/${server}` : null, 30);
  if (server === "") return <main><Note>Агенти не підключені.</Note></main>;
  if (!a || !server) return <main>{error ? <Note kind="bad">{error.message}</Note> : <Note>Завантажую…</Note>}</main>;
  const l = a.limits, early = a.watched_s < l.still_min * 60;

  const list = <T extends Case>(title: string, about: string, rows: T[], what: (r: T) => ReactNode, none = "Нікого.") => (
    <Panel title={title} count={rows.length}>
      <p><small>{about}</small></p>
      <ul className="feed wide">{rows.map((r, i) => (
        <li key={i}><time title={when(r.at)}>{ago(r.at)}</time><span className="whose"><Of r={r} server={server} /></span><span>{what(r)}</span></li>))}</ul>
      {!rows.length && <p className="empty">{none}</p>}
    </Panel>
  );
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      {a.missing.length > 0 && <Note kind="bad">Не вдалося прочитати: {a.missing.map((m) => PARTS[m] ?? m).join(", ")}.</Note>}
      <p className="summary">Запущено агентів: {num(a.runs)}. Список оновлюється раз на хвилину.</p>
      {list("Застрягли", `Понад ${l.still_min} хв на одному місці без досвіду, хоча мали б рухатись`, a.still,
        (r) => <>{doing(r.step)}<small> {[r.place, r.result].filter(Boolean).join("; ")}</small></>,
        early ? `Сайт спостерігає лише ${span(a.watched_s)}, потрібно ${l.still_min} хв.` : "Нікого.")}
      {list("Часто гинуть", `Від ${l.deaths} смертей за ${l.death_h} год`, a.deaths, (r) => <>Смертей: {r.n}</>)}
      {list("Дія повторно не вдається", `Від ${l.failures} невдач за ${l.fail_h} год`, a.failing, (r) => <>{event(r.kind)}, разів: {r.n}<small> {r.reason}</small></>)}
      {list("Упав процес", `Сесія обірвалась за останні ${l.fallen_h} год`, a.fallen, (r) => <>{r.runs ? "вже знову працює" : "не працює"}{r.n > 1 && `, обривів: ${r.n}`}<small> {r.host}</small></>)}
      {list("Мовчать", `Процес живий, але понад ${l.silent_min} хв нічого не повідомляв`, a.silent, () => "")}
    </main>
  );
}
