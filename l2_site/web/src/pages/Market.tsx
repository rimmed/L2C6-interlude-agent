import { useEffect, useState } from "react";
import { type Item as Page, type Market as Answer, type Offer, usePoll, useWorld } from "../api";
import { Icon, Note, Pairs, Panel, Person, Table, thingName } from "../parts";
import { Price } from "../Price";
import { go, Go, useAddress } from "../router";
import { ago, num, place, plural, STORES, when } from "../words";
import { ClanName } from "./Clans";

const COLUMNS = [["thing", "Що"], ["price", "Ціна"], ["count", "Кількість"], ["who", "Хто"], ["place", "Де"]] as const;
const KINDS: Record<string, string> = { sell: "Продають", buy: "Купують", craft: "Крафтять", buffs: "Бафають" };

export function Market() {
  const query = useAddress().searchParams, server = useWorld();
  const order = query.get("order") ?? "thing", down = query.get("down") === "true";
  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(location.search);
    if (!("page" in changes)) next.delete("page");
    for (const [k, v] of Object.entries(changes)) v ? next.set(k, v) : next.delete(k);
    go(`/market?${next}`, true);
  };
  const [text, setText] = useState(query.get("q") ?? "");
  useEffect(() => {
    if (text === (query.get("q") ?? "")) return;
    const timer = window.setTimeout(() => set({ q: text }), 300);
    return () => window.clearTimeout(timer);
  });
  const asked = new URLSearchParams(query);
  asked.delete("server");
  const { data, error } = usePoll<Answer>(server && `/api/market/${server}?${asked}`, 15);
  return (
    <main>
      <div className="filters">
        <input type="search" placeholder="Річ, її номер, власник, вивіска" value={text} onChange={(e) => setText(e.target.value)} />
        <select aria-label="Що роблять" value={query.get("kind") ?? ""} onChange={(e) => set({ kind: e.target.value })}>
          <option value="">Продають, купують, крафтять</option>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        <select aria-label="Місто поруч" value={query.get("town") ?? ""} onChange={(e) => set({ town: e.target.value })}>
          <option value="">Усі міста</option>{data?.towns.map((t) => <option key={t}>{t}</option>)}</select>
      </div>
      {error && <Note kind="bad">{error.message}{data && ". Показую останнє відоме."}</Note>}
      {!data ? !error && <Note>Завантажую…</Note> : (
        <>
          <p className="summary">{num(data.total)} {plural(data.total, "пропозиція", "пропозиції", "пропозицій")}{data.total !== data.all && ` з ${num(data.all)}`}, відкритих крамниць {num(data.stores)}.
            {data.silent > 0 && ` Вміст ще ${num(data.silent)} ${plural(data.silent, "крамниці", "крамниць", "крамниць")} зараз невідомий.`}</p>
          <div className="scroll">
            <table>
              <thead><tr><th>Торг</th>{COLUMNS.map(([key, name]) => (
                <th key={key} className={key === "price" || key === "count" ? "n" : ""} aria-sort={order === key ? (down ? "descending" : "ascending") : undefined}>
                  <button type="button" onClick={() => set({ order: key, down: String(order === key && !down) })}>{name}{order === key && (down ? " ↓" : " ↑")}</button></th>))}</tr></thead>
              <tbody>{data.rows.map((o, i) => (
                <tr key={`${o.who.id}-${i}`}>
                  <td>{STORES[o.kind]}</td><td><Good o={o} /></td><td className="n">{num(o.price)}</td><td className="n">{o.kind === "craft" || o.kind === "buffs" ? "" : num(o.count)}</td>
                  <td><Person r={o.who} server={server!} />{o.title && <small className="title">{o.title}</small>}</td>
                  <td>{place(o.place)}{o.since && <small className="title">стоїть {ago(o.since).replace(" тому", "")}</small>}</td>
                </tr>))}</tbody>
            </table>
          </div>
          {!data.rows.length && <p className="empty">{data.all ? "Такого ніхто не пропонує." : "Відкритих крамниць немає."}</p>}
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

function Good({ o }: { o: Offer }) {
  const name = <><Icon name={o.icon} size={24} />{thingName(o as never)}{o.grade && o.grade !== "NONE" && <em className="grade">{o.grade}</em>}</>;
  return o.item ? <Go to={`/item/${o.item}`} className="goods">{name}</Go> : <span className="goods">{name}</span>;
}

function Offers({ title, rows, server }: { title: string; rows: Offer[]; server: string }) {
  return (
    <Panel title={title} count={rows.length}>
      {rows.length ? <Table rows={rows} id={(o) => `${o.who.id}-${o.enchant}-${o.price}-${o.count}`} columns={[
        { name: "Ціна", n: true, sort: (o) => o.price, show: (o) => num(o.price) },
        { name: "Кількість", n: true, sort: (o) => o.count, show: (o) => <>{num(o.count)}{o.enchant > 0 && <small>, +{o.enchant}</small>}</> },
        { name: "Хто", sort: (o) => o.who.name.toLowerCase(), show: (o) => <Person r={o.who} server={server} /> },
        { name: "Де", sort: (o) => o.place?.name ?? "", show: (o) => place(o.place) },
      ]} /> : <p className="empty">Зараз ніхто.</p>}
    </Panel>
  );
}

export function Item({ id }: { id: string }) {
  const server = useWorld();
  const { data: t, error } = usePoll<Page>(server && `/api/items/${server}/${id}`, 30);
  if (!t || !server) return <main><Note kind={error ? "bad" : ""}>{error ? error.status === 404 ? "Такої речі немає." : error.message : "Завантажую…"}</Note></main>;
  const npc = t.npc ?? {};
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      <section className="hero"><h1 className="goods"><Icon name={t.icon} />{t.name}{t.grade && t.grade !== "NONE" && <em className="grade">{t.grade}</em>}<small>номер {t.item}</small></h1></section>
      <div className="columns">
        <div>
          <Panel title="Ціни в угодах агентів за два тижні" count={t.deals.length}>
            {t.deals.length ? <>
              <Price deals={t.deals} />
              <h3>По днях, за штуку</h3>
              <div className="scroll small"><table><thead><tr><th>День</th><th className="n">Угод</th><th className="n">Штук</th><th className="n">Найнижча</th><th className="n">Середина</th><th className="n">Найвища</th></tr></thead>
                <tbody>{t.days.map((d) => <tr key={d.day}><td>{when(d.day).replace(/,? \d\d:\d\d$/, "")}</td><td className="n">{num(d.deals)}</td><td className="n">{num(d.count)}</td><td className="n">{num(d.low)}</td>
                  <td className="n">{num(d.middle)}</td><td className="n">{num(d.high)}</td></tr>)}</tbody></table></div>
            </> : <p className="empty">Агенти цим ще не торгували.</p>}
          </Panel>
          <Offers title="Продають" rows={t.sell} server={server} />
          <Offers title="Купують" rows={t.buy} server={server} />
          {t.craft.length > 0 && <Offers title="Крафтять" rows={t.craft} server={server} />}
        </div>
        <div>
          <Panel title="Про річ">
            <Pairs rows={[["Усього на сервері", num(t.amount)], ["Власників", num(t.holders)], ["Вага", t.weight && num(t.weight)],
              ["Куплено в NPC за два тижні", npc.bought && `${num(npc.bought.count)} за ${num(npc.bought.adena)}`], ["Продано NPC за два тижні", npc.sold && `${num(npc.sold.count)} за ${num(npc.sold.adena)}`]]} />
          </Panel>
          <Panel title="У кого найбільше" count={t.owners.length}>
            <ul className="plainlist">{t.owners.map((o, i) => <li key={i}><span>{o.who ? <Person r={o.who} server={server} /> : o.clan && <>склад клану <ClanName server={server} clan={o.clan} /></>}</span>
              <small>{num(o.count)}{o.enchant > 0 && `, до +${o.enchant}`}</small></li>)}</ul>
            {!t.owners.length && <p className="empty">Ні в кого.</p>}
          </Panel>
        </div>
      </div>
    </main>
  );
}
