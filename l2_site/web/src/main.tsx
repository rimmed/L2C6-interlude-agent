import { lazy, StrictMode, Suspense, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { Note } from "./parts";
import { Agent } from "./pages/Agent";
import { Attention } from "./pages/Attention";
import { Character } from "./pages/Character";
import { Events } from "./pages/Events";
import { Online } from "./pages/Online";
import { Servers } from "./pages/Servers";
import { Go, useAddress } from "./router";
import { Search } from "./Search";
import "./style.css";

const Chart = lazy(() => import("./pages/Map"));

const PAGES = [["/", "Сервери"], ["/online", "Онлайн"], ["/map", "Карта"], ["/events", "Події"], ["/attention", "Увага"]] as const;

function App() {
  const { pathname } = useAddress();
  const character = /^\/character\/([^/]+)\/(\d+)$/.exec(pathname);
  const agent = /^\/agent\/([^/]+)\/(\d+)$/.exec(pathname);
  const Page = { "/": Servers, "/online": Online, "/map": Chart, "/events": Events, "/attention": Attention }[pathname];
  useEffect(() => {
    document.title = `${PAGES.find(([p]) => p === pathname)?.[1] ?? (pathname.startsWith("/agent/") ? "Агент" : "Персонаж")} · Aden Alive`;
  }, [pathname]);
  return (
    <>
      <header className="top">
        <Go to="/" className="brand">Aden Alive</Go>
        <nav>{PAGES.map(([to, name]) => <Go key={to} to={to} className={pathname === to ? "on" : ""}>{name}</Go>)}</nav>
        <Search />
      </header>
      {character ? <Character key={pathname} server={character[1]!} id={character[2]!} />
        : agent ? <Agent key={pathname} server={agent[1]!} id={agent[2]!} /> : Page ? <Suspense fallback={<main><Note>Завантажую…</Note></main>}><Page /></Suspense> : <main><Note>Такої сторінки немає.</Note></main>}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
