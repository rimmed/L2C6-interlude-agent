import { type Boss, type Realm as World, usePoll, useWorld } from "../api";
import { Badge, Icon, Note, Pairs, Panel, Table } from "../parts";
import { Go, go, useAddress } from "../router";
import { CABALS, num, place, plural, SEALS, span, when } from "../words";
import { ClanName } from "./Clans";

const PARTS: [string, string][] = [["", "Рейд-боси"], ["signs", "Seven Signs"], ["land", "Замки й резиденції"], ["olympiad", "Олімпіада"]];
const STATES: Record<Boss["state"], [string, string]> = { alive: ["good", "живий"], waits: ["gold", "чекає на гравців"], fights: ["bad", "б'ється"], dead: ["", "мертвий"] };
const PERIODS = ["Підготовка до змагання", "Змагання", "Підбиття підсумків", "Дія печаток"];
const FESTIVALS = ["до 31 рівня", "до 42 рівня", "до 53 рівня", "до 64 рівня", "без обмеження"];
const SIDES: Record<string, string> = { owner: "власник", defender: "захист", attacker: "атака", waiting: "проситься в захист" };
const inTime = (at: number) => `через ${span(at - Date.now() / 1000)}`;

export function Realm() {
  const part = useAddress().searchParams.get("part") ?? "", server = useWorld();
  const { data, error } = usePoll<World>(server && `/api/realm/${server}`, 30);
  const Part = { "": Bosses, signs: Signs, land: Land, olympiad: Olympiad }[part] ?? Bosses;
  return (
    <main>
      <nav className="chips">{PARTS.map(([k, name]) => <button key={k} type="button" aria-pressed={part === k} onClick={() => go(k ? `/world?part=${k}` : "/world", true)}>{name}</button>)}</nav>
      {error && <Note kind="bad">{error.message}{data && ". Показую останнє відоме."}</Note>}
      {data && server ? <Part w={data} server={server} /> : !error && <Note>Завантажую…</Note>}
    </main>
  );
}

type Of = { w: World; server: string };

function Bosses({ w, server }: Of) {
  const dead = w.bosses.filter((b) => b.state === "dead").length;
  return (
    <>
      {w.cursed.length > 0 && <Panel title="Прокляті мечі" count={w.cursed.length}><ul className="plainlist">{w.cursed.map((c) => (
        <li key={c.item}><span className="goods"><Icon name={c.icon} size={24} />{c.name}</span><span>{c.who ? <>у <Go to={`/character/${server}/${c.who.id}`}>{c.who.name}</Go>, вбивств {num(c.kills)}</> : "ні в кого"}
          {c.until && <small>, зникне {when(c.until)}</small>}</span></li>))}</ul></Panel>}
      <p className="summary">{num(w.bosses.length)} {plural(w.bosses.length, "бос", "боси", "босів")}, живих {num(w.bosses.length - dead)}, мертвих {num(dead)}.</p>
      <Table rows={w.bosses} id={(b) => b.id} columns={[
        { name: "Бос", sort: (b) => b.name, show: (b) => <><b>{b.name}</b>{b.grand && <> <Badge kind="gold">епічний</Badge></>}</> },
        { name: "Рівень", n: true, sort: (b) => b.level ?? 0, show: (b) => b.level },
        { name: "Стан", sort: (b) => (b.back ? b.back : b.state === "dead" ? 1e12 : 0), show: (b) => <><Badge kind={STATES[b.state][0]}>{STATES[b.state][1]}</Badge>
          {b.back && <small title={when(b.back)}> {b.back > Date.now() / 1000 ? `повернеться ${inTime(b.back)}` : "має ось-ось повернутися"}</small>}</> },
        { name: "Де", sort: (b) => b.place?.name ?? "", show: (b) => b.place && <Go to={`/online?near=${b.x},${b.y},4000&place=${encodeURIComponent(b.name)}`} title="Хто поруч">{place(b.place)}</Go> },
        { name: "Остання перемога агентів", sort: (b) => -(b.won?.at ?? 0), show: (b) => b.won && <><span>{when(b.won.at)}</span><small className="title">{b.won.who.slice(0, 9).join(", ")}</small></> },
      ]} />
    </>
  );
}

function Signs({ w }: Of) {
  const s = w.signs;
  if (!s) return <Note>Про Seven Signs нічого не записано.</Note>;
  return (
    <>
      <p className="summary">{PERIODS[s.period]}, цикл {num(s.cycle)}.{s.winner && ` Минулого разу перемогли: ${CABALS[s.winner]}.`}{(s.period === 1 || s.period === 3) && " Наступна зміна в понеділок о 18:00 за часом сервера."}</p>
      <div className="cards">{(["dawn", "dusk"] as const).map((c) => (
        <Panel key={c} title={CABALS[c]!}><p className="big">{num(s.sides[c].score)} {plural(s.sides[c].score, "бал", "бали", "балів")}</p>
          <Pairs rows={[["Учасників", num(s.sides[c].people)], ["Внесок камінням", num(s.sides[c].stones)], ["Фестиваль", num(s.sides[c].festival)]]} /></Panel>))}</div>
      <Table rows={s.seals} id={(r) => r.seal} columns={[
        { name: "Печатка", show: (r) => <b>{SEALS[r.seal]}</b> }, { name: "Належить", show: (r) => (r.owner ? CABALS[r.owner] : "нікому") },
        { name: "Обрали зі Світанку", n: true, show: (r) => num(r.dawn.people) }, { name: "Обрали із Сутінків", n: true, show: (r) => num(r.dusk.people) },
      ]} />
      <Panel title="Фестиваль темряви" count={s.festivals.length}>
        {s.festivals.length ? <ul className="plainlist">{s.festivals.map((f) => <li key={`${f.festival}${f.cabal}`}><span>{CABALS[f.cabal]}, {FESTIVALS[f.festival]}: {f.members.join(", ")}</span><b>{num(f.score)}</b></li>)}</ul>
          : <p className="empty">У цьому циклі ще ніхто не пройшов.</p>}
      </Panel>
    </>
  );
}

function Land({ w, server }: Of) {
  return (
    <>
      <div className="cards">{w.castles.map((c) => (
        <Panel key={c.id} title={c.name}>
          <p className="big">{c.owner ? <ClanName server={server} clan={c.owner} /> : <span className="soft">нічий</span>}</p>
          <Pairs rows={[["Податок", `${c.tax} %`], ["Скарбниця", num(c.treasury)], ["Облога", c.siege && when(c.siege)]]} />
          {c.clans.length > 0 && <><h3>Записані на облогу</h3><ul className="plainlist">{c.clans.map((k) => <li key={k.id}><ClanName server={server} clan={k} /><small>{SIDES[k.side]}</small></li>)}</ul></>}
        </Panel>))}</div>
      <Table rows={w.halls} id={(h) => h.id} columns={[
        { name: "Резиденція", sort: (h) => h.name, show: (h) => <b>{h.name}</b> }, { name: "Місто", sort: (h) => h.town, show: (h) => h.town },
        { name: "Власник", sort: (h) => h.owner?.name ?? "~", show: (h) => (h.owner ? <ClanName server={server} clan={h.owner} /> : <small>вільна</small>) },
        { name: "Оренда", n: true, sort: (h) => h.lease, show: (h) => num(h.lease) },
        { name: "Аукціон", sort: (h) => -(h.auction?.bids ?? -1), show: (h) => h.auction && <>{h.auction.bids ? `ставок ${num(h.auction.bids)}, найбільша ${num(h.auction.best)}` : `від ${num(h.auction.start)}`}
          {h.auction.until && <small className="title">до {when(h.auction.until)}</small>}</> },
      ]} />
    </>
  );
}

function Olympiad({ w, server }: Of) {
  const o = w.olympiad, link = (p: { id: number; name: string }) => <Go to={`/character/${server}/${p.id}`}>{p.name}</Go>;
  return (
    <>
      <p className="summary">{o.cycle ? `Цикл ${num(o.cycle)}, ${o.validation ? "боїв немає, діють підсумки" : "йдуть змагання"}${o.until ? ` до ${when(o.until)}` : ""}.` : "Олімпіада ще не починалась."}</p>
      <div className="columns">
        <div><Panel title="Благородні за балами" count={o.nobles.length}>{o.nobles.length ? <Table rows={o.nobles} id={(n) => n.id} columns={[
          { name: "Ім'я", sort: (n) => n.name.toLowerCase(), show: link }, { name: "Клас", sort: (n) => n.class, show: (n) => n.class }, { name: "Бали", n: true, sort: (n) => n.points, show: (n) => num(n.points) },
          { name: "Боїв", n: true, sort: (n) => n.done, show: (n) => num(n.done) }, { name: "Перемог", n: true, sort: (n) => n.won, show: (n) => num(n.won) }, { name: "Поразок", n: true, sort: (n) => n.lost, show: (n) => num(n.lost) },
        ]} /> : <p className="empty">Благородних ще немає: потрібні друга професія і підклас.</p>}</Panel></div>
        <div>
          <Panel title="Герої" count={o.heroes.length}>{o.heroes.length ? <ul className="plainlist">{o.heroes.map((h) => <li key={h.id}>{link(h)}<small>{h.class}{h.times > 1 && `, ${h.times} раз`}</small></li>)}</ul> : <p className="empty">Героїв ще немає.</p>}</Panel>
          <Panel title="Останні бої" count={o.fights.length}>{o.fights.length ? <ul className="feed">{o.fights.map((f, i) => <li key={i}><time>{when(f.at)}</time>
            <span>{f.winner === 1 ? <b>{link(f.one)}</b> : link(f.one)} проти {f.winner === 2 ? <b>{link(f.two)}</b> : link(f.two)}<small>, {f.winner ? "" : "нічия, "}{span(f.seconds)}</small></span></li>)}</ul> : <p className="empty">Боїв ще не було.</p>}</Panel>
        </div>
      </div>
    </>
  );
}
