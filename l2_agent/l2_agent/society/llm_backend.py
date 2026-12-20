"""
The words of an agent from a language model: the request of :meth:`~.talker.Talker.request` goes to the shared
:class:`~l2_agent.llm.scheduler.LLMScheduler` as a "chat" ticket and is polled, as the manual backend is; the answer
passes the :class:`~.chat_filter.ChatFilter` (once more with the reason, if not). When the model fails, is late or
writes twice what cannot be said, :meth:`LLMTalkerBackend.gave_up` says so and the society lets the templates speak.

Every ticket and what came of it is a line of :class:`~l2_agent.llm.log.LLMLog` (the data set of the model's chat).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from ..llm import prompts
from ..llm.log import LLMLog
from ..llm.scheduler import LLMScheduler, Ticket
from .chat_filter import ChatFilter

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


class LLMTalkerBackend:
    """The model's lines for one agent; the interface of :class:`~.talker.ManualBackend` plus :meth:`gave_up`."""

    def __init__(self, agent: str, scheduler: LLMScheduler, persona=None, role: str = "", notes: str = "",
                 log: LLMLog | None = None, chat_filter: ChatFilter | None = None):
        self.agent = agent
        self.scheduler = scheduler
        self.persona = _persona_dict(persona)
        self.role = role
        self.notes = notes
        self.log = log
        self.filter = chat_filter or ChatFilter(name=agent)
        #: the society's patience: both tries in time, and a little more
        self.wait_s = TRIES * scheduler.config.timeout("chat") + 2.0
        self.asked: dict[str, _Asked] = {}
        self.failed: dict[str, str] = {}  # request id -> why the model has no line

    def ask(self, request: dict) -> str:
        rid = uuid.uuid4().hex[:6]
        messages = prompts.chat_messages(request, self.persona, self.role, self.notes)
        self.asked[rid] = _Asked(request, self._submit(messages, request, rid, 1))
        return rid

    def _submit(self, messages: list[dict], request: dict, rid: str, attempt: int) -> Ticket:
        meta = {"rid": rid, "try": attempt, "speaker": request.get("speaker"), "kind": request.get("kind")}
        return self.scheduler.submit("chat", messages, agent=self.agent, meta=meta)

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
        reply = ticket.reply
        if ticket.state == "expired" or reply is None or not reply.ok:
            asked.failed = ticket.state if ticket.state == "expired" else (reply.error if reply else "no reply")
            self._log(ticket, {"ok": False, "problem": asked.failed}, None, asked)
            return
        checked = self.filter.check(reply.text)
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
        asked.ticket = self._submit(prompts.retry_messages(ticket.messages, reply.text, checked.problem),
                                    asked.request, rid, asked.tries)

    def _log(self, ticket: Ticket, check: dict, used, asked: _Asked) -> None:
        if self.log is not None:
            self.log.write(ticket, check=check, used=used, retry_of=asked.retry_of)


def _persona_dict(persona) -> dict:
    """The traits and motives of a :class:`~l2_agent.persona.Persona` (or a dict of them) as one dict."""
    if persona is None:
        return {}
    if isinstance(persona, dict):
        return dict(persona)
    return {**(getattr(persona, "traits", None) or {}), **(getattr(persona, "motives", None) or {})}
