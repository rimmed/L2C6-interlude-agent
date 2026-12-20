"""
The words of an agent from a language model: the request of :meth:`~.talker.Talker.request` goes to the shared
:class:`~l2_agent.llm.scheduler.LLMScheduler` as a "chat" ticket and is polled, as the manual backend is; the answer
passes the :class:`~.chat_filter.ChatFilter` (once more with the reason, if not). When the model fails, is late or
writes twice what cannot be said, :meth:`LLMTalkerBackend.gave_up` says so and the society lets the templates speak.

With the reference's tools (``tools``) a question goes in two steps: a short "lookup" ticket with the tools only
(measured: with the persona's long prompt qwen3.5:9b called a tool for 3 questions of 18, with a prompt of its own
for 18 of 18), its tool calls answered by :class:`~l2_agent.llm.tools.Tools`, then the chat ticket with those facts.

Every ticket and what came of it is a line of :class:`~l2_agent.llm.log.LLMLog` (the data set of the model's chat).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from ..llm import prompts, schema
from ..llm.log import LLMLog
from ..llm.scheduler import LLMScheduler, Ticket
from .chat_filter import ChatFilter
from .router import QUESTION

#: the facts of a lookup, for the chat ticket
FACTS_NOTE = ("Facts from the game's data for this question (answer from them in a few words, with their names and "
              "numbers; never make up others):\n{facts}")
#: tool calls of one lookup at most
LOOKUP_CALLS = 2
#: tries of one line: the first, and one with the reason of the refusal
TRIES = 2


@dataclass
class _Asked:
    request: dict
    ticket: Ticket
    tries: int = 1
    text: str | None = None
    failed: str = ""
    retry_of: str | None = None
    lookup: bool = False  # the ticket is the lookup of the facts
    notes: str = ""


class LLMTalkerBackend:
    """The model's lines for one agent; the interface of :class:`~.talker.ManualBackend` plus :meth:`gave_up`."""

    def __init__(self, agent: str, scheduler: LLMScheduler, persona=None, role: str = "", notes: str = "",
                 log: LLMLog | None = None, chat_filter: ChatFilter | None = None, tools=None):
        self.agent = agent
        self.scheduler = scheduler
        self.persona = _persona_dict(persona)
        self.role = role
        self.notes = notes
        self.log = log
        self.filter = chat_filter or ChatFilter(name=agent)
        #: the reference's tools (:class:`~l2_agent.llm.tools.Tools`) for questions ("where to hunt?", "who drops X?")
        self.tools = tools
        #: the society's patience: the lookup and both tries in time, and a little more
        self.wait_s = (TRIES + (1 if tools else 0)) * scheduler.config.timeout("chat") + 2.0
        self.asked: dict[str, _Asked] = {}
        self.failed: dict[str, str] = {}  # request id -> why the model has no line

    def ask(self, request: dict) -> str:
        rid = uuid.uuid4().hex[:6]
        if self.tools is not None and request.get("kind") == QUESTION:
            meta = {"rid": rid, "try": 0, "speaker": request.get("speaker"), "kind": "lookup"}
            ticket = self.scheduler.submit("chat", prompts.lookup_messages(request), agent=self.agent, meta=meta,
                                           tools=self.tools.schemas())
            self.asked[rid] = _Asked(request, ticket, tries=0, lookup=True)
            return rid
        self.asked[rid] = _Asked(request, self._say(request, rid, self.notes, 1), notes=self.notes)
        return rid

    def _say(self, request: dict, rid: str, notes: str, attempt: int, messages: list[dict] | None = None) -> Ticket:
        messages = messages or prompts.chat_messages(request, self.persona, self.role, notes)
        meta = {"rid": rid, "try": attempt, "speaker": request.get("speaker"), "kind": request.get("kind")}
        fmt = schema.chat_line_schema() if self.scheduler.config.say_pattern else None
        return self.scheduler.submit("chat", messages, agent=self.agent, meta=meta, fmt=fmt)

    def _looked_up(self, rid: str, asked: _Asked) -> None:
        """The lookup is done: its tools answered, the chat ticket with the facts."""
        from ..llm.tools import Context  # noqa: PLC0415

        ticket, reply = asked.ticket, asked.ticket.reply
        ctx = Context.of(asked.request.get("state"))
        facts = []
        for call in (reply.tool_calls if reply is not None and reply.ok else [])[:LOOKUP_CALLS]:
            fn = call.get("function") or {}
            answer = self.tools.call(str(fn.get("name")), fn.get("arguments") or {}, ctx)
            ticket.trace.append({"name": fn.get("name"), "args": fn.get("arguments"), "answer": answer[:2000]})
            facts.append(f"{fn.get('name')}: {answer[:1500]}")
        self._log(ticket, {"ok": bool(facts), "lookup": [t["name"] for t in ticket.trace]}, None, asked)
        notes = self.notes
        if facts:
            notes = (notes + "\n" if notes else "") + FACTS_NOTE.format(facts="\n".join(facts))
        asked.lookup, asked.tries, asked.notes = False, 1, notes
        asked.ticket = self._say(asked.request, rid, notes, 1)

    def answered(self, rid: str) -> str | None:
        """The line (``""``: say nothing), or ``None`` while the model is at it or has failed (see :meth:`gave_up`)."""
        asked = self.asked.get(rid)
        if asked is None:
            return None
        self._advance(rid, asked)
        if asked.text is not None or asked.failed:
            self.asked.pop(rid, None)
            if asked.text is not None:
                return asked.text
            self.failed[rid] = asked.failed
        return None

    def gave_up(self, rid: str) -> str:
        """Why the model has no line for ``rid`` (``""`` while it may still come)."""
        return self.failed.pop(rid, "")

    def forget(self, rid: str) -> None:
        """The society no longer waits for ``rid`` (a ticket still running finishes unread)."""
        self.asked.pop(rid, None)
        self.failed.pop(rid, None)

    def _advance(self, rid: str, asked: _Asked) -> None:
        ticket = asked.ticket
        if not ticket.done:
            return
        if asked.lookup:
            self._looked_up(rid, asked)
            return
        reply = ticket.reply
        if ticket.state == "expired" or reply is None or not reply.ok:
            asked.failed = ticket.state if ticket.state == "expired" else (reply.error if reply else "no reply")
            self._log(ticket, {"ok": False, "problem": asked.failed}, None, asked)
            return
        checked = self.filter.check(_unwrap(reply.text) if self.scheduler.config.say_pattern else reply.text)
        if checked.ok:
            asked.text = checked.text
            self._log(ticket, {"ok": True}, checked.text, asked)
            return
        self._log(ticket, {"ok": False, "problem": checked.problem}, None, asked)
        if asked.tries >= TRIES:
            asked.failed = checked.problem
            return
        asked.tries += 1
        asked.retry_of = ticket.id
        asked.ticket = self._say(asked.request, rid, asked.notes, asked.tries,
                                 prompts.retry_messages(ticket.messages, reply.text, checked.problem))

    def _log(self, ticket: Ticket, check: dict, used, asked: _Asked) -> None:
        if self.log is not None:
            self.log.write(ticket, check=check, used=used, retry_of=asked.retry_of)


def _unwrap(text: str) -> str:
    """The line of a ``{"text": ...}`` answer (:func:`~..llm.schema.chat_line_schema`)."""
    try:
        return str(json.loads(text).get("text") or "")
    except (ValueError, AttributeError):
        return text


def _persona_dict(persona) -> dict:
    """The traits and motives of a :class:`~l2_agent.persona.Persona` (or a dict of them) as one dict."""
    if persona is None:
        return {}
    if isinstance(persona, dict):
        return dict(persona)
    return {**(getattr(persona, "traits", None) or {}), **(getattr(persona, "motives", None) or {})}
