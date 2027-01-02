"""The questions to the agents' own database (``aden_agents``, see ``l2_agent/store``). The passwords are never asked for."""

from __future__ import annotations

import json
from typing import Any

from .db import ReadDb, like, stamp

TRAITS = ("honesty", "stability", "extraversion", "agreeableness", "conscientiousness", "openness", "risk")
MOTIVES = ("progress", "economy", "pvp", "status", "social", "teamplay", "exploration")


def parse(value: str | None) -> Any:
    try:
        return json.loads(value) if value else None
    except ValueError:
        return None


class AgentDb:
    """A character is found by its name: the store never learns the number the game server gave it."""

    def __init__(self, db: ReadDb):
        self.db = db

    def roster(self) -> dict[str, dict]:
        """Name of the character -> whose it is and what it does now."""
        rows = self.db.rows(
            "SELECT c.name, c.kind, c.character_id, g.agent_id, g.code, g.main_character_id, s.seen_at, s.area, s.step, s.result, "
            "l.until_at > UTC_TIMESTAMP(3) AS runs FROM game_character c JOIN account a USING (account_id) JOIN agent g USING (agent_id) "
            "LEFT JOIN character_status s USING (character_id) LEFT JOIN agent_lease l USING (agent_id) WHERE c.name IS NOT NULL")
        return {r["name"]: {
            "agent": r["code"], "agent_id": r["agent_id"], "character": r["character_id"], "kind": r["kind"],
            "main": r["main_character_id"] in (None, r["character_id"]), "area": r["area"], "step": parse(r["step"]),
            "result": r["result"], "seen": stamp(r["seen_at"]), "runs": bool(r["runs"])} for r in rows}

    def health(self) -> dict:
        """How many agents a service holds, by machine: a lease lives 90 s without being renewed."""
        hosts = self.db.rows("SELECT host, SUM(until_at > UTC_TIMESTAMP(3)) AS runs, MAX(until_at) AS until_at FROM agent_lease GROUP BY host")
        total = self.db.row("SELECT COUNT(*) AS n FROM agent")["n"]
        return {"agents": total, "hosts": [{"host": h["host"], "runs": int(h["runs"] or 0), "until": stamp(h["until_at"])} for h in hosts]}

    def agent(self, agent_id: int, character_id: int) -> dict:
        """What the card of a character tells of its player in short; the rest has a page of its own (stage 3)."""
        persona = self.db.row("SELECT * FROM persona WHERE agent_id = %s", [agent_id])
        control = self.db.row("SELECT mode, why FROM character_control WHERE character_id = %s", [character_id])
        progress = self.db.row("SELECT deaths FROM character_progress WHERE character_id = %s", [character_id])
        session = self.db.row("SELECT * FROM play_session WHERE character_id = %s ORDER BY started_at DESC LIMIT 1", [character_id])
        others = self.db.rows("SELECT c.name, c.kind, s.level, s.class_id FROM game_character c JOIN account a USING (account_id) "
                              "LEFT JOIN character_status s USING (character_id) WHERE a.agent_id = %s AND c.character_id <> %s",
                              [agent_id, character_id])
        done = self.db.rows("SELECT quest_id FROM character_quest WHERE character_id = %s AND done ORDER BY done_order", [character_id])
        return {
            "traits": {k: round(persona[k], 2) for k in TRAITS} if persona else {},
            "motives": {k: round(persona[k], 2) for k in MOTIVES} if persona else {},
            "mode": control["mode"] if control else None, "why": control["why"] if control else None,
            "deaths": progress["deaths"] if progress else 0, "others": others, "done_quests": [q["quest_id"] for q in done],
            "session": session and {"host": session["host"], "from": stamp(session["started_at"]), "to": stamp(session["ended_at"]),
                                    "end": session["end_reason"],
                                    **{k: session[k] for k in ("level_from", "level_to", "exp_from", "exp_to", "adena_from", "adena_to")}},
        }

    def milestones(self, character_id: int, limit: int = 20) -> list[dict]:
        rows = self.db.rows("SELECT m.at, m.kind, m.value, p.name AS person, k.name AS clan FROM milestone m "
                            "LEFT JOIN person p USING (person_id) LEFT JOIN known_clan k ON k.clan_id = m.clan_id "
                            "WHERE m.character_id = %s ORDER BY m.at DESC, m.milestone_id DESC LIMIT %s", [character_id, limit])
        return [{**r, "at": stamp(r["at"])} for r in rows]

    def find(self, text: str, limit: int) -> list[str]:
        """The names of the characters whose agent has such a code, or whose account such a login."""
        rows = self.db.rows("SELECT c.name FROM game_character c JOIN account a USING (account_id) JOIN agent g USING (agent_id) "
                            "WHERE c.name IS NOT NULL AND (g.code LIKE %s OR a.login LIKE %s) ORDER BY g.code = %s DESC, g.code LIMIT %s",
                            [like(text, False), like(text, False), text, limit])
        return [r["name"] for r in rows]
