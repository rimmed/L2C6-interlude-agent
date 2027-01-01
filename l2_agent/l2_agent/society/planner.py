"""
The language model as the mind of each agent, beside the society's chat: it steers the tactical AI with the mind's
commands (:mod:`l2_agent.mind.directives`), as a person does with ``python -m l2_agent.mind <account> do``.

It is asked

* on an event the society does not answer itself (:data:`TRIGGERS`: a party member died, few supplies, a failed
  directive, a trade request, the agent started, ...) - a ticket of the role ``event``, before plans in the queue;
* every :attr:`LLMPlanner.every_s` (15 minutes, +-30 % so the agents do not ask at once) - ``plan``, a review; it
  is skipped when an event asked the model in the last 10 minutes, and comes at once on a new level, when the party
  is gone or the agent is back in town (:data:`REVIEW_ON`).

One question per agent at a time. The answer is a JSON of the commands' schema (:func:`l2_agent.llm.schema
.commands_schema`, an empty list allowed); each command is checked as the agent will check it
(:func:`l2_agent.mind.backend.parse_answer`), a ``say`` also by the :class:`~.chat_filter.ChatFilter`. With errors the
model is asked once more with them; what is still wrong is left out. When the model fails nothing is sent: the
utility AI plays on. Every ticket goes to :class:`~l2_agent.llm.log.LLMLog`, every look and command also to the
mind's data set (:class:`~l2_agent.mind.recorder.MindRecorder`, backend ``llm``).
"""

from __future__ import annotations

import logging
import random
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

from ..knowledge import find_place
from ..llm import prompts, schema
from ..llm.log import LLMLog
from ..llm.scheduler import LLMScheduler, Ticket
from ..llm.words import on_supplies
from ..mind.backend import parse_answer
from ..mind.cli import render_event
from ..mind.recorder import MindRecorder
from .chat_filter import ChatFilter

log = logging.getLogger(__name__)

#: events that ask the model, and how long the same kind waits before it asks again (seconds)
TRIGGERS = {"member_died": 60.0, "died": 60.0, "low_supplies": 1800.0, "directive_failed": 60.0,
            "trade_request": 10.0, "agent_started": 0.0, "self_supply": 1800.0, "member_low_hp": 120.0}
#: a line about MP, potions or shots at most this often: 825 of 2949 lines of 2026-12-28 were about them
SUPPLIES_SAID_S = 1800.0
#: moments a player looks at its plans anew: the review comes now instead of at its time (a new level, the party
#: gone, back in town after a shopping step)
REVIEW_ON = {"level_up", "party_left"}
TOWN_STEPS = {"shop", "town", "resupply", "sell", "warehouse"}
#: the review is skipped when an event asked the model this recently (it has just looked at the agent)
QUIET_AFTER_EVENT_S = 600.0
#: an agent whose status is older than this has logged out
ABSENT_S = 60.0
#: events not worth a line of the prompt
QUIET = {"heartbeat", "ack"}
#: the questions
PLAN_ASK = ("Look at your situation as the player does every few minutes: are the place, the party, the supplies and "
            "the way you play still right for your goals and your mood? Change only what a person would change now.")
EVENT_ASK = ("This just happened: {event}\nDecide whether you, as this player, do anything about it now. The "
             "tactical AI already fights, heals and drinks potions; you decide what a person decides.")
#: tries of one question: the first, and one with the errors
TRIES = 2


@dataclass
class _Mind:
    """The model's side of one agent."""

    events: deque = field(default_factory=lambda: deque(maxlen=40))
    next_plan: float = 0.0
    wanted: tuple[str, dict] | None = None  # the trigger waiting for its question
    asked_at: dict[str, float] = field(default_factory=dict)  # trigger kind -> when it last asked
    review: str = ""  # why the next review comes now (a new level, ...)
    supplies_said: float = -1e9  # when it last told of its MP or shots
    ticket: Ticket | None = None
    tries: int = 0
    retry_of: str | None = None
    recorder: MindRecorder | None = None
    account: str = ""  # the character in the game: the player may have several behind one mind


class LLMPlanner:
    """
    The plans of the society's agents. The society feeds it each agent's events (:meth:`on_event`) and calls
    :meth:`step` every turn for the commands to send; an agent is anything with ``account``, ``name``, ``status``,
    ``role`` and ``talker.persona`` (the society's ``Link``).
    """

    def __init__(self, scheduler: LLMScheduler, log_: LLMLog | None = None, every_s: float = 900.0,
                 rng: random.Random | None = None, record: bool = True, dataset_root=None, tools=None,
                 kinds: tuple[str, ...] = schema.PLAY_KINDS):
        self.scheduler = scheduler
        self.log = log_
        self.every_s = every_s
        self.rng = rng or random.Random()
        self.record = record
        self.dataset_root = dataset_root
        self.minds: dict[str, _Mind] = {}
        #: the commands it may use (the society keeps some to itself)
        self.kinds = kinds
        #: the leader of a clan plans with the clan's commands as well
        self.leader_kinds = (*kinds, *(k for k in schema.LEADER_KINDS if k not in kinds))
        #: (leads a clan, the chats it has) -> the schema of its answers: who has no party cannot speak in it
        self.schemas: dict[tuple[bool, tuple[str, ...]], dict] = {}
        #: the reference's tools (:class:`~l2_agent.llm.tools.Tools`), on the plan tick only (events must be quick)
        self.tools = tools

    def schema(self, leads: bool, channels: tuple[str, ...]) -> dict:
        if (leads, channels) not in self.schemas:
            self.schemas[leads, channels] = schema.commands_schema(self.leader_kinds if leads else self.kinds, min_items=0,
                                                                channels=channels)
        return self.schemas[leads, channels]

    def _mind(self, agent, now: float) -> _Mind:
        mind = self.minds.get(agent.account)
        if mind is None:
            mind = _Mind(next_plan=now + self.rng.uniform(0.2, 1.0) * self.every_s)
            if self.record:
                kw = {"root": self.dataset_root} if self.dataset_root is not None else {}
                mind.recorder = MindRecorder(agent.account, backend="llm", model=self.scheduler.config.model, **kw)
            self.minds[agent.account] = mind
        return mind

    def on_event(self, agent, e: dict, now: float) -> None:
        kind = e.get("kind")
        if kind in QUIET:
            return
        mind = self._mind(agent, now)
        if kind == "agent_started" and e.get("account"):
            if mind.account != e["account"] and (mind.account or e["account"] != agent.account):
                # another character: what the last one saw and planned is not its own (a dwarf of level 1 looked for a party in Dion)
                mind.events.clear()
                mind.wanted, mind.review, mind.ticket, mind.supplies_said = None, "", None, -1e9
            mind.account = e["account"]
        mind.events.append(e)
        if kind in REVIEW_ON or (kind == "step_finished" and set(map(str, e.get("step") or [])) & TOWN_STEPS):
            mind.review = kind if kind != "step_finished" else "back in town"
            return
        wait = TRIGGERS.get(kind)
        if wait is not None and now - mind.asked_at.get(kind, -1e9) >= wait and mind.wanted is None:
            mind.wanted = (kind, e)

    def step(self, agent, now: float) -> list[dict]:
        """The commands the model decided for ``agent`` since the last call (most calls: none)."""
        if not agent.name or not agent.status:
            return []
        mind = self._mind(agent, now)
        if now - float(agent.status.get("time") or now) > ABSENT_S:  # out of the game: nothing to plan until it is back
            mind.ticket = None
            return []
        if mind.ticket is not None:
            return self._answer(agent, mind) if mind.ticket.done else []
        if mind.wanted is not None:
            kind, e = mind.wanted
            mind.wanted = None
            mind.asked_at[kind] = now
            self._ask(agent, mind, "event", EVENT_ASK.format(event=render_event(e)), {"trigger": kind})
        elif mind.review or now >= mind.next_plan:
            mind.next_plan = now + self.rng.uniform(0.7, 1.3) * self.every_s
            why, mind.review = mind.review, ""
            last_event = max(mind.asked_at.values(), default=-1e9)
            if not why and now - last_event < QUIET_AFTER_EVENT_S:
                return []  # the model has just looked at this agent: this review is skipped
            ask = PLAN_ASK if not why else f"{PLAN_ASK}\n(Now because: {why}.)"
            self._ask(agent, mind, "plan", ask, {"trigger": why or "plan"})
        return []

    def _ask(self, agent, mind: _Mind, role: str, ask: str, meta: dict) -> None:
        persona = getattr(getattr(agent, "talker", None), "persona", None)
        persona = {**(getattr(persona, "traits", None) or {}), **(getattr(persona, "motives", None) or {})} or None
        leads = bool((agent.status.get("clan_self") or {}).get("leader"))
        messages = prompts.plan_messages(agent.status, list(mind.events), ask, persona, agent.role,
                                         kinds=self.leader_kinds if leads else self.kinds)
        if mind.recorder is not None:
            mind.recorder.observation(f"llm {role}", agent.status, list(mind.events)[-20:])
        mind.tries, mind.retry_of = 1, None
        extra = {}
        if self.tools is not None and role == "plan":
            from ..llm.tools import Context  # noqa: PLC0415

            ctx = Context.of(agent.status)
            extra = {"tools": self.tools.schemas(), "runner": lambda name, args: self.tools.call(name, args, ctx)}
        mind.ticket = self.scheduler.submit(role, messages, agent=agent.name, fmt=self.schema(leads, prompts.channels_of(agent.status)), meta=meta, **extra)

    def _answer(self, agent, mind: _Mind) -> list[dict]:
        ticket, mind.ticket = mind.ticket, None
        reply = ticket.reply
        if ticket.state == "expired" or reply is None or not reply.ok:
            problem = "expired" if ticket.state == "expired" else (reply.error if reply else "no reply")
            self._log(ticket, {"ok": False, "problem": problem}, None, mind)
            log.info("%s: no plan (%s)", agent.name, problem)
            return []
        parsed = parse_answer(reply.text)
        commands, errors = [], list(parsed.errors)
        say_filter = ChatFilter(name=agent.name)
        nowhere = _not_for_it(parsed.commands, agent.status)
        errors += [f"travel: '{place}' is no hunting place for your level, so do not call others there either" for place in nowhere]
        for command in parsed.commands:
            args = command.get("args") or {}
            if command.get("kind") == "travel" and args.get("place") in nowhere:
                continue
            if command.get("kind") == "say" and any(p.lower() in str(args.get("text") or "").lower() for p in nowhere):
                continue
            if command.get("kind") == "say":
                args = dict(command.get("args") or {})
                checked = say_filter.check(str(args.get("text") or ""))
                if not checked.ok or not checked.text:
                    errors.append(f"say: {checked.problem or 'empty text'}")
                    continue
                if on_supplies(checked.text):
                    if time.time() - mind.supplies_said < SUPPLIES_SAID_S:
                        continue  # said lately: nothing is lost
                    mind.supplies_said = time.time()
                if args.get("channel") not in prompts.channels_of(agent.status):  # 70 of 329 lines of 2026-12-29
                    if not args.get("to"):
                        errors.append(f"say: you have no {args.get('channel')}; whisper to a player or say it in all")
                        continue
                    args["channel"] = "whisper"  # meant for one player
                if args.get("channel") != "whisper":
                    args.pop("to", None)
                command = {**command, "args": {**args, "text": checked.text}}
            commands.append(command)
        if errors and mind.tries < TRIES:
            self._log(ticket, {"ok": False, "errors": errors}, None, mind)
            mind.tries += 1
            mind.retry_of = ticket.id
            mind.ticket = self.scheduler.submit(ticket.role, prompts.retry_messages(ticket.messages, reply.text,
                                                                                    "; ".join(errors)),
                                                agent=ticket.agent, fmt=ticket.fmt, meta=ticket.meta)
            return []
        for command in commands:
            command["id"] = f"l{int(time.time())}-{uuid.uuid4().hex[:6]}"
            if mind.recorder is not None:
                mind.recorder.decision(command, None)
        self._log(ticket, {"ok": not errors, **({"errors": errors} if errors else {})}, commands, mind)
        if commands:
            log.info("%s plan (%s): %s", agent.name, ticket.meta.get("trigger"),
                     ", ".join(f"{c['kind']} ({c.get('why', '')})" for c in commands))
        return commands

    def _log(self, ticket: Ticket, check: dict, used, mind: _Mind) -> None:
        if self.log is not None:
            self.log.write(ticket, check=check, used=used, retry_of=mind.retry_of)


def _not_for_it(commands: list[dict], status: dict) -> list[str]:
    """
    The places the answer travels to that are none for the character's level. 2027-01-01: one of level 4 heard somebody of level 32
    look for a party, and called everybody to the same place.
    """
    known = status.get("places") or []
    wanted = [str(c["args"]["place"]) for c in commands
              if c.get("kind") == "travel" and (c.get("args") or {}).get("place") and not c["args"].get("level")]
    return [place for place in wanted if known and find_place(place, known) is None]
