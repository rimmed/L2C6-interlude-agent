import { type Clan as Page, type ClanRow, usePoll, useWorld } from "../api";
import { Badge, Crest, Note, Pairs, Panel, Person, Table, ThingRow } from "../parts";
import { Go } from "../router";
import { ago, doing, num, place, plural, STORES, when } from "../words";

export function ClanName({ server, clan }: { server: string; clan: { id: number; name: string; crest: number } }) {
  return <Go to={`/clan/${server}/${clan.id}`} className="clan"><Crest server={server} number={clan.crest} />{clan.name}</Go>;
}

export function Clans() {
  const server = useWorld();
  const { data, error } = usePoll<ClanRow[]>(server && `/api/clans/${server}`, 30);
  return (
    <main>
      {error && <Note kind="bad">{error.message}{data && ". Показую останнє відоме."}</Note>}
      {!data || !server ? !error && <Note>Завантажую…</Note> : (
        <>
          <p className="summary">{num(data.length)} {plural(data.length, "клан", "клани", "кланів")}, у них {num(data.reduce((n, c) => n + c.members, 0))} персонажів.</p>
          <Table rows={data} id={(c) => c.id} empty="Кланів ще немає." columns={[
            { name: "Клан", sort: (c) => c.name.toLowerCase(), show: (c) => <b><ClanName server={server} clan={c} /></b> },
            { name: "Рівень", n: true, sort: (c) => c.level, show: (c) => c.level },
            { name: "Репутація", n: true, sort: (c) => c.reputation, show: (c) => num(c.reputation) },
            { name: "Лідер", sort: (c) => c.leader.name.toLowerCase(), show: (c) => <Go to={`/character/${server}/${c.leader.id}`}>{c.leader.name}</Go> },
            { name: "Учасників", n: true, sort: (c) => c.members, show: (c) => num(c.members) },
            { name: "У грі", n: true, sort: (c) => c.online, show: (c) => <>{num(c.online)}{c.agents > 0 && <small>, агентів {c.agents}</small>}</> },
            { name: "Середній рівень", n: true, sort: (c) => c.average ?? 0, show: (c) => num(c.average) },
            { name: "Альянс", sort: (c) => c.ally ?? "", show: (c) => c.ally },
            { name: "Володіє", sort: (c) => c.castle ?? c.hall ?? "", show: (c) => [c.castle && `замок ${c.castle}`, c.hall].filter(Boolean).join(", ") },
            { name: "Війна", sort: (c) => Number(c.war), show: (c) => c.war && <Badge kind="bad">воює</Badge> },
          ]} />
        </>
      )}
    </main>
  );
}

export function Clan({ server, id }: { server: string; id: string }) {
  const { data: c, error } = usePoll<Page>(`/api/clans/${server}/${id}`, 15);
  if (!c) return <main><Note kind={error ? "bad" : ""}>{error ? error.status === 404 ? "Такого клану немає." : error.message : "Завантажую…"}</Note></main>;
  const all = c.units.flatMap((u) => u.members), online = all.filter((m) => m.online && !m.offline_shop).length;
  return (
    <main>
      {error && <Note kind="bad">{error.message}. Показую останнє відоме.</Note>}
      <section className="hero">
        <div>
          <h1><Crest server={server} number={c.crest} />{c.name}<small>клан {c.level} рівня</small></h1>
          <p className="badges">
            {c.ally && <Badge>{c.ally.leads ? "Веде альянс" : "Альянс"} {c.ally.name}</Badge>}{c.castle && <Badge kind="gold">Замок {c.castle}</Badge>}
            {c.hall && <Badge kind="gold">{c.hall.name}</Badge>}{c.wars.length > 0 && <Badge kind="bad">Воює</Badge>}
          </p>
        </div>
        <p className="links"><Go to={`/online?server=${server}&clan=${c.id}`}>У списку онлайн</Go><Go to={`/map?server=${server}&clan=${c.id}`}>На карті</Go></p>
      </section>
      <div className="columns">
        <div>
          {c.units.map((u) => (
            <Panel key={u.unit} title={u.name && u.name !== u.unit ? `${u.unit}: ${u.name}` : u.unit} count={u.members.length}>
              {u.members.length ? <Table rows={u.members} id={(m) => m.id} columns={[
                { name: "Ім'я", sort: (m) => m.name.toLowerCase(), show: (m) => <><Person r={m} server={server} />{m.leader && <> <Badge kind="gold">лідер</Badge></>}{m.leads && <small className="title">веде: {m.leads}</small>}</> },
                { name: "Рівень", n: true, sort: (m) => m.level ?? 0, show: (m) => m.level },
                { name: "Клас", sort: (m) => m.class, show: (m) => m.class },
                { name: "Звання", sort: (m) => m.rank, show: (m) => m.rank },
                { name: "Де", sort: (m) => (m.online ? m.place?.name ?? "" : "~"), show: (m) => (m.online ? place(m.place) : <small>не в грі{m.last && `, ${ago(m.last)}`}</small>) },
                { name: "Що робить", show: (m) => (m.online ? m.store ? STORES[m.store] : doing(m.step) : "") },
              ]} /> : <p className="empty">Поки що нікого.</p>}
            </Panel>))}
          {c.warehouse.length > 0 && <Panel title="Склад клану" count={c.warehouse.length}><ul className="things">{c.warehouse.map((t) => <ThingRow key={t.object} thing={t} />)}</ul></Panel>}
        </div>
        <div>
          <Panel title="Про клан">
            <Pairs rows={[["Репутація", num(c.reputation)], ["Учасників", num(all.length)], ["У грі", num(online)], ["Замок", c.castle],
              ["Резиденція", c.hall && `${c.hall.name}, ${c.hall.town}`], ["Оплачена до", c.hall?.paid && when(c.hall.paid)], ["Альянс", c.ally?.name]]} />
            {c.ally && c.ally.clans.length > 0 && <><h3>Союзні клани</h3><ul className="names">{c.ally.clans.map((a) => <li key={a.id}><ClanName server={server} clan={a} /></li>)}</ul></>}
          </Panel>
          {c.wars.length > 0 && <Panel title="Війни" count={c.wars.length}><ul className="plainlist">{c.wars.map((w) => (
            <li key={w.id}><ClanName server={server} clan={w} /><small>{w.ours && w.theirs ? "взаємна" : w.ours ? "оголосили ми" : "оголосили нам"}</small></li>))}</ul></Panel>}
          {c.skills.length > 0 && <Panel title="Скіли клану" count={c.skills.length}><ul className="things">{c.skills.map((s) => (
            <ThingRow key={s.skill} thing={{ ...s, item: 0 }} more={<small>рівень {s.level}</small>} />))}</ul></Panel>}
          {c.history.length > 0 && <Panel title="Агенти приходять і йдуть"><ul className="feed">{c.history.map((h, i) => (
            <li key={i}><time>{when(h.at)}</time><span>{h.name}: {h.kind === "clan_joined" ? "вступ" : "вихід"}</span></li>))}</ul></Panel>}
        </div>
      </div>
    </main>
  );
}
