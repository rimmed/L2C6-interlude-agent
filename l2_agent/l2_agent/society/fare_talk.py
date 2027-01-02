"""
Adena for a teleport, asked for and given in the chat (:class:`FareTalk`): who stands in a town without the fare asks its
party, then two friends, then its clan; who hears it, has plenty and likes to, brings the adena as a gift. By rules, without
the language model; a player's ask is answered like an agent's, and a player's gift is taken like one.

The agents know of one another only what is said: an ask carries the sum and the town, who gives says so, the others then let
it be, and whom two have promised it calls one of them off. What one lacks comes from its own status (``needs_fare``), the
gift is the action ``give_fare`` (both :mod:`l2_agent.mind.fares`). Nobody keeps account of it: who was helped likes the
helper more, that is all.
"""

from __future__ import annotations

import random
import re
import uuid
from dataclasses import dataclass, field
from functools import lru_cache

from ..mind.fares import BUSY, CALLED_OFF, DEAR, FAR, FIGHT, GIVEN, MOST, NEAR, SHARE, town_named
from .favours import Answer
from .haggle import adena_text
from .intents import REFUSE_BELOW
from .router import ME, Routed, called, skeleton

CHANNELS = ("all", "shout", "party", "whisper", "clan", "alliance")
#: the asker: before the first line, and between one line and the next
FIRST_S, NEXT_S = (20.0, 60.0), (100.0, 160.0)
#: so many friends are asked, after that nobody for so long, helped or not
FRIENDS, QUIET_S = 2, (2.5 * 3600, 4 * 3600)
#: a promise is waited for so long; a line may be an answer to an ask so long ago
PROMISE_S, ANSWERS_S = 600.0, 180.0
#: the status may miss the need for a moment (the gift has just come): only after so long it is over
OVER_S = 8.0
#: it stands by the gatekeeper meanwhile, in breaks of so many minutes
BREAK_MIN = 2.0
#: the giver: before one called by its name decides, and before one of all does: so far apart that the first is heard before the
#: next one sets out (if not, the asker calls one of them off)
NAMED_S, ANYBODY_S = (2.0, 6.0), (3.0, 45.0)
#: the same player gets nothing for so long after a gift, and after a refusal one of its own asks is not weighed again so soon
AGAIN_S, DECIDED_S = 6 * 3600.0, 1800.0
#: how a gift that does not end is given up
GIVES_UP_S = 1200.0
#: an ask without a sum
PLAIN = 5_000

_FARE = r"(tp|tepe|telep\w*|port\w*|[gh]k|ceport\w*|dorohu|dorogu|proizd\w*)"
_WANT = r"(ne (vistac\w*|vistacae|hvata\w*)|brakue|pidkin\w*|pidkinte|skin\w*|kin(te|esh|e|i)?|dai(te)?|das(te|i|ish|t)|pozic\w*|dopomoz\w*|viruc\w*|treba|potribno|nema|bez|need|give|lend)"
_MONEY = r"(aden[iuao]?|aden[oa][ium]?\w*|hros\w*|groshe\w*|babla|kosht\w*|kopi\w*|money)"
#: an ask names the way, the wish and the money, in any order
ASKS = tuple(re.compile(rf"\b{p}\b") for p in (_FARE, _WANT))
MONEY = re.compile(rf"\b{_MONEY}\b")
#: ... and is not one who offers, thanks, trades, or asks others
TELLS = re.compile(r"\b(daku\w*|dak|daks|thx|ti dav|lovi|trimai|komu|skilki|vzem\w*|vze|dam|nesu|vidbii?|pozicu|wts|wtb|prodam|kuplu|vts|vtb)\b")
#: "9400", "9 400", "9.4к", "9,4k", "10 тис"
SUM = re.compile(r"(?<![\w.,])(\d{1,3}(?: \d{3})+|\d+(?:[.,]\d+)?)\s*(кк|kk|к|k|тис\w*|лвл|lvl|lv|рів\w*|хв\w*|min|год\w*|шт)?(?![\w])", re.IGNORECASE)
#: "зараз принесу", "підкину": somebody brings it; "ок", "+" alone says so only this soon after the ask
PROMISES = re.compile(r"\b(nesu|prinesu|pidkinu|skinu|kinu|dam|pidi?du|zaraz budu)\b")
AGREES, AGREES_S = re.compile(r"^(ok|oki|okei|zaraz|sek\w*|trimai|lovi|davai|\+)(?![a-z])"), 30.0
THANKS = re.compile(r"\b(daku\w*|dak|daks|spasib\w*)\b")
#: "сорі, не вийшло"
CANNOT = re.compile(r"\bne (viis\w*|vihod\w*|diidu|zmozu|mozu|zaraz|dam)\b|\bsori\b|\bnema\b|\bni\b")

#: "на тп до Гірана": where it wants to go, not where it stands
WHERE_TO = re.compile(r"\b(?:тп|т\.п\.|телепорт\w*|порт|tp)\s+(?:до|в|у|на|to)\s+[\w']+", re.IGNORECASE)
#: one in a fight, in a store or with a trade open waits so long for a better moment (called by its name, all others)
WAITS_S = (30.0, 90.0)

#: how the gift ended -> the words of who had promised it or was called by its name
ENDS = {FIGHT: "fare_busy", BUSY: "fare_busy", DEAR: "fare_poor", FAR: "fare_far"}


def adena_in(text: str) -> int:
    """The sum the line names, 0: none."""
    best = 0
    for number, unit in SUM.findall(text):
        unit, value = unit.lower(), float(number.replace(" ", "").replace(",", "."))
        if unit in ("кк", "kk"):
            value *= 1_000_000
        elif unit in ("к", "k") or unit.startswith("тис"):
            value *= 1000
        elif unit or value < 100:
            continue  # a level, a time, a count
        best = max(best, int(round(value)))
    return best


@lru_cache(maxsize=512)  # the whole clan hears the same line
def asks_fare(text: str) -> int | None:
    """The adena the line asks for a teleport (:data:`PLAIN`: it names no sum); ``None``: it asks for none."""
    s = skeleton(text)
    if not all(p.search(s) for p in ASKS) or TELLS.search(s):
        return None
    amount = adena_in(text)
    return amount or (PLAIN if MONEY.search(s) else None)


def stands_in(text: str) -> str:
    """The town the one who asks stands in, as the line says, ``""``."""
    return town_named(WHERE_TO.sub(" ", text))


@dataclass
class Need:
    """One agent without the fare: whom it asks still, who has promised."""

    link: object
    lack: int
    town: str
    due: float
    #: what is left to ask: (channel, player)
    appeals: list[tuple[str, str]]
    asked_at: float = -1e9
    #: player -> until when it is waited for
    promised: dict[str, float] = field(default_factory=dict)
    #: who has given something
    got: set[str] = field(default_factory=set)
    #: when the status no longer showed it
    over_at: float = 0.0
    break_until: float = 0.0


@dataclass
class Gift:
    """One ask as one agent weighs it."""

    link: object
    routed: Routed
    amount: int
    town: str
    named: bool
    heard: float
    due: float
    refusal: str = ""
    #: the action sent for it
    id: str = ""
    promised: bool = False


class FareTalk:
    """The asks and the gifts of all agents of a society. ``thanks``: the gift raises the attitude here (not in ``--recs``)."""

    def __init__(self, rng: random.Random | None = None, thanks: bool = True):
        self.rng, self.thanks = rng or random.Random(), thanks
        self.needs: dict[str, Need] = {}
        self.gifts: list[Gift] = []
        #: agent -> until when it asks nobody
        self._quiet: dict[str, float] = {}
        #: (agent, player) -> when it gave that one adena, and when it weighed that one's ask
        self._given: dict[tuple[str, str], float] = {}
        self._decided: dict[tuple[str, str], float] = {}

    # -- what is heard ------------------------------------------------------------------------------------------------

    def hears(self, link, e: dict, fellows: set[str], now: float) -> list[Answer] | None:
        """A chat line ``link`` heard: what it does about it at once, ``None``: the line is not for this talk."""
        speaker, channel, text = (str(e.get(k) or "") for k in ("name", "channel", "text"))
        if e.get("own") or not speaker or channel not in CHANNELS:
            return None
        amount = asks_fare(text)
        if amount is None:
            return self._answered(link, speaker, channel, text, now)
        whom = called(text, link.name, link.near | link.party | fellows - {speaker})
        named = channel == "whisper" or whom == link.name
        me = (link.name, speaker)
        if whom is not None and not named or any(g.link is link and g.routed.speaker == speaker for g in self.gifts) \
                or not named and now - self._decided.get(me, -1e9) < DECIDED_S \
                or channel in ("all", "shout") and speaker not in link.near and not named:
            return []
        self._decided = {k: t for k, t in self._decided.items() if now - t < DECIDED_S}
        self._decided[me] = now
        town = stands_in(text)
        refusal = self.refusal(link, speaker, amount, town, named, now)
        if refusal and not named:
            return []
        due = now + self.rng.uniform(*(NAMED_S if named else ANYBODY_S))
        self.gifts.append(Gift(link, Routed(speaker, channel, text, ME, "command"), amount, town, named, now, due, refusal))
        return []

    def _answered(self, link, speaker: str, channel: str, text: str, now: float) -> list[Answer] | None:
        """A line that is no ask: a word to an ask of ours, or of another whom we would help."""
        s, out, ours, need = skeleton(text), [], False, self.needs.get(link.name)
        cannot, sure, agrees = (bool(p.search(s)) for p in (CANNOT, PROMISES, AGREES))
        promises = (sure or agrees) and not cannot and not THANKS.search(s)
        if need is not None and channel in ("party", "clan", "alliance", "whisper") and now - need.asked_at < ANSWERS_S:
            if cannot and (channel == "whisper" or speaker in need.promised):
                need.promised.pop(speaker, None)
                ours = True
            elif promises and (sure or channel == "whisper" or now - need.asked_at < AGREES_S):
                ours = True
                if any(until > now for name, until in need.promised.items() if name != speaker):
                    out.append(self._off(link, speaker))  # one is enough
                else:
                    need.promised[speaker] = now + PROMISE_S
        if promises and channel != "whisper":
            for gift in self.gifts:  # somebody else brings it
                if gift.link is link and not gift.named and not gift.id and gift.routed.speaker != speaker \
                        and gift.routed.channel == channel:
                    gift.due = 0.0
        return out if ours else None

    def event(self, link, e: dict, now: float) -> list[Answer]:
        """A trade of one in need, and how our gifts go."""
        kind, player = e.get("kind"), str(e.get("player") or "")
        need = self.needs.get(link.name)
        if kind == "trade_done" and e.get("done") and e.get("gift") and need is not None and player:
            need.got.add(player)
            need.promised.pop(player, None)
            need.due = max(need.due, now + NEXT_S[0])
            if self.thanks:
                link.state.relations.note(player, "gift")
            return [Answer(link, self._line("whisper", player), "fare_thanks")]
        gift = next((g for g in self.gifts if g.id and g.link is link
                     and (kind == "fare_promised" and player == g.routed.speaker or g.id in (e.get("id"), e.get("command_id")))), None)
        if gift is None:
            return []
        if kind == "fare_promised":
            first, gift.promised = not gift.promised, True
            return [Answer(link, gift.routed, "fare_yes")] if first else []
        if kind not in ("directive_done", "directive_failed", "directive_replaced") and not (kind == "ack" and not e.get("ok")):
            return []
        self.gifts.remove(gift)
        note = str(e.get("note") or "")
        if kind == "directive_done" and note.startswith(GIVEN):
            self._given = {k: t for k, t in self._given.items() if now - t < AGAIN_S}
            self._given[link.name, gift.routed.speaker] = now
            return []
        if note.startswith(CALLED_OFF) or not (gift.promised or gift.named):
            return []
        return [Answer(link, gift.routed, next((key for end, key in ENDS.items() if note.startswith(end)), "fare_cannot"))]

    # -- who gives ----------------------------------------------------------------------------------------------------

    def refusal(self, link, speaker: str, amount: int, town: str, named: bool, now: float) -> str:
        """Why it does not give (a key of the bank); ``""``: it does."""
        attitude = link.state.relations.attitude(speaker)
        if link.status.get("dead"):
            return "dead"
        if attitude < REFUSE_BELOW:
            return "refuse_angry"
        if now - self._given.get((link.name, speaker), -1e9) < AGAIN_S:
            return "fare_lately"
        if link.name in self.needs or amount > min(float(link.status.get("adena") or 0) * SHARE, MOST):
            return "fare_poor"
        if not self._near(link, speaker) and not self._goes(link, speaker, town):
            return "fare_far"
        return "" if self.rng.random() < self.likes_to(link, speaker, attitude, named) else "fare_no"

    @staticmethod
    def busy(link) -> str:
        return "fare_busy" if link.situation.fight or link.status.get("store") or link.status.get("trade") \
            or link.status.get("dead") else ""

    @staticmethod
    def _near(link, player: str) -> bool:
        return player in link.near or any(m.get("name") == player and (m.get("distance") if m.get("distance") is not None else 1e9)
                                          <= NEAR for m in link.status.get("party") or [])

    @staticmethod
    def _goes(link, player: str, town: str) -> bool:
        """Whether it may go there for it at all; what the way costs, the mind sees."""
        status = link.status
        if status.get("party_leader") == "me" or status.get("raid") or status.get("rooms") or (status.get("rift") or {}).get("where"):
            return False  # the party would follow, or stand without it
        return bool(town) or any(m.get("name") == player and m.get("in_town") for m in status.get("party") or [])

    @staticmethod
    def likes_to(link, player: str, attitude: float, named: bool) -> float:
        """The chance that it gives."""
        trait = link.talker.trait
        chance = -0.1 + 0.7 * trait("agreeableness") + 0.6 * attitude + (0.1 if named else 0.0)
        if player in link.party:
            chance += 0.1 + 0.3 * trait("teamplay")
        return min(max(chance, 0.02), 0.95)

    # -- what is done -------------------------------------------------------------------------------------------------

    def step(self, links: list, now: float) -> list[Answer]:
        out = []
        for link in links:
            if link.talker is not None and now - float(link.status.get("time") or now) < 60.0:
                out += self._asks(link, now)
        return out + self._gives(now)

    def _asks(self, link, now: float) -> list[Answer]:
        """The side of one that lacks the fare."""
        status, need = link.status, self.needs.get(link.name)
        wants = status.get("needs_fare")
        if not wants:
            if need is None:
                return []
            need.over_at = need.over_at or now
            if now - need.over_at < OVER_S:
                return []
            del self.needs[link.name]  # a gift, a sale, or it walks
            if need.asked_at > 0:
                self._quiet[link.name] = now + self.rng.uniform(*QUIET_S)
            return [self._off(link, name) for name, until in need.promised.items() if until > now]
        if need is None:
            if now < self._quiet.get(link.name, 0.0):
                return []
            need = self.needs[link.name] = Need(link, 0, "", now + self.rng.uniform(*FIRST_S), self._appeals(link))
        need.lack, need.town, need.over_at = int(wants["lack"]), str(wants.get("town") or ""), 0.0
        if link.situation.fight or status.get("store") or status.get("trade"):
            return []
        need.promised = {name: until for name, until in need.promised.items() if until > now}
        if need.promised or now < need.due:
            return self._stands(need, now) if need.asked_at > 0 else []
        need.appeals = [(c, to) for c, to in need.appeals if c != "party" or link.party]
        if not need.appeals:
            del self.needs[link.name]
            self._quiet[link.name] = now + self.rng.uniform(*QUIET_S)
            return []
        channel, to = need.appeals.pop(0)
        need.asked_at, need.due = now, now + self.rng.uniform(*NEXT_S)
        out = [Answer(link, self._line(channel, to), "fare_ask" if need.town else "fare_ask_here",
                      args={"lack": adena_text(need.lack), "town": need.town})]
        gate = wants.get("gate")
        if gate and not need.break_until:  # where who brings it looks for it
            out.append(Answer(link, self._line(channel, to), command=self._command(
                "go_to", {"x": int(gate[0]), "y": int(gate[1]), "z": int(gate[2])}, "waits for the fare by the gatekeeper")))
        return out + self._stands(need, now)

    def _stands(self, need: Need, now: float) -> list[Answer]:
        """It waits where it has said it stands; who plays in a party goes by the party's word."""
        if need.link.party or now < need.break_until:
            return []
        need.break_until = now + BREAK_MIN * 60.0
        return [Answer(need.link, self._line("whisper", ""), command=self._command(
            "take_break", {"min": BREAK_MIN}, "waits for the fare"))]

    def _appeals(self, link) -> list[tuple[str, str]]:
        out = [("party", "")] if link.party else []
        relations = link.state.relations
        friends = sorted(relations.friends() - link.party - {link.name}, key=relations.attitude, reverse=True)
        out += [("whisper", name) for name in friends[:FRIENDS]]
        return out + ([("clan", "")] if (link.status.get("clan") or {}).get("name") else [])

    def _gives(self, now: float) -> list[Answer]:
        """The side of those that were asked."""
        out, left = [], []
        for gift in self.gifts:
            if gift.id:
                if now - gift.heard < GIVES_UP_S:
                    left.append(gift)
            elif not gift.due:
                pass  # another one brings it
            elif now < gift.due:
                left.append(gift)
            else:
                busy = self.busy(gift.link)
                if busy and not gift.refusal and now - gift.heard < WAITS_S[not gift.named]:
                    left.append(gift)
                    continue
                refusal = gift.refusal or busy
                if refusal:
                    if gift.named:
                        out.append(Answer(gift.link, gift.routed, refusal))
                    continue
                command = self._command("give_fare", {"player": gift.routed.speaker, "amount": gift.amount,
                                                      **({"town": gift.town} if gift.town else {})},
                                        f"{gift.routed.speaker} lacks the fare")
                gift.id = command["id"]
                out.append(Answer(gift.link, gift.routed, command={**command, "ttl": 120}))
                left.append(gift)
        self.gifts = left
        return out

    def _off(self, link, player: str) -> Answer:
        return Answer(link, self._line("whisper", player), "fare_off")

    @staticmethod
    def _line(channel: str, player: str) -> Routed:
        """A line of its own, as if it answered one."""
        return Routed(player, channel, "", ME, "command")

    @staticmethod
    def _command(kind: str, args: dict, why: str) -> dict:
        return {"id": f"s{uuid.uuid4().hex[:12]}", "kind": kind, "args": args, "why": why}
