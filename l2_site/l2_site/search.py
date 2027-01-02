"""One line that finds characters, clans, things and quests, by name or by number."""

from __future__ import annotations

from .db import DbAway
from .world import World

LIMIT, FEW, SHORTEST = 20, 6, 2


class Search:
    def __init__(self, worlds: dict[str, World]):
        self.worlds = worlds

    def find(self, text: str, limit: int = LIMIT) -> dict:
        text = text.strip()[:64]
        if len(text) < SHORTEST and not text.isdecimal():
            return {"characters": [], "clans": [], "missing": [], "things": [], "quests": [], "places": []}
        characters, clans, missing = [], [], []
        for w in self.worlds.values():
            try:
                characters += self._characters(w, text, limit)
                low = text.lower()
                clans += [{"server": w.config.id, "id": c["clan_id"], "name": c["clan_name"], "level": c["clan_level"], "crest": c["crest_id"] or 0,
                           "members": c["members"], "ally": c["ally_name"]} for c in w.clans().values()
                          if low in (c["clan_name"] or "").lower() or low in (c["ally_name"] or "").lower() or text == str(c["clan_id"])][:limit]
            except DbAway:
                missing.append(w.config.id)
        return {"characters": characters[:limit], "clans": clans[:limit], "missing": missing, **self._named(text)}

    def _named(self, text: str) -> dict:
        """Kinds of things, quests and places by their name, those that begin with it first. The names are the same on every server."""
        w, low = next(iter(self.worlds.values())), text.lower()

        def best(found: list[tuple[str, dict]]) -> list[dict]:
            return [v for _, v in sorted(found, key=lambda f: (f[0].lower() != low, not f[0].lower().startswith(low), len(f[0]), f[0]))[:FEW]]
        places = [(t[0], {"name": t[0], "x": t[1], "y": t[2], "far": 6000}) for t in w.names.towns]
        places += [(g[0], {"name": g[0], "x": g[1], "y": g[2], "far": 8000}) for g in w.names.grounds if g[0] not in {t[0] for t in w.names.towns}]
        return {"things": best([(v.get("name", ""), w.names.item(n)) for n, v in w.names.items.items() if low in v.get("name", "").lower() or text == str(n)]),
                "quests": best([(v["name"], {"quest": n, "name": v["name"]}) for n, v in w.names.quests.items() if low in v["name"].lower() or text == str(n)]),
                "places": best([p for p in places if low in p[0].lower()])}

    @staticmethod
    def _characters(w: World, text: str, limit: int) -> list[dict]:
        by_agent: list[dict] = []
        if w.agents:
            try:
                by_agent = w.game.named(w.agents.find(text, limit))
            except DbAway:
                pass
        live, seen, out = w.feed.live or {}, set(), []
        for row in by_agent + w.game.find(text, limit):
            if row["charId"] not in seen:
                seen.add(row["charId"])
                out.append(w.line(row, live.get(row["charId"])))
        exact = text.lower()
        out.sort(key=lambda r: (r["name"].lower() != exact and (r["agent"] or "").lower() != exact and str(r["id"]) != exact))
        return out
