import { type FormEvent, useEffect, useRef, useState } from "react";
import { ask, type Found } from "./api";
import { Crest, Icon } from "./parts";
import { Who } from "./pages/Online";
import { Go, go } from "./router";

/** The line in the head of every page. Enter opens the first one found; "/" puts the cursor here. */
export function Search() {
  const [text, setText] = useState("");
  const [found, setFound] = useState<Found | null>(null);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLFormElement>(null);

  useEffect(() => {
    setFound(null);
    setFailed(false);
    const wanted = text.trim();
    if (wanted.length < 2 && !/^\d+$/.test(wanted)) return;
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      ask<Found>(`/api/search?q=${encodeURIComponent(wanted)}`, abort.signal).then(setFound, () => abort.signal.aborted || setFailed(true));
    }, 250);
    return () => {
      window.clearTimeout(timer);
      abort.abort();
    };
  }, [text]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "/" && !(e.target as HTMLElement).closest("input, select, textarea")) {
        e.preventDefault();
        input.current?.focus();
      } else if (e.key === "Escape") setText("");
    };
    const away = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setText("");
    };
    document.addEventListener("keydown", key);
    document.addEventListener("pointerdown", away);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("pointerdown", away);
    };
  }, []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const first = found?.characters[0];
    if (first) {
      go(`/character/${first.server}/${first.id}`);
      setText("");
    }
  };
  return (
    <form className="search" role="search" ref={box} onSubmit={submit}>
      <input ref={input} type="search" placeholder="Пошук: ім'я, ID, клан, річ, квест, місце" aria-label="Пошук" value={text} onChange={(e) => setText(e.target.value)} />
      {(found || failed) && (
        <div className="found" onClick={(e) => (e.target as HTMLElement).closest("a") && setText("")}>
          {failed && <p className="empty">Пошук не відповідає.</p>}
          {found && ![found.characters, found.clans, found.things, found.quests, found.places].some((l) => l.length) && <p className="empty">Нічого не знайдено.</p>}
          {found?.characters.map((r) => <div key={`${r.server}${r.id}`}><Who r={r} /><small>{r.level}, {r.class}{r.online && ", у грі"}</small></div>)}
          {found?.clans.map((c) => <div key={`c${c.server}${c.id}`}><Go to={`/clan/${c.server}/${c.id}`} className="clan name">
            <Crest server={c.server} number={c.crest} />{c.name}</Go><small>клан {c.level} рівня, учасників {c.members ?? 0}</small></div>)}
          {found?.things.map((t) => <div key={`t${t.item}`}><Go to={`/item/${t.item}`} className="goods name"><Icon name={t.icon} size={20} />{t.name}</Go><small>річ {t.item}</small></div>)}
          {found?.quests.map((q) => <div key={`q${q.quest}`}><Go to={`/quest/${q.quest}`} className="name">{q.name}</Go><small>квест {q.quest}</small></div>)}
          {found?.places.map((p) => <div key={`p${p.name}${p.x}`}><Go to={`/online?near=${p.x},${p.y},${p.far}&place=${encodeURIComponent(p.name)}`} className="name">{p.name}</Go><small>хто там зараз</small></div>)}
        </div>)}
    </form>
  );
}
