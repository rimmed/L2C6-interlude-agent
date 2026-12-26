"""
A request from the chat (:class:`~.router.Intent`) as the commands of the mind's port (:mod:`l2_agent.mind.directives`)
and the key of the line the character answers with (:mod:`.talker` words it).

Who may ask: the party and the friends; a stranger's request gets a polite no, and so does a player the character is
angry with (:class:`~.memory.Relations`). A request the character cannot do (shots it has too few of, buffs of a
fighter) is answered without a command.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..roles import heals, role_of
from ..mind.directives import MODES
from ..talk.situation import ChatSituation
from .buffs import KINDS
from .router import HAS_BUFF, Intent, Routed, skeleton

#: Soulshot D-grade, how many a gift is, and how many the character keeps for itself
SOULSHOT_D = 1463
SHOTS_GIFT, SHOTS_KEEP = 500, 1000
#: what a "випий банку" asks for -> the potions, best first (Greater Swift Attack, Potion of Alacrity, then the run
#: speed ones; Greater / normal / Lesser Healing; Mana Potion, Mana Drug)
DRINKS = {"haste": (1375, 735, 1374, 734), "heal": (1539, 1061, 1060), "mana": (728, 726)}
DRINK_WORDS = {"haste": "хасту", "heal": "хілку", "mana": "ману"}
#: monsters within this distance: the room is not cleared yet (the party play's room_radius)
ROOM_S = 1800
#: below this attitude a request is refused
REFUSE_BELOW = -0.4


#: this close to the asker is beside it
NEAR = 250
#: how far from where it was told to lead a damage dealer looks for monsters in the field
FIELD_RADIUS = 3000


def gives_buffs(player: str, status: dict) -> bool:
    """Whether the player of the party gives buffs, songs or dances."""
    givers = frozenset().union(*(k.givers for k in KINDS))
    return any(m.get("name") == player and m.get("class_id") in givers for m in status.get("party") or [])


def asks_which_buff(routed: Routed, status: dict) -> bool:
    """Whether the line asks which buff is missing: from a support also "є баф?", which is a request of the others."""
    if routed.intent is None or routed.intent.name not in ("which_buff", "buff"):
        return False
    return routed.intent.name == "which_buff" or gives_buffs(routed.speaker, status) \
        and any(re.search(p, skeleton(routed.text)) for p in HAS_BUFF)


def leads_without_tank(status: dict, speaker: str) -> bool:
    """
    Whether in the field we are the one of a party without a tank to lead when ``speaker`` asks for it: one of the
    damage dealers. In a dungeon the keeper of the rooms says who leads.
    """
    if not status.get("party") or status.get("rooms"):
        return False
    others = [m["name"] for m in status["party"] if m.get("name") != speaker and m.get("class_id") is not None
              and role_of(int(m["class_id"])) not in ("tank", "healer")]
    return all((status.get("name") or "") <= name for name in others)


def near(player: str, status: dict) -> bool:
    """Whether the player of the party stands beside us."""
    return any(m.get("name") == player and m.get("distance") is not None and m["distance"] <= NEAR
               for m in status.get("party") or [])


@dataclass
class Plan:
    """What the character does about a request: port commands (in order) and the key of its answer."""

    commands: list[dict] = field(default_factory=list)
    answer: str = "ok"
    args: dict = field(default_factory=dict)  # for the answer's words, e.g. {"count": 500}
    #: commands sent only when the agent reports this event (a trade window opens before items go in)
    then_on: str = ""
    then: list[dict] = field(default_factory=list)
    #: commands sent when nothing fights us any more and the asker is near
    then_quiet: list[dict] = field(default_factory=list)


class IntentMapper:
    """Requests -> port commands for one character."""

    def plan(self, intent: Intent, speaker: str, status: dict, trusted: bool, attitude: float = 0.0) -> Plan:
        """
        What to do about ``intent`` of ``speaker``; ``status`` is the agent's ``status.json``. A dead one takes only a
        new way to play, for when it is up again.
        """
        plan = self._plan(intent, speaker, status, trusted, attitude)
        if status.get("dead") and trusted and not plan.answer.startswith("refuse"):
            return Plan([c for c in plan.commands if c["kind"] in MODES], "dead" if plan.answer else "")
        return plan

    def _plan(self, intent: Intent, speaker: str, status: dict, trusted: bool, attitude: float) -> Plan:
        if not trusted:
            return Plan(answer="refuse_stranger")
        if attitude < REFUSE_BELOW:
            return Plan(answer="refuse_angry")
        why = f"{speaker} asked in the chat: {intent.name}"
        role = role_of(int(status.get("class_id") or 0))
        mode = (status.get("step") or ["", ""])[-1]
        healer = next((m["name"] for m in status.get("party") or [] if heals(m)), "")
        n = intent.name

        def cmd(kind: str, **args) -> dict:
            return {"kind": kind, "args": args, "why": why}

        if n == "follow":
            return Plan([cmd("party_play", leader=speaker, role=role)], "follow")
        if n == "come":
            if ChatSituation.of_status(status).fight:  # first the monster that is on us
                return Plan(answer="come_after", then_quiet=[cmd("go_to", player=speaker)])
            return Plan([cmd("go_to", player=speaker)], "come")
        if n == "gather" or n == "buff" and gives_buffs(speaker, status):
            # "реген та баф", or the support's "баф": beside it, and down when nothing is on us
            down = [cmd("rest")]  # also who sits already: until all are whole, not until its own rest is over
            if near(speaker, status):  # there already: no word of coming
                fight = ChatSituation.of_status(status).fight
                return Plan(answer="ok" if status.get("sitting") else "sit_after" if fight else "sit", then_quiet=down)
            return Plan([cmd("go_to", player=speaker)],
                        "gather_buff" if n == "buff" or intent.args.get("buff") else "gather", then_quiet=down)
        if n == "wait":
            return Plan([cmd("hold")], "wait")
        if n == "sit":
            if ChatSituation.of_status(status).fight:
                return Plan(answer="sit_after", then_quiet=[cmd("sit")])
            return Plan([cmd("sit")], "sit")
        if n == "stand":
            return Plan([cmd("stand")], "stand")
        if n == "stay" and status.get("rooms"):
            return Plan(answer="")  # the keeper of the rooms hears it and answers
        if n in ("pull", "stay"):
            if role != "tank":
                # behind the tank, which is not always who has the party's crown
                tank = next((m["name"] for m in status.get("party") or []
                             if m.get("class_id") is not None and role_of(int(m["class_id"])) == "tank"), None)
                leader = tank or status.get("party_leader")
                if tank and mode == "party_play" and not any(
                        (d.get("args") or {}).get("leader") == tank for d in status.get("directives") or []):
                    return Plan([cmd("party_play", leader=tank, role=role)], "")  # it followed the one who led the way
                if mode == "hold" and leader not in (None, "", "me"):  # stopped by a "стій": back behind the leader
                    return Plan([cmd("party_play", leader=leader, role=role)], "")
                if role != "healer" and not tank and leads_without_tank(status, speaker):
                    # no tank to go behind: "іди за мною", and at the monsters "веди" (2026-12-26: the mage stood by the
                    # healer for five minutes, "веди" was the tank's business)
                    if mode == "lead":
                        return Plan(answer="already")
                    return Plan([cmd("lead", healer=healer or speaker, radius=FIELD_RADIUS)], "pull")
                return Plan(answer="" if status.get("party") else "not_my_role")
            if mode == "lead":
                return Plan(answer="already")
            return Plan([cmd("lead", healer=healer or speaker)], "pull")
        if n == "give_shots":
            have = int((status.get("items") or {}).get("soulshot_d") or 0)
            if have - SHOTS_GIFT < SHOTS_KEEP:
                return Plan(answer="few_shots", args={"count": have})
            return Plan([cmd("trade_open", player=speaker)], "give_shots", {"count": SHOTS_GIFT}, "trade_changed",
                        [cmd("trade_add", item_id=SOULSHOT_D, count=SHOTS_GIFT), cmd("trade_confirm")])
        if n in ("buff", "heal"):
            return Plan(answer="ok" if role == "healer" else "not_my_role")
        if n == "drink":
            what = intent.args.get("what", "")
            if not what:
                return Plan(answer="drink_which")
            potions = (status.get("items") or {}).get("potions") or {}
            item = next((i for i in DRINKS[what] if int(potions.get(str(i), 0)) > 0), None)
            if item is None:
                return Plan(answer="no_potion", args={"what": DRINK_WORDS[what]})
            return Plan([cmd("use_item", item_id=item)], "drink", {"what": DRINK_WORDS[what]})
        if n == "deeper":
            # the party moves with the one who leads the way (the healer: the tank goes after it); a room not cleared
            # yet is finished first
            busy = (status.get("play") or "") in ("fight", "spoil") or any(
                (m.get("distance") or 1e9) <= ROOM_S for m in status.get("monsters") or [])
            return Plan(answer="deeper_finish" if busy else "deeper_go")
        if n == "to_town":
            return Plan([cmd("town")], "to_town")
        if n == "invite":
            if status.get("party") and status.get("party_leader") not in ("me", None, ""):
                return Plan(answer="not_leader")
            return Plan([cmd("invite", player=speaker)], "invite")
        if n == "leave":
            return Plan([cmd("leave_party")], "leave")
        if n == "assist":
            return Plan(answer="ok")  # the party play guards the leader and takes its monsters already
        return Plan(answer="unknown")
