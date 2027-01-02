import type { ReactNode } from "react";
import { type Attention as Answer, type Case, usePoll } from "../api";
import { Note, Panel } from "../parts";
import { ago, doing, event, num, PARTS, reason, span, when } from "../words";
import { Of, useServer } from "./Events";

/** So many of a list are seen at once. */
const SHOWN = 20;

export function Attention() {
  const server = useServer();
  const { data: a, error } = usePoll<Answer>(server ? `/api/attention/${server}` : null, 30);
  if (server === "") return <main><Note>Агенти не підключені.</Note></main>;
  if (!a || !server) return <main>{error ? <Note kind="bad">{error.message}</Note> : <Note>Завантажую…</Note>}</main>;
  const l = a.limits, early = a.watched_s < l.still_min * 60;

  const list = <T extends Case>(title: string, about: string, rows: T[], what: (r: T) => ReactNode, none = "Нікого.") => {
    const lines = (some: T[]) => (
      <ul className="feed wide">{some.map((r, i) => (
        <li key={i}><time title={when(r.at)}>{ago(r.at)}</time><span className="whose"><Of r={r} server={server} /></span><span>{what(r)}</span></li>))}</ul>);
    return (
    <Panel title={title} count={rows.length}>
      <p><small>{about}</small></p>
      {rows.length > 0 && lines(rows.slice(0, SHOWN))}
      {rows.length > SHOWN && <details><summary>Ще {num(rows.length - SHOWN)}</summary>{lines(rows.slice(SHOWN))}</details>}
      {!rows.length && <p className="empty">{none}</p>}
    </Panel>);
  };
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      {a.missing.length > 0 && <Note kind="bad">Не вдалося прочитати: {a.missing.map((m) => PARTS[m] ?? m).join(", ")}.</Note>}
      <p className="summary">Запущено агентів: {num(a.runs)}. Список оновлюється раз на хвилину.</p>
      {list("Застрягли", `Понад ${l.still_min} хв на одному місці без досвіду, хоча мали б рухатись`, a.still,
        (r) => <>{doing(r.step)}<small> {[r.place, reason(r.result)].filter(Boolean).join("; ")}</small></>,
        early ? `Сайт спостерігає лише ${span(a.watched_s)}, потрібно ${l.still_min} хв.` : "Нікого.")}
      {list("Часто гинуть", `Від ${l.deaths} смертей за ${l.death_h} год`, a.deaths, (r) => <>Смертей: {r.n}</>)}
      {list("Дія повторно не вдається", `Від ${l.failures} невдач за ${l.fail_h} год`, a.failing, (r) => <>{event(r.kind)}, разів: {r.n}<small> {reason(r.reason)}</small></>)}
      {list("Упав процес", `Сесія обірвалась за останні ${l.fallen_h} год; зупинка всіх разом не рахується`, a.fallen, (r) => <>{r.runs ? "вже знову працює" : "не працює"}{r.n > 1 && `, обривів: ${r.n}`}<small> {r.host}</small></>)}
      {list("Мовчать", `Процес живий, але понад ${l.silent_min} хв нічого не повідомляв`, a.silent, () => "")}
    </main>
  );
}
