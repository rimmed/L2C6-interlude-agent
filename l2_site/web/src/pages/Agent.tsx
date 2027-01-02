import { type ReactNode, useEffect, useState } from "react";
import { type Agent as Answer, ask, type Happening, type Liked, type Pair, type Partner, type Said, type Thing, usePoll } from "../api";
import { Badge, Note, Pairs, Panel, Traits } from "../parts";
import { Go } from "../router";
import {
  ago, AIMS, CHANNELS, doing, event, GOALS, KINDS, milestone, MODES, MOTIVES, NEEDS, num, PARTS, partner, plural, PRACTICE, reason, REMEDIES, span, state, STATUS, told, TRAITS, WAYS, when,
} from "../words";

export function Agent({ server, id }: { server: string; id: string }) {
  const base = `/api/agents/${server}/${id}`;
  const { data: a, error } = usePoll<Answer>(base, 15);
  if (!a) return <main>{error ? <Note kind="bad">{error.status === 404 ? "Такого агента немає." : error.message}</Note> : <Note>Завантажую…</Note>}</main>;
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      {a.missing.length > 0 && <Note kind="bad">Не вдалося прочитати: {a.missing.map((m) => PARTS[m] ?? m).join(", ")}.</Note>}
      <header className="hero">
        <div>
          <h1>Агент {a.code}{a.nick !== a.code && <small>{a.nick}</small>}</h1>
          <p className="badges">
            <Badge kind={a.runs ? "good" : ""}>{a.runs ? "запущений" : "не запущений"}</Badge>
            {a.state !== "active" && <Badge>{a.state}</Badge>}
            {a.plan && <Badge>{num(Math.round(a.plan.hours))} год гри</Badge>}
          </p>
        </div>
        {a.runs && <p className="process"><small>Машина {a.host}, процес {a.pid}</small></p>}
      </header>
      <div className="columns">
        <div>
          <Characters a={a} />
          <Plan a={a} />
          <Talks base={base} />
          <Journal base={base} a={a} />
          <Trade a={a} />
        </div>
        <div>
          <Nature a={a} />
          <Needs a={a} />
          <People a={a} />
          <Sessions a={a} />
        </div>
      </div>
    </main>
  );
}

function Person({ a, name }: { a: Answer; name: string }) {
  const id = a.ids[name];
  return id ? <Go to={`/character/${a.server}/${id}`}>{name}</Go> : <>{name}</>;
}

function Characters({ a }: { a: Answer }) {
  return (
    <Panel title="Персонажі" count={a.characters.length}>
      {a.characters.map((c) => (
        <article key={c.character} className="quest">
          <h3>{c.line ? <Go to={`/character/${a.server}/${c.line.id}`}>{c.name}</Go> : c.name ?? "ще без персонажа"}
            <small>{c.line && `${c.line.level} рівень, ${c.line.class}`}</small></h3>
          <p className="badges">
            <Badge>{c.main ? "основний" : KINDS[c.kind] ?? c.kind}</Badge>
            {c.line && <Badge kind={c.line.online ? "good" : ""}>{state(c.line)}</Badge>}
            {c.grown && <Badge>дорощений</Badge>}{c.given_up && <Badge>покинутий</Badge>}
          </p>
          <Pairs rows={[
            ["Зараз", a.runs && doing(c.step)], ["Останній результат", c.result && (STATUS[c.result] ?? reason(c.result))], ["Режим", c.mode && (MODES[c.mode] ?? c.mode)], ["Причина", reason(c.why)], ["Місце полювання", c.area],
            ["Навіщо створений", !c.main && c.reason], ["Ростити до", !c.main && c.goal_level && `${c.goal_level} рівня`], ["Акаунт", c.key], ["Смертей", num(c.deaths)],
            ["Оновлено", c.seen && ago(c.seen)],
          ]} />
        </article>))}
    </Panel>
  );
}

function Plan({ a }: { a: Answer }) {
  const p = a.plan;
  if (!p || (!p.aims.length && !p.goal)) return <Panel title="Цілі"><p className="empty">Цілей у базі немає: агент ще не грав з увімкненими цілями.</p></Panel>;
  const g = p.goal;
  return (
    <Panel title="Цілі">
      {g && (<>
        <p className="big">{GOALS[g.kind] ?? g.kind}</p>
        <Share of={g.much ? g.done / g.much : 0} label={`${round(g.done)} з ${round(g.much)}`} />
        <small>{g.left_h > 0 ? `Дає собі ще ${round(g.left_h)} год гри` : "Час на ціль вийшов"}</small></>)}
      <Pairs rows={[["Сьогодні хоче", AIMS[p.tonight] ?? p.tonight], ["Як саме", p.ways.map((w) => WAYS[w] ?? w).join("; ")]]} />
      <h3>Чого хоче від гри</h3>
      <ul className="plainlist">{p.aims.map((m) => (
        <li key={m.aim}><span>{AIMS[m.aim] ?? m.aim}</span><small>вага {percent(m.weight)}{m.content != null && `, задоволений на ${percent(m.content)}`}</small></li>))}</ul>
      <h3>Що вміє як гравець</h3>
      <Traits of={p.skills} words={PRACTICE} />
    </Panel>
  );
}

const percent = (v: number) => `${Math.round(v * 100)} %`;
const round = (v: number) => num(Math.abs(v) >= 100 ? Math.round(v) : Math.round(v * 10) / 10);

function Share({ of, label }: { of: number; label: string }) {
  return <div className="bar exp"><i style={{ width: `${Math.min(100, Math.max(0, of * 100))}%` }} /><span>{label}</span></div>;
}

function Nature({ a }: { a: Answer }) {
  const p = a.persona;
  return (
    <Panel title="Характер">
      {!p ? <p className="empty">Невідомий.</p> : (<>
        <Traits of={p.traits} words={TRAITS} />
        <h3>Мотиви</h3><Traits of={p.motives} words={MOTIVES} />
        <Pairs rows={[["Реакція", `${num(p.reaction_s)} с`], ["Перерва", `кожні ${num(Math.round(p.break_every_min))} хв на ${num(Math.round(p.break_min))} хв`],
          ["Витривалість", `${num(p.stamina_h)} год`]]} /></>)}
    </Panel>
  );
}

function Needs({ a }: { a: Answer }) {
  return (
    <Panel title="Чого бракує" count={a.needs.length}>
      {a.needs.map((n) => (
        <article key={n.need} className="quest">
          <h3>{NEEDS[n.need] ?? n.need}<small>втрачено {round(n.lost)} год{n.sessions > 0 && `, ${n.sessions} ${plural(n.sessions, "сесія", "сесії", "сесій")} поспіль`}</small></h3>
          {n.remedy && <p>Пробує: {REMEDIES[n.remedy] ?? n.remedy}</p>}
          {n.tried.length > 0 && <small>Вже пробував: {n.tried.map((t) =>
            `${REMEDIES[t.remedy] ?? t.remedy} (${round(t.tries)}, допомогло на ${percent(t.tries ? t.helped / t.tries : 0)})`).join(", ")}</small>}
        </article>))}
      {!a.needs.length && <p className="empty">Нічого не бракує, або ще не відчув.</p>}
    </Panel>
  );
}

function People({ a }: { a: Answer }) {
  const list = (people: Liked[]) => people.map((p) => (
    <li key={p.name} title={p.facts.join("\n")}><span><Person a={a} name={p.name} />{p.facts.length > 0 && <small> {p.facts.at(-1)}</small>}</span>
      <small>{p.attitude > 0 && "+"}{num(p.attitude)}</small></li>));
  return (
    <Panel title="Стосунки" count={a.people.total}>
      {a.people.liked.length > 0 && <><h3>Кого любить</h3><ul className="plainlist">{list(a.people.liked)}</ul></>}
      {a.people.disliked.length > 0 && <><h3>Кого не любить</h3><ul className="plainlist">{list(a.people.disliked)}</ul></>}
      {!a.people.liked.length && !a.people.disliked.length && <p className="empty">Ні до кого ще не має ставлення.</p>}
      {a.clans.length > 0 && <><h3>Думка про клани</h3><ul className="plainlist">{a.clans.map((c) =>
        <li key={c.name}><span>{c.name}{c.recruiter && <small> кличе <Person a={a} name={c.recruiter} /></small>}</span><small>{c.opinion > 0 && "+"}{num(c.opinion)}</small></li>)}</ul></>}
      {a.crafters.length > 0 && <><h3>Знайомі крафтери</h3><ul className="plainlist">{a.crafters.map((c) =>
        <li key={c.name}><span><Person a={a} name={c.name} /> <small>{c.town}</small></span><small>{ago(c.seen)}</small></li>)}</ul></>}
    </Panel>
  );
}

const ENDS: Record<string, string> = { stop: "завершив сам", lost: "процес зник" };

function Sessions({ a }: { a: Answer }) {
  const names = Object.fromEntries(a.characters.map((c) => [c.character, c.name]));
  return (
    <Panel title="Сесії" count={a.sessions.length}>
      {a.pace && <p>У середньому за годину: {num(a.pace.exp)} досвіду, {num(a.pace.adena)} адени <small>(за {num(a.pace.hours)} год)</small></p>}
      <ul className="sessions">{a.sessions.map((s) => {
        const on = !s.end && a.runs, gain = (p: Pair) => (p[0] != null && p[1] != null ? p[1] - p[0] : null);
        const levels = s.level[0] != null && s.level[1] != null && (s.level[0] === s.level[1] ? `${s.level[1]} рівень` : `${s.level[0]} → ${s.level[1]} рівень`);
        return (
          <li key={`${s.character}${s.from}`}>
            <b>{when(s.from)}, {span((on ? Date.now() / 1000 : s.to ?? s.from) - s.from)}</b>
            <small>{[a.characters.length > 1 && names[s.character], levels, gain(s.exp) != null && `досвід ${num(gain(s.exp))}`, gain(s.adena) != null && `адена ${num(gain(s.adena))}`,
              on ? "триває" : ENDS[s.end ?? ""] ?? s.end ?? "обірвалась"].filter(Boolean).join(", ")}</small>
          </li>);
      })}</ul>
      {!a.sessions.length && <p className="empty">Ще не грав.</p>}
    </Panel>
  );
}

/** A list that goes back in time: the newest are asked again, the older ones added by the button. */
export function useBack<T extends { id: string | number; at: number }>(path: string, seconds: number, rowsOf: (answer: unknown) => T[] = (v) => v as T[]) {
  const { data, error } = usePoll<unknown>(path, seconds);
  const [older, setOlder] = useState<{ path: string; rows: T[]; end: boolean }>({ path, rows: [], end: false });
  const [kept, setKept] = useState<{ path: string; rows: T[] }>({ path, rows: [] });
  const fresh = data ? rowsOf(data) : null;
  useEffect(() => {
    // what was the newest page a moment ago stays, or there would be a gap before the older ones
    if (fresh) setKept((was) => ({ path, rows: merge(fresh, was.path === path ? was.rows : []) }));
  }, [data, path]);
  const mine = older.path === path ? older : { path, rows: [], end: false };
  const rows = merge(fresh ?? [], kept.path === path ? kept.rows : [], mine.rows);
  const more = async () => {
    const last = rows.at(-1);
    if (!last) return;
    const next = rowsOf(await ask(`${path}${path.includes("?") ? "&" : "?"}before=${last.at}`).catch(() => []));
    setOlder({ path, rows: merge(mine.rows, next), end: !next.some((n) => !rows.some((r) => r.id === n.id)) });
  };
  return { rows, loaded: !!data, error, more: mine.end || !rows.length ? null : more };
}

function merge<T extends { id: string | number; at: number }>(...lists: T[][]): T[] {
  return [...new Map(lists.flat().map((r) => [r.id, r])).values()].sort((a, b) => b.at - a.at);
}

function Talks({ base }: { base: string }) {
  const [person, setPerson] = useState("");
  const partners = usePoll<Partner[]>(`${base}/partners`, 60).data ?? [];
  const { rows, loaded, error, more } = useBack<Said>(`${base}/talk${person && `?person=${person}`}`, 15);
  return (
    <Panel title="Розмови" tools={partners.length > 0 && (
      <select aria-label="Співрозмовник" value={person} onChange={(e) => setPerson(e.target.value)}>
        <option value="">З усіма</option>{partners.map((p) => <option key={p.person} value={p.person}>{partner(p.name)} ({num(p.lines)})</option>)}</select>)}>
      {error && <p className="empty">{error.message}</p>}
      <div className="talk">
        {rows.map((r) => (
          <p key={r.id} className={r.mine ? "mine" : ""}>
            <small>{r.mine ? `до ${partner(r.name)}` : partner(r.name)}, {CHANNELS[r.channel] ?? r.channel}, {when(r.at)}</small>{r.text}
          </p>))}
        {more && <button type="button" onClick={more}>Раніші</button>}
      </div>
      {loaded && !rows.length && <p className="empty">За останні 14 днів ні з ким не говорив.</p>}
    </Panel>
  );
}

function Journal({ base, a }: { base: string; a: Answer }) {
  const [failed, setFailed] = useState(false);
  const { rows, loaded, error, more } = useBack<Happening>(`${base}/journal?failed=${failed}`, 15);
  const names = Object.fromEntries(a.characters.map((c) => [c.character, c.name]));
  return (
    <Panel title="Події" tools={<label><input type="checkbox" checked={failed} onChange={(e) => setFailed(e.target.checked)} /> лише невдачі</label>}>
      {error && <p className="empty">{error.message}</p>}
      <ul className="feed">{rows.map((h) => (
        <li key={h.id}><time>{when(h.at)}</time><span>{a.characters.length > 1 && <small>{names[h.character]} </small>}<What h={h} /></span></li>))}</ul>
      {more && <button type="button" onClick={more}>Раніші</button>}
      {loaded && !rows.length && <p className="empty">Нічого не записано.</p>}
    </Panel>
  );
}

/** One thing that happened, in words. */
export function What({ h, person }: { h: Happening; person?: ReactNode }) {
  const who = person ?? h.person;
  if (h.id.startsWith("d")) return (
    <>{h.side === "sold" ? "Продав" : "Купив"} <b>{h.thing?.name}</b>{(h.count ?? 1) > 1 && ` ×${num(h.count)}`}{h.price != null ? ` по ${num(h.price)}` : " в обміні"}
      {who && <>, {h.side === "sold" ? "покупець" : "продавець"} {who}</>}{h.town && <small> {h.town}</small>}</>);
  if (h.id.startsWith("m")) {
    const by = h.kind === "death" && !h.person && typeof h.data?.by === "string" && h.data.by;
    return <>{milestone({ ...h, value: h.value ?? null, clan: h.clan ?? null, person: null })}{h.class && `: ${h.class}`}{h.kind === "death" && who ? <> від {who}</> : by && ` від ${by}`}</>;
  }
  const goods = (side: string) => (Array.isArray(h.data?.[side]) ? (h.data[side] as Thing[]).map((t) => `${t.name} ×${num(t.count)}`).join(", ") : "");
  const swap = [goods("give") && `віддав ${goods("give")}`, goods("take") && `отримав ${goods("take")}`].filter(Boolean).join(", ");
  const times = Number(h.data?.times ?? 1);
  return (
    <>{event(h.kind)}{h.thing && <>: <b>{h.thing.name}</b></>}{who && <>, {who}</>}{h.clan && `, ${h.clan}`}{swap && `: ${swap}`}
      {h.status && h.status !== "ok" && h.status !== "note" && <> <Badge kind={h.status === "failed" ? "bad" : ""}>{STATUS[h.status] ?? h.status}{times > 1 && ` ×${times}`}</Badge></>}
      <small> {[reason(h.reason), told(h.data)].filter(Boolean).join("; ")}</small></>);
}

function Trade({ a }: { a: Answer }) {
  const t = a.trade, week = t.week;
  return (
    <Panel title="Торгівля">
      <Pairs rows={[
        ["Продав за тиждень", week.sold && `${num(week.sold.adena)} адени, угод ${num(week.sold.deals)}`],
        ["Купив за тиждень", week.bought && `${num(week.bought.adena)} адени, угод ${num(week.bought.deals)}`],
        ["Хоче собі", t.wishes.map((w) => w.name).join(", ")],
        ["Заточка", a.enchants && (a.enchants.raised > 0 || a.enchants.broken > 0) && `вдалих ${num(a.enchants.raised)}, зламано ${num(a.enchants.broken)}`],
      ]} />
      {t.shelf.length > 0 && <><h3>Довго не продається</h3><ul className="plainlist">{t.shelf.map((s) =>
        <li key={s.item}><span>{s.name}</span><small>{num(s.hours)} год, знижок {s.marks}</small></li>)}</ul></>}
      {t.deals.length > 0 && <details><summary>Останні угоди: {t.deals.length}</summary><ul className="feed">{t.deals.map((d) => (
        <li key={d.id}><time>{when(d.at)}</time><span><What h={d} person={d.person && <Person a={a} name={d.person} />} /></span></li>))}</ul></details>}
      {!t.deals.length && <p className="empty">Угод ще не було.</p>}
    </Panel>
  );
}
