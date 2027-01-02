"""One line that finds characters, clans, things and quests, by name or by number."""

from __future__ import annotations

from .db import DbAway
from .world import World

LIMIT, SHORTEST = 20, 2


class Search:
    def __init__(self, worlds: dict[str, World]):
        self.worlds = worlds

    def find(self, text: str, limit: int = LIMIT) -> dict:
        text = text.strip()[:64]
        if len(text) < SHORTEST and not text.isdecimal():
            return {"characters": [], "clans": [], "missing": []}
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
        return {"characters": characters[:limit], "clans": clans[:limit], "missing": missing}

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
