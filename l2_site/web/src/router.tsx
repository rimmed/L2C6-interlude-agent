import { type MouseEvent, type ReactNode, useSyncExternalStore } from "react";

const MOVED = "moved";

function listen(tell: () => void) {
  window.addEventListener("popstate", tell);
  window.addEventListener(MOVED, tell);
  return () => {
    window.removeEventListener("popstate", tell);
    window.removeEventListener(MOVED, tell);
  };
}

export function useAddress(): URL {
  return new URL(useSyncExternalStore(listen, () => location.href));
}

export function go(to: string, replace = false) {
  history[replace ? "replaceState" : "pushState"](null, "", to);
  window.dispatchEvent(new Event(MOVED));
  if (!replace) window.scrollTo(0, 0);
}

export function Go({ to, children, className, title }: { to: string; children: ReactNode; className?: string; title?: string }) {
  const click = (e: MouseEvent) => {
    if (e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    go(to);
  };
  return <a href={to} onClick={click} className={className} title={title}>{children}</a>;
}
