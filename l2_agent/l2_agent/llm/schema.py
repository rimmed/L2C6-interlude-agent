"""
The JSON schema of the mind's commands for Ollama's ``format``: the model can only write commands the mind takes.

One branch per kind, built from :mod:`..mind.directives` (``MODES``, ``BIASES``, ``ACTIONS``) and the keys of
:mod:`..mind.tuning`, with the arguments of that kind and ``why`` required. A schema of ``args`` as any object left
``party_play`` without a leader and ``shop`` with made-up arguments in the measurements (88-100 % valid); the checks
that a schema cannot say (``go_to`` needs a player, x/y or town) stay with ``parse_command``.
"""

from __future__ import annotations

from ..mind import directives as D
from ..mind import tuning

#: the longest chat line the agents write (the game takes 300; players write short)
SAY_MAX = 100
#: the kinds a market character uses besides the rest; the play's planner leaves them out
MARKET_KINDS = ("shop_open", "shop_close", "shop_browse", "shop_buy", "shop_sell_to", "deposit", "dispose_loot")
#: the kinds of a planner of the play (no market, no cancel by id, no raw trade items)
PLAY_KINDS = tuple(k for k in (*D.MODES, *D.BIASES, *D.ACTIONS, "tune")
                   if k not in MARKET_KINDS and k not in ("cancel", "trade_add", "attack"))

_TYPES = {str: "string", int: "integer", bool: "boolean", float: "number", list: "array"}


def _type(types) -> dict:
    if isinstance(types, tuple):
        names = {_TYPES[t] for t in types}
        return {"type": "number"} if names <= {"integer", "number"} else {"type": sorted(names)}
    return {"type": _TYPES[types]}


#: what a schema can say beyond the type
_EXTRA = {
    ("say", "channel"): {"enum": list(D.CHANNELS)},
    ("say", "text"): {"minLength": 1, "maxLength": SAY_MAX},
    ("gesture", "name"): {"enum": sorted(D.GESTURES)},
    ("party_play", "role"): {"enum": list(D.ROLES)},
    ("party_play", "leader"): {"minLength": 1},
    ("invite", "player"): {"minLength": 1},
    ("trade_open", "player"): {"minLength": 1},
    ("take_break", "min"): {"minimum": 1, "maximum": 120},
    ("shop_open", "kind"): {"enum": list(D.SHOP_KINDS)},
    ("shop_browse", "kind"): {"enum": list(D.SHOP_KINDS)},
    ("shop_open", "minutes"): {"minimum": 1, "maximum": 240},
    ("prefer", "weight"): {"minimum": 0, "maximum": 1},
    ("avoid", "weight"): {"minimum": 0, "maximum": 1},
}


def _args(kind: str, spec: dict) -> dict:
    props = {name: {**_type(types), **_EXTRA.get((kind, name), {})} for name, (types, _) in spec.items()}
    required = [name for name, (_, req) in spec.items() if req]
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def args_schema(kind: str) -> dict:
    if kind == "tune":
        return {"type": "object", "properties": {k: {"type": "number", "minimum": 0} for k in tuning.DEFAULTS},
                "additionalProperties": False, "minProperties": 1}
    if kind in D.MODES:
        return _args(kind, D.MODE_ARGS[kind])
    if kind in D.BIASES:
        return _args(kind, D.BIAS_ARGS)
    if kind in D.ACTIONS:
        return _args(kind, D.ACTIONS[kind])
    raise ValueError(f"unknown kind {kind!r}")


#: the letters of a chat line under :attr:`.config.LLMConfig.say_pattern`: Ukrainian, digits, punctuation (no Latin,
#: no ы/э/ъ/ё; game slang in Latin goes too, the price of the experiment)
SAY_PATTERN = f"^[а-щьюяіїєґА-ЩЬЮЯІЇЄҐʼ'0-9 ,.!?:;()+%-]{{1,{SAY_MAX}}}$"


def chat_line_schema() -> dict:
    """A chat line as ``{"text": ...}`` within :data:`SAY_PATTERN` (``-`` is silence)."""
    return {"type": "object", "required": ["text"], "additionalProperties": False,
            "properties": {"text": {"type": "string", "pattern": SAY_PATTERN}}}


def with_say_pattern(commands: dict) -> dict:
    """``commands`` (of :func:`commands_schema`) whose ``say`` text keeps within :data:`SAY_PATTERN`."""
    import copy  # noqa: PLC0415

    commands = copy.deepcopy(commands)
    for branch in commands["properties"]["commands"]["items"]["oneOf"]:
        if branch["properties"]["kind"].get("const") == "say":
            branch["properties"]["args"]["properties"]["text"]["pattern"] = SAY_PATTERN
    return commands


def command_schema(kind: str) -> dict:
    return {"type": "object",
            "properties": {"kind": {"const": kind}, "args": args_schema(kind), "why": {"type": "string", "minLength": 1}},
            "required": ["kind", "args", "why"], "additionalProperties": False}


def commands_schema(kinds: tuple[str, ...] | list[str] = PLAY_KINDS, max_items: int = 3, min_items: int = 1) -> dict:
    """``{"commands": [min_items..max_items commands]}``, each one of ``kinds``."""
    return {"type": "object", "required": ["commands"], "additionalProperties": False,
            "properties": {"commands": {"type": "array", "minItems": min_items, "maxItems": max_items,
                                        "items": {"oneOf": [command_schema(k) for k in kinds]}}}}


def describe(kinds: tuple[str, ...] | list[str] = PLAY_KINDS) -> str:
    """The commands as lines for a prompt: ``kind {arg: type, arg?: type}``."""
    lines = []
    for kind in kinds:
        if kind == "tune":
            lines.append("tune {<key>: number, ...} keys: " + ", ".join(tuning.DEFAULTS))
            continue
        props = args_schema(kind)
        req = set(props["required"])
        parts = []
        for name, p in props["properties"].items():
            t = "|".join(map(str, p["enum"])) if "enum" in p else (
                p["type"] if isinstance(p["type"], str) else "|".join(p["type"]))
            parts.append(f"{name}{'' if name in req else '?'}: {t}")
        lines.append(f"{kind} {{{', '.join(parts)}}}")
    return "\n".join(lines)
