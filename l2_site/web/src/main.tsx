import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import { Note } from "./parts";
import { Character } from "./pages/Character";
import { Online } from "./pages/Online";
import { Servers } from "./pages/Servers";
import { Go, useAddress } from "./router";
import { Search } from "./Search";
import "./style.css";

const PAGES = [["/", "Сервери"], ["/online", "Онлайн"]] as const;

function App() {
  const { pathname } = useAddress();
  const character = /^\/character\/([^/]+)\/(\d+)$/.exec(pathname);
  useEffect(() => {
    document.title = `${PAGES.find(([p]) => p === pathname)?.[1] ?? "Персонаж"} · Aden Alive`;
  }, [pathname]);
  return (
    <>
      <header className="top">
        <Go to="/" className="brand">Aden Alive</Go>
        <nav>{PAGES.map(([to, name]) => <Go key={to} to={to} className={pathname === to ? "on" : ""}>{name}</Go>)}</nav>
        <Search />
      </header>
      {character ? <Character key={pathname} server={character[1]!} id={character[2]!} />
        : pathname === "/" ? <Servers /> : pathname === "/online" ? <Online /> : <main><Note>Такої сторінки немає.</Note></main>}
    </>
  );
}

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
