"""
Requests to the model by priority, a few in flight: a chat line (a player waits for it) before a reaction to an event
before a planning tick; ``config.chat_slots`` of the slots are kept for chat lines.

The callers (the society's loop of 0.5 s) never wait: :meth:`LLMScheduler.submit` gives a :class:`Ticket` at once and
the caller looks at it on its next steps. A request still queued when its time is up is dropped (``expired``, the
caller falls back to its rules or templates); one in flight gets what is left of its time as the HTTP timeout.
"""

from __future__ import annotations

import heapq
import itertools
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from .client import LLMReply, OllamaClient, OpenAIClient, make_client
from .config import ROLES, LLMConfig

log = logging.getLogger(__name__)

PRIORITY = {role: i for i, role in enumerate(ROLES)}
_ids = itertools.count(1)


@dataclass(eq=False)
class Ticket:
    """One request: queued, running, then ``done`` (see :attr:`reply`) or ``expired`` (never sent)."""

    role: str
    messages: list[dict]
    agent: str = ""
    fmt: dict | str | None = None
    tools: list | None = None
    meta: dict = field(default_factory=dict)
    submitted: float = 0.0
    deadline: float = 0.0
    id: str = field(default_factory=lambda: f"q{int(time.time())}-{next(_ids)}")
    state: str = "queued"
    started: float = 0.0
    finished: float = 0.0
    reply: LLMReply | None = None
    #: answers the model's tool calls: (name, arguments) -> the tool's text (see :mod:`.tools`)
    runner: Callable[[str, dict], str] | None = None
    #: the tool calls of this ticket: name, arguments, answer, ms
    trace: list = field(default_factory=list)
    _event: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def done(self) -> bool:
        return self.state in ("done", "expired")

    @property
    def queue_s(self) -> float:
        return round((self.started or self.finished) - self.submitted, 3) if self.finished or self.started else 0.0

    def wait(self, timeout: float | None = None) -> bool:
        """Block until done (a test or a command line; the society polls :attr:`done` instead)."""
        return self._event.wait(timeout)

    def _finish(self, state: str, reply: LLMReply | None, now: float) -> None:
        self.state, self.reply, self.finished = state, reply, now
        self._event.set()



def _command_kinds() -> frozenset:
    """Every kind of game command (a model sometimes calls one as a tool)."""
    from ..mind import directives as D  # noqa: PLC0415
    from .schema import MARKET_KINDS  # noqa: PLC0415

    return frozenset((*D.MODES, *D.BIASES, *D.ACTIONS, "tune", *MARKET_KINDS))


class LLMScheduler:
    """The queue and its workers (``config.in_flight`` of them, started with the first request)."""

    def __init__(self, config: LLMConfig, client: OllamaClient | OpenAIClient | None = None, clock=time.time):
        self.config = config
        self.client = client or make_client(config)
        self.clock = clock
        self._heap: list[tuple[int, int, Ticket]] = []
        self._seq = itertools.count()
        self._cond = threading.Condition()
        self._workers: list[threading.Thread] = []
        self._closed = False
        self.running = 0
        self.running_other = 0

    def submit(self, role: str, messages: list[dict], agent: str = "", fmt: dict | str | None = None,
               tools: list | None = None, meta: dict | None = None, timeout_s: float | None = None,
               runner: Callable[[str, dict], str] | None = None) -> Ticket:
        if role not in PRIORITY:
            raise ValueError(f"role is one of {ROLES}")
        now = self.clock()
        ticket = Ticket(role, messages, agent, fmt, tools, dict(meta or {}), now,
                        now + (self.config.timeout(role) if timeout_s is None else timeout_s), runner=runner)
        with self._cond:
            if self._closed:
                raise RuntimeError("the scheduler is closed")
            heapq.heappush(self._heap, (PRIORITY[role], next(self._seq), ticket))
            self._start_workers()
            self._cond.notify()
        return ticket

    def queued(self) -> int:
        with self._cond:
            return len(self._heap)

    def close(self) -> None:
        """Stop the workers; what is still queued is dropped as expired."""
        with self._cond:
            self._closed = True
            left = [t for _, _, t in self._heap]
            self._heap.clear()
            self._cond.notify_all()
        for t in left:
            t._finish("expired", None, self.clock())
        for w in self._workers:
            w.join(timeout=1.0)

    # ------------------------------------------------------------------

    def _start_workers(self) -> None:
        while len(self._workers) < max(1, self.config.in_flight):
            w = threading.Thread(target=self._work, name=f"llm-{len(self._workers)}", daemon=True)
            self._workers.append(w)
            w.start()

    def _next(self) -> Ticket | None:
        with self._cond:
            while True:
                if self._closed:
                    return None
                ticket = self._pick()
                if ticket is not None:
                    self.running += 1
                    if ticket.role != "chat":
                        self.running_other += 1
                    return ticket
                self._cond.wait()

    def _pick(self) -> Ticket | None:
        """The first ticket by priority; an event or a plan only while a chat slot stays free."""
        if not self._heap:
            return None
        top = self._heap[0][2]
        if top.role == "chat" or self.running_other < max(1, self.config.in_flight - self.config.chat_slots):
            return heapq.heappop(self._heap)[2]
        return None

    def _work(self) -> None:
        while True:
            ticket = self._next()
            if ticket is None:
                return
            try:
                self._run(ticket)
            except Exception:  # noqa: BLE001  (a worker must not die)
                log.exception("llm request %s", ticket.id)
                ticket._finish("done", LLMReply(error="internal error"), self.clock())
            finally:
                with self._cond:
                    self.running -= 1
                    if ticket.role != "chat":
                        self.running_other -= 1
                    self._cond.notify_all()

    def _run(self, ticket: Ticket) -> None:
        now = self.clock()
        left = ticket.deadline - now
        if left <= 0:
            ticket._finish("expired", None, now)
            return
        ticket.state, ticket.started = "running", now
        if ticket.tools and ticket.runner is not None:
            ticket._finish("done", self._with_tools(ticket), self.clock())
            return
        ticket._finish("done", self._ask(ticket, ticket.messages, ticket.fmt, ticket.tools), self.clock())

    def _ask(self, ticket: Ticket, messages: list[dict], fmt, tools) -> LLMReply:
        cfg = self.config
        left = ticket.deadline - self.clock()
        if left <= 0:
            return LLMReply(error="timeout")
        return self.client.chat(cfg.model, messages, fmt=fmt, tools=tools, think=cfg.think, keep_alive=cfg.keep_alive,
                                timeout=left, options={"temperature": cfg.temperature, "num_ctx": cfg.num_ctx,
                                                       "num_predict": cfg.max_tokens(ticket.role)})

    def _with_tools(self, ticket: Ticket) -> LLMReply:
        """
        The model with its tools: it calls some (at most :data:`~.tools.MAX_ROUNDS` rounds), their answers go back as
        ``tool`` messages, then it answers. A format is not sent with the tools (a schema leaves no room for a tool
        call): an answer given beside the tools is asked once more with the format and without the tools.

        Two slips end the tool rounds (seen on 2026-12-25): a game command called as a tool (``lead``, ``hold``: they
        belong in the answer) and a call repeated with the same arguments; the model gets a hint, or the answer it
        already has, and then the round without tools.
        """
        from .tools import MAX_ROUNDS  # noqa: PLC0415

        messages = list(ticket.messages)
        reply = LLMReply(error="no answer")
        asked: dict[str, str] = {}
        last = False
        for round_no in range(MAX_ROUNDS + 1):
            tools = ticket.tools if round_no < MAX_ROUNDS and not last else None
            reply = self._ask(ticket, messages, None if tools else ticket.fmt, tools)
            if not reply.ok or not reply.tool_calls or tools is None:
                break
            messages.append({"role": "assistant", "content": reply.text or "", "tool_calls": reply.tool_calls})
            for call in reply.tool_calls:
                fn = call.get("function") or {}
                name, args = str(fn.get("name")), fn.get("arguments") or {}
                key = name + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
                started = time.perf_counter()
                if name in _command_kinds():
                    answer = json.dumps({"note": f"{name} is a game command, not a lookup tool: put it in the "
                                                 "commands of your final JSON answer"})
                    last = True
                elif key in asked:
                    answer = json.dumps({"note": "you already asked this; the result is below, now give your answer",
                                         "result": asked[key]}, ensure_ascii=False)
                    last = True
                else:
                    answer = asked[key] = ticket.runner(name, args)
                ticket.trace.append({"name": name, "args": args, "answer": answer[:2000],
                                     "ms": round(1000 * (time.perf_counter() - started), 1)})
                messages.append({"role": "tool", "content": answer, "tool_name": name})
        if reply.ok and ticket.fmt is not None and tools is not None:  # answered beside the tools, so without the
            # format: JSON of other keys ("command", "type", no "why") came in 25-44 % of the plans of 2026-12-20
            messages.append({"role": "assistant", "content": reply.text or ""})
            messages.append({"role": "user", "content": "Now give the answer as the JSON asked for."})
            reply = self._ask(ticket, messages, ticket.fmt, None)
        ticket.messages = messages
        return reply
