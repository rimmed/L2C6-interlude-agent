import { type ReactNode, useState } from "react";
import { type Card, type Thing, usePoll } from "../api";
import { Badge, Bar, Crest, Icon, Note, Panel, thingName, ThingRow } from "../parts";
import { Go } from "../router";
import { ago, CABALS, doing, EFFECTS, GROUPS, LOOT, milestone, MOTIVES, num, PARTS, place, plural, SEALS, SLOTS, span, state, STATS, STORES, TRAITS, when } from "../words";

const DOLL = ["head", "chest", "legs", "gloves", "feet", "under", "rhand", "lhand", "neck", "rear", "lear", "rfinger", "lfinger", "cloak", "face", "hair", "hair2"];
const ALWAYS = new Set(["head", "chest", "legs", "gloves", "feet", "rhand", "lhand", "neck", "rear", "lear", "rfinger", "lfinger"]);

export function Character({ server, id }: { server: string; id: string }) {
  const { data: c, error } = usePoll<Card>(`/api/characters/${server}/${id}`, 5);
  if (!c) return <main>{error ? <Note kind="bad">{error.status === 404 ? "Такого персонажа немає." : error.message}</Note> : <Note>Завантажую…</Note>}</main>;
  return (
    <main className="character">
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      {c.missing.length > 0 && <Note kind="bad">Не вдалося прочитати: {c.missing.map((m) => PARTS[m] ?? m).join(", ")}.</Note>}
      <Head c={c} />
      <div className="columns">
        <div>
          <Gear c={c} />
          {c.now && <Effects c={c} />}
          <Panel title="Квести" count={c.quests.active.length}><Quests c={c} /></Panel>
          {c.store_goods && <Store c={c} />}
          <Bag title="Інвентар" things={c.bag} first={<ThingRow thing={{ item: 57, name: "Adena", icon: "etc_adena_i00", count: c.adena }} more={<small>{num(c.adena)}</small>} />} />
          {c.quest_bag.length > 0 && <Bag title="Квестові речі" things={c.quest_bag} />}
          {c.warehouse.length > 0 && <Bag title="Склад" things={c.warehouse} />}
          {c.pet_bag.length > 0 && <Bag title="Речі пета" things={c.pet_bag} />}
          <Skills c={c} />
          {c.recipes.length > 0 && (
            <Panel title="Рецепти" count={c.recipes.length}><ul className="things">{c.recipes.map((r) =>
              <ThingRow key={r.recipe} thing={r} more={<small>крафт {r.craft_level}</small>} />)}</ul></Panel>)}
        </div>
        <div>
          <Where c={c} />
          {c.now?.party && <PartyOf c={c} />}
          {c.now && <Stats c={c} />}
          {c.player && <Player c={c} />}
          <Clan c={c} />
          <About c={c} />
          <People c={c} />
          {c.history.length > 0 && <Panel title="Історія"><ul className="plainlist">{c.history.map((h, i) =>
            <li key={i}><span>{milestone(h)}</span><small>{when(h.at)}</small></li>)}</ul></Panel>}
        </div>
      </div>
    </main>
  );
}

function Pairs({ rows }: { rows: [string, ReactNode][] }) {
  return <dl>{rows.filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false)
    .map(([k, v]) => <div key={k} className="pair"><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

function Head({ c }: { c: Card }) {
  const a = c.about;
  return (
    <header className="hero">
      <div>
        <h1>{c.clan && <Crest server={c.server} number={c.clan.crest} />}{c.name}{c.title && <small>{c.title}</small>}</h1>
        <p>{c.level} рівень, {c.class}, {a.race}, {a.female ? "жінка" : "чоловік"}</p>
        <p className="badges">
          <Badge kind={c.group}>{c.agent ? `Агент ${c.agent}` : GROUPS[c.group]}</Badge>
          <Badge kind={c.online ? (c.dead ? "bad" : "good") : ""}>{state(c)}</Badge>
          {c.store && !c.offline_shop && <Badge>{STORES[c.store]}</Badge>}
          {c.party && <Badge>У паті</Badge>}
          {c.clan?.leader && <Badge>Лідер клану</Badge>}
          {a.noble && <Badge kind="gold">Noblesse</Badge>}{a.hero && <Badge kind="gold">Герой</Badge>}
          {c.karma > 0 && <Badge kind="bad">Карма {num(c.karma)}</Badge>}{c.state.pvp_flag && <Badge kind="bad">PvP</Badge>}
          {a.gm && <Badge kind="gold">GM</Badge>}{a.banned && <Badge kind="bad">Заблокований</Badge>}
          {a.deleted_at && <Badge kind="bad">Видаляється {when(a.deleted_at)}</Badge>}
        </p>
      </div>
      <div className="bars">
        <Bar kind="cp" value={c.state.cp} /><Bar kind="hp" value={c.hp} /><Bar kind="mp" value={c.mp} />
        {a.exp_share != null && <Bar kind="exp" value={[a.exp_share, 100]} label={`Досвід ${num(a.exp_share)} %`} />}
      </div>
    </header>
  );
}

function Gear({ c }: { c: Card }) {
  const twoHands = c.worn.rhand && !c.worn.lhand;
  return (
    <Panel title="Спорядження" tools={c.set && <Badge kind="gold">Повний сет</Badge>}>
      <ul className="doll">{DOLL.filter((s) => c.worn[s] || ALWAYS.has(s)).map((slot) => {
        const t = c.worn[slot];
        return (
          <li key={slot} className={t ? "" : "free"} title={t ? `id ${t.item}, предмет ${t.object}` : ""}>
            <Icon name={t?.icon} size={40} />
            <span className="what"><small>{SLOTS[slot]}</small>
              <b>{t ? thingName(t) : slot === "lhand" && twoHands ? "вільна" : "порожньо"}{t?.grade && t.grade !== "NONE" && <em className="grade">{t.grade}</em>}</b>
              {t?.augment != null && <small>аугментована</small>}{t?.mana != null && <small>тіньова, {num(t.mana)} хв</small>}</span>
          </li>);
      })}</ul>
    </Panel>
  );
}

function Bag({ title, things, first }: { title: string; things: Thing[]; first?: ReactNode }) {
  const [text, setText] = useState("");
  const shown = things.filter((t) => t.name.toLowerCase().includes(text.trim().toLowerCase()) || String(t.item) === text.trim());
  return (
    <Panel title={title} count={things.length} tools={things.length > 12 &&
      <input type="search" placeholder="Знайти річ" aria-label={`Знайти: ${title}`} value={text} onChange={(e) => setText(e.target.value)} />}>
      <ul className="things">{!text && first}{shown.map((t) => <ThingRow key={t.object} thing={t} />)}</ul>
      {!shown.length && !first && <p className="empty">Нічого немає.</p>}
    </Panel>
  );
}

function Quests({ c }: { c: Card }) {
  const { active, done } = c.quests;
  return (
    <>
      {active.map((q) => (
        <article key={q.quest} className="quest">
          <h3>{q.name}<small>{q.steps ? `крок ${q.step} з ${q.steps}` : `крок ${q.step}`}</small></h3>
          {q.title && <b>{q.title}</b>}
          {q.text && <p>{q.text}</p>}
          {q.needs.length > 0 && <ul className="things">{q.needs.map((n) =>
            <ThingRow key={n.item} thing={n} more={<small>{num(n.have)}{n.need > 0 && ` з ${num(n.need)}`}</small>} />)}</ul>}
        </article>))}
      {!active.length && <p className="empty">Активних квестів немає.</p>}
      {done.length > 0 && <details><summary>Виконані квести: {done.length}</summary><ul className="names">{done.map((q) => <li key={q.quest}>{q.name}</li>)}</ul></details>}
    </>
  );
}

function Skills({ c }: { c: Card }) {
  const list = (passive: boolean) => c.skills.filter((s) => !!s.passive === passive);
  if (!c.skills.length) return null;
  return (
    <Panel title="Скіли" count={c.skills.length}>
      {[false, true].map((passive) => list(passive).length > 0 && (
        <div key={String(passive)}><h3>{passive ? "Пасивні" : "Активні"}</h3>
          <ul className="things">{list(passive).map((s) => (
            <li key={s.skill} className="thing" title={`id ${s.skill}`}><Icon name={s.icon} /><span className="what"><b>{s.name || `Скіл ${s.skill}`}</b>
              <small>рівень {s.level}{s.level <= (s.levels ?? 0) && ` з ${s.levels}`}</small></span></li>))}</ul></div>))}
    </Panel>
  );
}

function Store({ c }: { c: Card }) {
  const s = c.store_goods!;
  return (
    <Panel title={`Крамниця: ${(STORES[s.kind] ?? s.kind).toLowerCase()}`} count={s.goods.length}>
      {s.title && <p className="sign">«{s.title}»</p>}
      <ul className="things">{s.goods.map((g, i) => <ThingRow key={i} thing={g} more={<small>{g.count > 1 && `${num(g.count)} шт. по `}{num(g.price)} адени</small>} />)}</ul>
      {s.since && <small>відкрита {ago(s.since)}</small>}
    </Panel>
  );
}

function Where({ c }: { c: Card }) {
  return (
    <Panel title="Де зараз">
      <p className="big">{place(c.place)}</p>
      <Pairs rows={[
        ["Координати", `${c.x}, ${c.y}, ${c.z}`], ["Найближче місто", c.place?.town], ["Мирна зона", c.place?.peace ? "так" : "ні"],
        ["Паті", c.live ? (c.party ? "так" : "ні") : "невідомо: лише з живих даних"],
        ["Ціль", c.now?.target?.name],
        ["Торгує", c.store ? STORES[c.store]?.toLowerCase() : "ні"],
        ["Дані", c.live ? "наживо" : c.online ? "з бази, можуть відставати на 15 хвилин і більше" : `останній вхід ${when(c.last)}`],
      ]} />
    </Panel>
  );
}

function Effects({ c }: { c: Card }) {
  const list = c.now!.effects;
  return (
    <Panel title="Ефекти" count={list.length}>
      <ul className="things">{list.map((e) => (
        <li key={`${e.kind}${e.skill}`} className="thing" title={`id ${e.skill}, рівень ${e.level}`}><Icon name={e.icon} />
          <span className="what"><b>{e.name}</b><small>{EFFECTS[e.kind]}{e.left != null && `, ще ${span(e.left)}`}</small></span></li>))}</ul>
      {!list.length && <p className="empty">Жодного.</p>}
    </Panel>
  );
}

function PartyOf({ c }: { c: Card }) {
  const p = c.now!.party!;
  return (
    <Panel title="Паті" count={p.members.length}>
      <ul className="party">{p.members.map((m) => (
        <li key={m.id}><span>{m.id === c.id ? <b>{m.name}</b> : <Go to={`/character/${c.server}/${m.id}`}>{m.name}</Go>}
          <small> {m.level}, {m.class}{m.id === p.leader && ", лідер"}{m.dead && ", мертвий"}</small></span><Bar kind="hp" value={[m.hp, m.maxHp]} /></li>))}</ul>
      <small>Здобич: {LOOT[p.loot] ?? p.loot}{p.channel && "; у командному каналі"}</small>
    </Panel>
  );
}

function Stats({ c }: { c: Card }) {
  const n = c.now!, s = n.stats;
  return (
    <Panel title="Характеристики">
      <Pairs rows={[
        ...Object.entries(STATS).map(([k, name]): [string, ReactNode] => [name, s[k] != null && num(s[k])]),
        ["Базові", ["str", "dex", "con", "int", "wit", "men"].map((k) => `${k.toUpperCase()} ${s[k]}`).join(" ")],
        ["Вага", n.maxLoad > 0 && `${num(Math.round((n.load / n.maxLoad) * 100))} %`], ["Місць у сумці", num(n.slots)], ["Заряди", n.charges || null],
      ]} />
    </Panel>
  );
}

function Traits({ of, words }: { of?: Record<string, number>; words: Record<string, string> }) {
  return <ul className="traits">{Object.entries(of ?? {}).map(([k, v]) =>
    <li key={k}><span>{words[k] ?? k}</span><i><b style={{ width: `${Math.round(v * 100)}%` }} /></i><small>{Math.round(v * 100)}</small></li>)}</ul>;
}

function Player({ c }: { c: Card }) {
  const p = c.player!, s = p.session;
  return (
    <Panel title={`Агент ${p.agent}`}>
      <p className="big">{p.runs ? doing(p.step) || "У грі" : "Не запущений"}</p>
      <Pairs rows={[
        ["Місце полювання", p.area], ["Персонаж", p.main ? "основний" : `помічник: ${p.kind}`], ["Режим", p.mode], ["Причина", p.why], ["Останній результат", p.result],
        ["Сесія", s && (s.end ? `закінчилась ${ago(s.to)}` : `триває ${span(Date.now() / 1000 - s.from)}`)],
        ["За сесію", s && s.level_from != null && s.level_to != null && `${s.level_from} → ${s.level_to} рівень`],
        ["Адена за сесію", s && s.adena_from != null && s.adena_to != null && num(s.adena_to - s.adena_from)],
        ["Смертей", num(p.deaths)], ["Оновлено", ago(p.seen)],
        ["Інші персонажі", p.others.length > 0 && p.others.map((o) => `${o.name ?? "ще без імені"}${o.level ? ` (${o.level}, ${o.class})` : ""}`).join(", ")],
      ]} />
      <details><summary>Характер і мотиви</summary><h3>Риси</h3><Traits of={p.traits} words={TRAITS} /><h3>Мотиви</h3><Traits of={p.motives} words={MOTIVES} /></details>
    </Panel>
  );
}

function Clan({ c }: { c: Card }) {
  const k = c.clan;
  if (!k) return <Panel title="Клан"><p className="empty">Не в клані.</p></Panel>;
  return (
    <Panel title="Клан">
      <p className="big"><Go to={`/online?server=${c.server}&clan=${k.id}`} className="clan"><Crest server={c.server} number={k.crest} />{k.name}</Go></p>
      <Pairs rows={[
        ["Статус", k.leader ? "лідер" : k.leads ? `командир: ${k.leads}` : "учасник"], ["Звання", k.rank], ["Підрозділ", k.unit_name && k.unit !== k.unit_name ? `${k.unit} «${k.unit_name}»` : k.unit],
        ["Ранг прав", k.grade || null], ["Рівень клану", k.level], ["Репутація", num(k.reputation)], ["Учасників", num(k.members)],
        ["Альянс", k.ally?.name], ["Наставник", k.sponsor], ["Учень", k.apprentice],
      ]} />
    </Panel>
  );
}

function About({ c }: { c: Card }) {
  const a = c.about, n = c.noble;
  return (
    <Panel title="Відомості">
      <Pairs rows={[
        ["ID", c.id], ["Акаунт", a.account], ["Базовий клас", a.base_class !== c.class && a.base_class], ["Зміна класу", a.tier ? `${a.tier}-а` : "ще не було"],
        ["Сабкласи", c.subclasses.map((s) => `${s.class} ${s.level}`).join(", ")], ["Досвід", num(a.exp)], ["SP", num(a.sp)],
        ["PvP / PK", `${num(a.pvp)} / ${num(a.pk)}`], ["Рекомендації", `${a.recommended}, може дати ще ${a.recommends_left}`],
        ["Штраф смерті", a.death_penalty || null], ["Очки рейдів", c.raid_points ? num(c.raid_points) : null],
        ["Тату", c.dyes.map((d) => Object.entries(d.stats).map(([k, v]) => `${k.toUpperCase()} ${v > 0 ? "+" : ""}${v}`).join(" ")).join("; ")],
        ["Seven Signs", c.signs?.cabal && `${CABALS[c.signs.cabal] ?? c.signs.cabal}, ${SEALS[c.signs.seal] ?? c.signs.seal}`],
        ["Олімпіада", n && `${num(n.olympiad_points)} ${plural(n.olympiad_points, "очко", "очки", "очок")}, перемог ${n.competitions_won} з ${n.competitions_done}`],
        ["Пети", c.pets.map((p) => `${p.name || p.item.name}, ${p.level} рівень`).join("; ")],
        ["У грі", `${num(a.hours)} год`], ["Створений", a.made],
      ]} />
    </Panel>
  );
}

function People({ c }: { c: Card }) {
  if (!c.friends.length && !c.blocked.length) return null;
  return (
    <Panel title="Друзі" count={c.friends.length}>
      <ul className="names">{c.friends.map((f) => <li key={f.id}><Go to={`/character/${c.server}/${f.id}`}>{f.name}</Go>{f.online && <small> у грі</small>}</li>)}</ul>
      {c.blocked.length > 0 && <details><summary>У чорному списку: {c.blocked.length}</summary><ul className="names">{c.blocked.map((f) => <li key={f.id}>{f.name}</li>)}</ul></details>}
    </Panel>
  );
}
