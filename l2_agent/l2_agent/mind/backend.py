"""
The mind's backends: who decides, behind one interface.

One step of a mind (:func:`step`): read the agent's status and the new events, build a text prompt of them
(:func:`build_prompt`), ask a :class:`Backend`, parse its answer into commands (:func:`parse_answer`, checked by
:func:`directives.parse_command`) and append them to ``commands.jsonl``, each look and decision into the data set.

The answer is one JSON object (:data:`ANSWER_SCHEMA`)::

    {"commands": [{"kind": "lead", "args": {"healer": "Mirena"}, "why": "..."},
                  {"kind": "say", "args": {"channel": "party", "text": "беру 2 справа"}, "why": "..."}]}

``{"commands": []}`` is a valid answer: nothing to change. A model may wrap the object in a code fence or put a line
of text before it; the first JSON object in the text is taken.

Backends:

* :class:`ExternalCLIBackend` - a command line that reads the prompt on stdin and prints the answer (``claude -p``,
  ``ollama run <model>``, a script); the Claude Code session that drives the agent by hand today is the same loop
  done by a person with ``status`` / ``watch`` / ``do``;
* :class:`HttpChatBackend` - an Ollama (``/api/chat``) or OpenAI-compatible (``/v1/chat/completions``) server,
  configured by ``url`` and ``model``. A stub for now: it builds the request and reads the answer, but sends nothing
  unless it is given a ``transport`` (the connection is the task of the local-LLM tests).
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .chat import MAX_LEN
from .directives import ACTIONS, BIAS_ARGS, BIASES, CHANNELS, INTERNAL, MODE_ARGS, MODES, ROLES, CommandError, parse_command
from .port import append_line
from .tuning import DEFAULTS

log = logging.getLogger(__name__)

#: at most this many commands are taken from one answer
MAX_COMMANDS = 5
#: at most this many events go into one prompt (the newest)
MAX_EVENTS = 40

_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array"}


def _arg_schema(spec: dict) -> dict:
    props = {}
    for name, (kind, _required) in spec.items():
        kinds = kind if isinstance(kind, tuple) else (kind,)
        names = sorted({_TYPES[k] for k in kinds})
        props[name] = {"type": names[0] if len(names) == 1 else names}
    return {"type": "object", "properties": props, "required": [n for n, (_, req) in spec.items() if req],
            "additionalProperties": False}


def command_schemas() -> list[dict]:
    """One JSON Schema per command kind (modes, biases, actions, tune)."""
    out = []
    for group in (MODE_ARGS, {b: BIAS_ARGS for b in BIASES}, ACTIONS):
        for kind, spec in group.items():
            spec = {name: v for name, v in spec.items() if (kind, name) not in INTERNAL}
            out.append({"type": "object", "properties": {"kind": {"const": kind}, "args": _arg_schema(spec),
                                                          "why": {"type": "string", "minLength": 1},
                                                          "ttl": {"type": "number"}},
                        "required": ["kind", "why"], "additionalProperties": False})
    tune = {"type": "object", "properties": {k: {"type": "number", "minimum": 0} for k in DEFAULTS},
            "additionalProperties": False}
    out.append({"type": "object", "properties": {"kind": {"const": "tune"}, "args": tune,
                                                  "why": {"type": "string", "minLength": 1}},
                "required": ["kind", "args", "why"], "additionalProperties": False})
    return out


#: the answer of a backend (also given to servers that constrain their output to a schema)
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"commands": {"type": "array", "maxItems": MAX_COMMANDS, "items": {"anyOf": command_schemas()}}},
    "required": ["commands"],
    "additionalProperties": False,
}

SYSTEM = f"""You are the mind of one player character in Lineage 2 (Interlude), a person at the keyboard.
The character plays by itself (fights, rests, loots, follows its party); you set what it does next and speak for it.
Answer with one JSON object only: {{"commands": [ ... ]}}, at most {MAX_COMMANDS} commands, [] when nothing should
change. Every command has "kind", "args" and "why" (your reason, one short sentence).
Modes (kept until the next mode): {", ".join(MODES)}; party_play takes role one of {", ".join(ROLES)}.
Biases of the free mode: {", ".join(BIASES)} {{"step", "weight"}}.
Actions (done once): {", ".join(ACTIONS)}. say: channel one of {", ".join(CHANNELS)}, text in Ukrainian (Cyrillic is fine,
the agent writes г for ґ; players may answer in Latin letters), at most {MAX_LEN} characters, short like a player types.
tune: change the play's numbers, args {{key: number}}.
Answer players who speak to you; do not repeat what is already going on."""


def _brief_status(status: dict | None) -> str:
    from .cli import render  # noqa: PLC0415 (cli imports nothing of this module; kept late for a light import)

    return render(status)


def _brief_event(e: dict) -> str:
    from .cli import render_event  # noqa: PLC0415

    return render_event(e)


def build_prompt(status: dict | None, events: list[dict], persona: str = "") -> list[dict]:
    """The chat messages for one decision: the rules, then the state and what happened since the last look."""
    interesting = [e for e in events if e.get("kind") not in ("ack", "heartbeat")][-MAX_EVENTS:]
    user = ["STATE:", _brief_status(status), "", "SINCE THE LAST LOOK:"]
    user += [_brief_event(e) for e in interesting] or ["(nothing)"]
    user += ["", 'Your answer (JSON only, {"commands": [...]}):']
    system = SYSTEM + (f"\nWho you are: {persona}" if persona else "")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(user)}]


def prompt_text(messages: list[dict]) -> str:
    """The messages as one text, for a backend that takes plain text."""
    return "\n\n".join(m["content"] for m in messages)


def _first_object(text: str) -> dict:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start >= 0:
        try:
            value, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
            continue
        if isinstance(value, dict):
            return value
        start = text.find("{", start + 1)
    raise CommandError("no JSON object in the answer")


@dataclass
class Parsed:
    """An answer read: the commands to send, and what was wrong with the rest."""

    commands: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def parse_answer(text: str) -> Parsed:
    """The commands of a backend's answer; a wrong command is left out with its error, the rest still go."""
    out = Parsed()
    try:
        value = _first_object(text)
    except CommandError as exc:
        out.errors.append(str(exc))
        return out
    commands = value.get("commands")
    if commands is None and "kind" in value:
        commands = [value]  # one bare command
    if not isinstance(commands, list):
        out.errors.append("'commands' is no list")
        return out
    for i, command in enumerate(commands[:MAX_COMMANDS]):
        if not isinstance(command, dict):
            out.errors.append(f"#{i}: no object")
            continue
        command = {k: v for k, v in command.items() if k in ("kind", "args", "why", "ttl")}
        try:
            if command.get("kind") == "tune":
                args = command.get("args")
                if not isinstance(args, dict) or not str(command.get("why") or "").strip():
                    raise CommandError("tune needs args and why")
                from .tuning import check  # noqa: PLC0415

                check(args)
            else:
                parse_command(command)
        except (CommandError, ValueError) as exc:
            out.errors.append(f"#{i} {command.get('kind')}: {exc}")
            continue
        out.commands.append(command)
    if len(commands) > MAX_COMMANDS:
        out.errors.append(f"only the first {MAX_COMMANDS} commands are taken")
    return out


class Backend(Protocol):
    """Who decides: the chat messages in, the answer's text out."""

    name: str
    model: str

    def decide(self, messages: list[dict]) -> str: ...


@dataclass
class ExternalCLIBackend:
    """A command line that reads the prompt on stdin and prints the answer, e.g. ``["claude", "-p"]``."""

    argv: list[str]
    timeout_s: float = 120.0
    name: str = "external-cli"
    model: str = ""

    def decide(self, messages: list[dict]) -> str:
        done = subprocess.run(self.argv, input=prompt_text(messages), capture_output=True, text=True,
                              timeout=self.timeout_s, check=False)
        if done.returncode != 0:
            raise RuntimeError(f"{self.argv[0]} exit {done.returncode}: {done.stderr.strip()[:300]}")
        return done.stdout


#: a transport sends a JSON body to a URL and gives back the JSON answer
Transport = Callable[[str, dict, float], dict]


def _no_transport(url: str, body: dict, timeout: float) -> dict:
    raise NotImplementedError("HttpChatBackend is a stub: give it a transport to reach " + url)


@dataclass
class HttpChatBackend:
    """
    An Ollama or OpenAI-compatible chat server. ``api`` is ``"ollama"`` (``POST {url}/api/chat``) or ``"openai"``
    (``POST {url}/v1/chat/completions``). The answer is asked in JSON (``format`` / ``response_format``).
    """

    url: str
    model: str
    api: str = "ollama"
    temperature: float = 0.4
    timeout_s: float = 120.0
    transport: Transport = _no_transport
    name: str = "http-chat"

    def endpoint(self) -> str:
        base = self.url.rstrip("/")
        return f"{base}/api/chat" if self.api == "ollama" else f"{base}/v1/chat/completions"

    def request(self, messages: list[dict]) -> dict:
        if self.api == "ollama":
            return {"model": self.model, "messages": messages, "stream": False, "format": ANSWER_SCHEMA,
                    "options": {"temperature": self.temperature}}
        if self.api == "openai":
            return {"model": self.model, "messages": messages, "temperature": self.temperature,
                    "response_format": {"type": "json_schema",
                                        "json_schema": {"name": "mind_answer", "schema": ANSWER_SCHEMA}}}
        raise ValueError(f"api is ollama or openai, not {self.api!r}")

    @staticmethod
    def answer_text(api: str, reply: dict) -> str:
        if api == "ollama":
            return reply["message"]["content"]
        return reply["choices"][0]["message"]["content"]

    def decide(self, messages: list[dict]) -> str:
        return self.answer_text(self.api, self.transport(self.endpoint(), self.request(messages), self.timeout_s))


def from_config(cfg: dict) -> Backend:
    """
    A backend from a config: ``{"backend": "cli", "argv": [...]}`` or
    ``{"backend": "http", "url": "http://192.168.1.x:11434", "model": "...", "api": "ollama"}``.
    """
    kind = cfg.get("backend")
    if kind == "cli":
        return ExternalCLIBackend(list(cfg["argv"]), float(cfg.get("timeout_s", 120)), model=cfg.get("model", ""))
    if kind == "http":
        return HttpChatBackend(cfg["url"], cfg["model"], cfg.get("api", "ollama"),
                               float(cfg.get("temperature", 0.4)), float(cfg.get("timeout_s", 120)))
    raise ValueError(f"backend is cli or http, not {kind!r}")


def step(folder: Path, backend: Backend, events: list[dict], recorder=None, persona: str = "") -> Parsed:
    """
    One decision for the agent of ``folder`` (``mind/<account>``): the prompt of its status and ``events`` (the new
    ones, read by the caller's cursor), the backend's answer, the commands appended to ``commands.jsonl``.
    """
    try:
        status = json.loads((folder / "status.json").read_text())
    except (OSError, json.JSONDecodeError):
        status = None
    messages = build_prompt(status, events, persona)
    if recorder is not None:
        recorder.observation("backend", status, events)
    started = time.time()
    text = backend.decide(messages)
    parsed = parse_answer(text)
    log.info("Mind %s/%s: %d commands in %.1fs%s", backend.name, backend.model, len(parsed.commands),
             time.time() - started, f", errors {parsed.errors}" if parsed.errors else "")
    for command in parsed.commands:
        command.setdefault("id", f"b{int(time.time())}-{uuid.uuid4().hex[:6]}")
        append_line(folder / "commands.jsonl", command)
        if recorder is not None:
            recorder.decision(command, None)
    return parsed
