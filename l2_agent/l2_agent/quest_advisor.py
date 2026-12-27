"""
A word of the language model for a quest that does not get on: it reads what the NPC said last and what is in the bag,
and picks one of the things the quest's own table allows (an NPC to talk to, a monster to hunt). The plan stays the
rule; without the model, or with an answer that is none, the character goes on by the plan alone.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass

from .llm.client import make_client
from .llm.config import LLMConfig
from .profession import Hunt, Talk
from .quests import QuestFacts

log = logging.getLogger(__name__)

#: how long the character waits for the answer, and how much of the NPC's text the model gets to read
ANSWER_S, TEXT_CHARS = 25.0, 1500

SYSTEM = """You help a player of Lineage 2 Interlude who is stuck in a quest. The usual next step did not work.
Read what the last NPC said, the quest items carried and what was tried. Pick the option most likely to move the quest on.
Prefer an NPC or a monster that the text names. Do not pick what was tried without success unless nothing else is left.
Answer as JSON: "option" is the number of the option, "why" is one short sentence."""


@dataclass(frozen=True)
class Advice:
    """What the model wants tried, and why."""

    step: Talk | Hunt
    why: str


class QuestAdvisor:
    """Asks the model; the game goes on (pings, the windows) while it thinks."""

    def __init__(self, session, config: LLMConfig | None = None, client=None):
        self.session = session
        self.config = config or LLMConfig.load()
        self.client = client or make_client(self.config)

    def ask(self, facts: QuestFacts, cond: int | None, said: str, tried: list[str]) -> Advice | None:
        """What to try next in the quest; ``None``: no answer, or nothing usable."""
        options = self.options(facts)
        if not options:
            return None
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": self._situation(facts, cond, said, tried, options)}]
        schema = {"type": "object", "required": ["option", "why"], "additionalProperties": False, "properties": {
            "option": {"type": "integer", "minimum": 1, "maximum": len(options)},
            "why": {"type": "string", "maxLength": 200}}}
        replies: list = []
        cfg = self.config
        thread = threading.Thread(daemon=True, name="quest-advisor", target=lambda: replies.append(self.client.chat(
            cfg.model, messages, fmt=schema, think=cfg.think, keep_alive=cfg.keep_alive, timeout=ANSWER_S,
            options={"temperature": 0.2, "num_predict": 200, "num_ctx": cfg.num_ctx})))
        thread.start()
        self.session.wait_until(lambda: bool(replies), ANSWER_S + 1.0)
        if not replies or not replies[0].ok:
            log.warning("[%s] no advice: %s", facts.name, replies[0].error if replies else "no answer in time")
            return None
        try:
            answer = json.loads(replies[0].text)
            step = options[int(answer["option"]) - 1] if int(answer["option"]) >= 1 else None
        except (ValueError, KeyError, IndexError, TypeError):
            log.warning("[%s] advice not understood: %s", facts.name, replies[0].text[:200])
            return None
        return Advice(step, str(answer.get("why", ""))) if step is not None else None

    @staticmethod
    def options(facts: QuestFacts) -> list[Talk | Hunt]:
        """What the quest's table allows: its NPCs, then its monsters."""
        talks = dict.fromkeys([*facts.start_npcs, *facts.talk_npcs])
        return [Talk(n) for n in talks] + [Hunt((m,), 0, 0) for m in dict.fromkeys(facts.kill_npcs)]

    def _situation(self, facts: QuestFacts, cond: int | None, said: str, tried: list[str], options: list) -> str:
        s, k = self.session, self.session.knowledge
        bag = [f"{k.item_name(i)} x{n}" for i in facts.quest_items if (n := s.item_count(i))]
        numbered = [f"{n}. talk to {k.npc_name(o.npc_id)}" if isinstance(o, Talk) else
                    f"{n}. hunt {k.npc_name(o.monsters[0])}" for n, o in enumerate(options, 1)]
        return "\n".join((f"Quest: {facts.name}, stage {cond}.", f"Level of the character: {s.char.level}.",
                          f"Quest items carried: {', '.join(bag) or 'none'}.",
                          f"The last NPC said: {said[:TEXT_CHARS] or 'nothing'}",
                          f"Tried without success: {'; '.join(tried) or 'nothing'}.", "Options:", *numbered))
