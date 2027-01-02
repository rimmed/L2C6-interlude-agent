import { lazy, StrictMode, Suspense, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { Note } from "./parts";
import { Agent } from "./pages/Agent";
import { Attention } from "./pages/Attention";
import { Character } from "./pages/Character";
import { Clan, Clans } from "./pages/Clans";
import { Events } from "./pages/Events";
import { Item, Market } from "./pages/Market";
import { Online } from "./pages/Online";
import { Parties } from "./pages/Parties";
import { Quest } from "./pages/Quest";
import { Realm } from "./pages/Realm";
import { Servers } from "./pages/Servers";
import { Go, useAddress } from "./router";
import { Search } from "./Search";
import "./style.css";

const Chart = lazy(() => import("./pages/Map"));

const PAGES = [["/", "Сервери"], ["/online", "Онлайн"], ["/map", "Карта"], ["/clans", "Клани"], ["/parties", "Паті"], ["/market", "Ринок"], ["/world", "Світ"], ["/events", "Події"], ["/attention", "Увага"]] as const;

function App() {
  const { pathname } = useAddress();
  const [, what, server = "", id = ""] = /^\/(character|agent|clan)\/([^/]+)\/(\d+)$/.exec(pathname) ?? [];
  const [, kind, number = ""] = /^\/(item|quest)\/(\d+)$/.exec(pathname) ?? [];
  const One = what && { character: Character, agent: Agent, clan: Clan }[what], Kind = kind && { item: Item, quest: Quest }[kind];
  const Page = { "/": Servers, "/online": Online, "/map": Chart, "/clans": Clans, "/parties": Parties, "/market": Market, "/world": Realm, "/events": Events, "/attention": Attention }[pathname];
  useEffect(() => {
    document.title = `${PAGES.find(([p]) => p === pathname)?.[1] ?? ({ agent: "Агент", character: "Персонаж", clan: "Клан", item: "Річ", quest: "Квест" }[pathname.split("/")[1]!] ?? "Сторінка")} · Aden Alive`;
  }, [pathname]);
  return (
    <>
      <header className="top">
        <Go to="/" className="brand">Aden Alive</Go>
        <nav>{PAGES.map(([to, name]) => <Go key={to} to={to} className={pathname === to ? "on" : ""}>{name}</Go>)}</nav>
        <Search />
      </header>
      {One ? <One key={pathname} server={server} id={id} /> : Kind ? <Kind key={pathname} id={number} />
        : Page ? <Suspense fallback={<main><Note>Завантажую…</Note></main>}><Page /></Suspense> : <main><Note>Такої сторінки немає.</Note></main>}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
