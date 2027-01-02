"""
What the mind asked the character to do: directives and the book that keeps them.

A directive is one of three sorts:

* a **mode** the character keeps until another one comes or its time runs out: ``hold`` (stay at the spot, defend,
  rest; the default), ``party_play`` (follow a leader and fight with the party), ``lead`` (lead the party: pick the
  monsters, wait for the healer) and ``free`` (the utility AI plays as without a mind);
* a **bias** of the utility AI's options in ``free`` mode: ``prefer`` / ``avoid`` a kind of step;
* an **action** done once at the next safe moment: ``go_to``, ``invite``, ``sit``, ``trade_open``, ... A long step
  breaks off for it (:meth:`DirectiveBook.interrupt`).

Every command carries ``why``: the reason the planner gave, kept with the decision in the data set.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field, replace

from ..raid.book import boss as raid_boss

MODES = ("hold", "party_play", "lead", "free")
BIASES = ("prefer", "avoid")
#: what the status shows as the play while the character sits because a member asked for a rest
ASKED_REST = "rests (asked)"
#: action -> its arguments: name -> (type, required)
#: arguments the society's own code gives, not shown to a model
INTERNAL = {("say", "missing"), ("lead", "raid"), ("party_play", "raid"), ("lead", "rift"), ("party_play", "rift"), ("travel", "rift"),
            ("buff_player", "volunteer")}
ACTIONS: dict[str, dict[str, tuple[type | tuple, bool]]] = {
    "go_to": {"player": (str, False), "x": (int, False), "y": (int, False), "z": (int, False), "town": (bool, False)},
    "invite": {"player": (str, True), "distribution": (int, False)},
    "accept_invite": {},
    "decline_invite": {},
    "leave_party": {},
    "trade_open": {"player": (str, True)},
    "trade_add": {"item_id": (int, True), "count": (int, False)},
    "trade_confirm": {},
    "trade_cancel": {},
    "trade_answer": {"accept": (bool, True)},
    "attack": {"target_id": (int, True)},
    # in a catacomb or necropolis: the room to clear next, one of the status' ``rooms`` (others are refused)
    "choose_room": {"room": (int, True)},
    "sit": {},
    # sit until the whole party has HP and MP again, or somebody says to go on
    "rest": {},
    "stand": {},
    "gesture": {"name": (str, True)},
    "take_break": {"min": ((int, float), True)},
    "use_item": {"item_id": (int, True)},
    # a healer's buffs for a player near that is not of the party; volunteer: leaves it to another who is at it already
    "buff_player": {"player": (str, True), "volunteer": (bool, False)},
    "recommend": {"player": (str, True), "reason": (str, False)},
    # adena for a teleport, a gift (l2_agent.mind.fares); town: where the player has said it stands
    "give_fare": {"player": (str, True), "amount": (int, True), "town": (str, False)},
    "auto_shots": {},
    "town": {},
    "shop": {},
    "resupply": {},
    # before a hunt: look the bag over and buy what is short (l2_agent.huntcheck); trip: go to a town for it
    "prepare": {"dungeon": (bool, False), "minutes": ((int, float), False), "trip": (bool, False)},
    # to a hunting place by its name ("Ruins of Agony"), as the party's leader wrote it; level: whose monsters
    # leader: who is followed past the monsters on the way; alone: whether it may pass them by itself
    # part: the hunt of the clan's quest the party goes to (l2_agent.clan.ambition.GROUNDS), all the way together
    "travel": {"place": (str, True), "level": (int, False), "leader": (str, False), "alone": (bool, False), "elsewhere": (bool, False), "part": (str, False),
               "raid": (int, False),  # raid: to the meeting place by that raid boss
               "rift": (bool, False)},  # rift: into the waiting room of the Dimensional Rift
    # to a raid boss to see whether it stands there; it stays where it looked from (l2_agent.raid.scout)
    "scout": {"raid": (int, True)},
    # somebody told of a raid boss: state is alive, killed or gone
    "raid_news": {"raid": (int, True), "state": (str, True), "who": (str, False)},
    "log_out": {},
    "say": {"channel": (str, True), "text": (str, True), "to": (str, False),
            "missing": (dict, False)},  # effect -> seconds: dropped if every one has more left by the time it is typed
    # the market (l2_agent.market): items of shop_open are [{item_id, count, price}]; without them a sell store puts
    # up what the loot decisions gave to the own store
    "shop_open": {"kind": (str, True), "items": (list, False), "title": (str, False), "minutes": ((int, float), False)},
    "shop_close": {},
    # its craft store, with the fee agreed on in the chat for the thing ``item_id``
    "shop_craft": {"item_id": (int, False), "fee": (int, False), "player": (str, False), "minutes": ((int, float), False)},
    "shop_browse": {"kind": (str, False)},
    "shop_buy": {"seller": (str, True), "item_id": (int, True), "count": (int, False), "max_price": (int, False)},
    "shop_sell_to": {"buyer": (str, True), "item_id": (int, True), "count": (int, False), "min_price": (int, False)},
    "deposit": {"item_ids": (list, False)},
    # a store left in the game and out (the end of the session); without items: the loot worth an offline store
    # a deal agreed in the chat: give / take are [{item_id, count}], adena as item 57; window to window
    "deal": {"player": (str, True), "give": (list, False), "take": (list, False), "wait_s": ((int, float), False),
             "town": (str, False), "place": (str, False)},
    # to the market square of a town (Gludin, Gludio, Dion, Giran; the nearest one without a name)
    "to_market": {"town": (str, False)},
    "offline_shop": {"kind": (str, False), "items": (list, False), "title": (str, False)},
    # the loot the character's own way (market.LootDisposition): buy stores, warehouse, merchant, own store if ``store``
    "dispose_loot": {"store": (bool, False), "minutes": ((int, float), False)},
    # the Seven Signs (l2_agent.signs): step is look, join, contribute, exchange, reward, aa, hunt or mammon; join
    # may name the side (dawn / dusk) and the seal (1 Avarice, 2 Gnosis, 3 Strife), a hunt its minutes
    "signs": {"step": (str, True), "cabal": (str, False), "seal": (int, False), "minutes": ((int, float), False)},
    # the Dimensional Rift (l2_agent.rift): step is go (to its waiting room), enter (the leader; the tier of its level
    # without one), change (the room), give_up (the party back into the waiting room) or home (to the town)
    "rift": {"step": (str, True), "tier": (int, False)},
    # the clan (l2_agent.clan). clan_invite: a player in sight, into a unit (0 the clan, -1 its academy); clan_answer:
    # the open invitation; clan_rank: grade 1 (deputy) .. 5 (member); clan: a step of the clan's desk (create,
    # ranks, level_up, give, bring, bank, skills, academy, guard, knights, halls, bid, ally, own), steer: the leader's wishes
    "clan_invite": {"player": (str, True), "unit": (int, False)},
    "clan_answer": {"accept": (bool, True)},
    "clan_leave": {"reason": (str, False)},
    "clan_expel": {"player": (str, True)},
    "clan_rank": {"player": (str, True), "grade": (int, True)},
    "ally_invite": {"player": (str, True)},
    "ally_answer": {"accept": (bool, True)},
    "clan": {"step": (str, True), "name": (str, False), "adena": (int, False)},
    "clan_call": {"kind": (str, True), "amount": (int, True), "level": (int, True), "item": (int, False)},
    "clan_put": {"what": (str, False)},
    "clan_errand": {"quest": (int, True), "part": (str, True), "monster": (int, False), "x": (int, False), "y": (int, False)},
    "clan_steer": {"recruit": (bool, False), "min_level": (int, False), "goal": (str, False)},
    "cancel": {"id": (str, True)},
}
MODE_ARGS: dict[str, dict[str, tuple[type | tuple, bool]]] = {
    "hold": {"x": (int, False), "y": (int, False), "z": (int, False)},
    "party_play": {"leader": (str, True), "role": (str, False), "healer": (str, False),
                   "raid": (int, False), "rift": (int, False)},
    "lead": {"healer": (str, False), "x": (int, False), "y": (int, False), "z": (int, False),
             "radius": ((int, float), False), "raid": (int, False), "rift": (int, False)},
    "free": {},
}
BIAS_ARGS = {"step": (str, True), "weight": ((int, float), False)}
ROLES = ("tank", "dps", "support", "healer", "spoiler")
#: RequestSocialAction takes only 2..13: the server kicks the character for any other id (14 was "sad")
GESTURES = {"greet": 2, "victory": 3, "advance": 4, "no": 5, "yes": 6, "bow": 7, "unaware": 8, "wait": 9,
            "laugh": 10, "think": 11, "applause": 12, "dance": 13}
CHANNELS = ("all", "party", "whisper", "shout", "trade", "clan", "alliance")
#: how long a directive lasts by default (seconds): an action that could not be done by then is dropped
DEFAULT_TTL = {"mode": 0.0, "bias": 1800.0, "action": 120.0}
#: how much a bias moves an option: prefer multiplies by (1 + w) and adds 0.15 w, avoid multiplies by (1 - 0.8 w)
PREFER_GAIN, AVOID_CUT = 0.15, 0.8

_ids = itertools.count(1)


class CommandError(ValueError):
    """A command the agent cannot take."""


@dataclass
class Directive:
    """One thing the mind asked for."""

    id: str
    kind: str
    args: dict = field(default_factory=dict)
    why: str = ""
    #: seconds it lasts, 0: until another one replaces it
    ttl: float = 0.0
    created: float = field(default_factory=time.time)
    #: active, done, failed, expired, replaced, cancelled
    state: str = "active"
    note: str = ""

    @property
    def sort(self) -> str:
        return "mode" if self.kind in MODES else "bias" if self.kind in BIASES else "action"

    def expired(self, now: float) -> bool:
        return self.ttl > 0 and now - self.created > self.ttl

    def brief(self) -> dict:
        return {"id": self.id, "kind": self.kind, "args": self.args, "why": self.why, "state": self.state,
                "age_s": round(time.time() - self.created, 1), **({"ttl": self.ttl} if self.ttl else {})}


def _check_args(kind: str, args: dict, spec: dict) -> dict:
    unknown = set(args) - set(spec)
    if unknown:
        raise CommandError(f"{kind}: unknown argument(s) {sorted(unknown)}")
    for name, (types, required) in spec.items():
        if name not in args:
            if required:
                raise CommandError(f"{kind}: '{name}' is required")
            continue
        value = args[name]
        if types is int and isinstance(value, float) and value.is_integer():
            args[name] = value = int(value)
        if isinstance(value, bool) and types is not bool and bool not in (types if isinstance(types, tuple) else ()):
            raise CommandError(f"{kind}: '{name}' must be {types}")
        if not isinstance(value, types):
            raise CommandError(f"{kind}: '{name}' must be {getattr(types, '__name__', types)}")
    return args


SHOP_KINDS = ("sell", "buy")


def _check_shop(args: dict) -> None:
    if args["kind"] not in SHOP_KINDS:
        raise CommandError(f"shop_open: kind is one of {SHOP_KINDS}")
    items = args.get("items")
    if args["kind"] == "buy" and not items:
        raise CommandError("shop_open: a buy store needs items")
    for item in items or []:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), int) and item[k] > 0
                                                 for k in ("item_id", "count", "price")):
            raise CommandError("shop_open: items are [{item_id, count, price}] with numbers over 0")
    if not 0 < args.get("minutes", 20) <= 240:
        raise CommandError("shop_open: 0-240 minutes")


def _check_deal(args: dict) -> None:
    for side in ("give", "take"):
        for item in args.get(side) or []:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), int) and item[k] > 0 for k in ("item_id", "count")):
                raise CommandError(f"deal: {side} is [{{item_id, count}}] with numbers over 0")


def parse_command(command: dict) -> Directive:
    """A command line of ``commands.jsonl`` as a directive; :class:`CommandError` when it is wrong."""
    if not isinstance(command, dict):
        raise CommandError("a command is a JSON object")
    kind = command.get("kind")
    args = dict(command.get("args") or {})
    why = str(command.get("why") or "").strip()
    if not why:
        raise CommandError("every command needs 'why'")
    if kind in MODES:
        _check_args(kind, args, MODE_ARGS[kind])
        if kind == "party_play":
            if args.get("role") and args["role"] not in ROLES:  # not given: the one of the class
                raise CommandError(f"party_play: role is one of {ROLES}")
        if "raid" in args and raid_boss(args["raid"]) is None:
            raise CommandError(f"{kind}: raid is the npc id of a raid boss")
        if "rift" in args and not 1 <= args["rift"] <= 6:
            raise CommandError(f"{kind}: rift is a tier of the Dimensional Rift, 1 to 6")
        if kind in ("hold", "lead") and any(k in args for k in "xyz") and not all(k in args for k in "xy"):
            raise CommandError(f"{kind}: give x and y together")
    elif kind in BIASES:
        _check_args(kind, args, BIAS_ARGS)
    elif kind in ACTIONS:
        _check_args(kind, args, ACTIONS[kind])
        if "raid" in args and raid_boss(args["raid"]) is None:
            raise CommandError(f"{kind}: raid is the npc id of a raid boss")
        if kind == "go_to" and not (args.get("player") or args.get("town") or ("x" in args and "y" in args)):
            raise CommandError("go_to: give player, x/y(/z) or town")
        if kind == "say" and args["channel"] not in CHANNELS:
            raise CommandError(f"say: channel is one of {CHANNELS}")
        if kind == "say" and args["channel"] == "whisper" and not args.get("to"):
            raise CommandError("say: a whisper needs 'to'")
        if kind == "say" and not 0 < len(args["text"]) <= 300:
            raise CommandError("say: 1-300 characters")
        if kind == "gesture" and args["name"] not in GESTURES:
            raise CommandError(f"gesture: one of {sorted(GESTURES)}")
        if kind == "take_break" and not 0 < args["min"] <= 120:
            raise CommandError("take_break: 0-120 minutes")
        if kind == "shop_open":
            _check_shop(args)
        if kind == "deal":
            _check_deal(args)
        if kind == "offline_shop":
            _check_shop({"kind": "sell", **args})
        if kind == "shop_browse" and args.get("kind", "sell") not in SHOP_KINDS:
            raise CommandError(f"shop_browse: kind is one of {SHOP_KINDS}")
        if kind == "deposit" and not all(isinstance(i, int) for i in args.get("item_ids", [])):
            raise CommandError("deposit: item_ids are numbers")
    else:
        raise CommandError(f"unknown kind {kind!r}")
    directive = Directive(str(command.get("id") or f"d{int(time.time())}-{next(_ids)}"), kind, args, why)
    ttl = command.get("ttl")
    directive.ttl = float(ttl) if isinstance(ttl, (int, float)) and ttl > 0 else DEFAULT_TTL[directive.sort]
    return directive


class DirectiveBook:
    """The directives in force: one mode, the biases, the actions waiting to be done."""

    def __init__(self):
        self.mode = Directive("default", "hold", {}, "no directive yet: stay and wait for the others")
        self.biases: list[Directive] = []
        self.actions: list[Directive] = []
        #: finished ones, newest last (for the status and the history)
        self.closed: list[Directive] = []
        #: goes up with every new mode: a step under way compares it with the one it started with
        self.generation = 0

    def add(self, directive: Directive) -> list[Directive]:
        """Take a directive; what it replaced or cancelled."""
        gone: list[Directive] = []
        if directive.kind == "cancel":
            for d in [*self.biases, *self.actions, self.mode]:
                if d.id == directive.args["id"]:
                    gone.append(self._close(d, "cancelled"))
            self.biases = [d for d in self.biases if d.state == "active"]
            self.actions = [d for d in self.actions if d.state == "active"]
            if self.mode.state != "active":
                self.mode = Directive("default", "hold", {}, "the mode was cancelled")
                self.generation += 1
            self._close(directive, "done")
        elif directive.sort == "mode":
            gone.append(self._close(self.mode, "replaced"))
            self.mode = directive
            self.generation += 1
        elif directive.sort == "bias":
            for d in self.biases:
                if d.args.get("step") == directive.args["step"]:
                    gone.append(self._close(d, "replaced"))
            self.biases = [d for d in self.biases if d.state == "active"] + [directive]
        else:
            self.actions.append(directive)
        return [d for d in gone if d.id != "default"]

    def _close(self, directive: Directive, state: str, note: str = "") -> Directive:
        if directive.state == "active":
            directive.state, directive.note = state, note
            self.closed.append(directive)
            del self.closed[:-50]
        return directive

    def finish(self, directive: Directive, ok: bool, note: str = "") -> Directive:
        return self._close(directive, "done" if ok else "failed", note)

    def expire(self, now: float) -> list[Directive]:
        """Drop what ran out of time; the dropped ones."""
        gone = [d for d in [*self.biases, *self.actions] if d.expired(now)]
        if self.mode.expired(now):
            gone.append(self.mode)
        for d in gone:
            self._close(d, "expired")
        self.biases = [d for d in self.biases if d.state == "active"]
        self.actions = [d for d in self.actions if d.state == "active"]
        if self.mode.state != "active":
            self.mode = Directive("default", "hold", {}, "the last mode ran out")
            self.generation += 1
        return gone

    def next_action(self) -> Directive | None:
        return self.actions.pop(0) if self.actions else None

    def interrupt(self, generation: int) -> bool:
        """A step started under ``generation`` should stop now: a new mode, or an action waits."""
        return generation != self.generation or bool(self.actions)

    def bias(self, options: list) -> list:
        """
        The options (objects with ``step`` and ``score``) with the prefer / avoid biases applied.

        A wish to hunt does not pass the quest of the class when the character itself puts that first. 2027-01-01: with
        "prefer hunt" one hunted from level 19 to 24 beside its open quest, and each time that looked like its own choice.
        """
        career = max((o.score for o in options if o.step and o.step[0] in ("career", "change")), default=None)
        out = []
        for option in options:
            score = option.score
            for d in self.biases:
                if option.step and option.step[0] == d.args["step"]:
                    w = float(d.args.get("weight", 1.0))
                    score = score * (1.0 + w) + PREFER_GAIN * w if d.kind == "prefer" else score * max(0.0, 1.0 - AVOID_CUT * w)
            if career is not None and option.step and option.step[0] in ("hunt", "quest") and option.score < career <= score:
                score = max(career - 0.1, option.score)  # the mood shakes the scores a little
            out.append(replace(option, score=min(score, 1.0)) if score != option.score else option)
        return out

    def active(self) -> list[Directive]:
        return [self.mode, *self.biases, *self.actions]

    def current_id(self) -> str:
        return self.mode.id
