"""
A request from the chat (:class:`~.router.Intent`) as the commands of the mind's port (:mod:`l2_agent.mind.directives`)
and the key of the line the character answers with (:mod:`.talker` words it).

Who may ask: the party and the friends; a stranger's request gets a polite no, and so does a player the character is
angry with (:class:`~.memory.Relations`). A request the character cannot do (shots it has too few of, buffs of a
fighter) is answered without a command.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .router import Intent

#: classes whose party role is the healer / the tank (the rest deal damage); the spoiler is a dwarf of the Scavenger line
HEALERS = {15, 16, 29, 30, 42, 43, 97, 105, 112}
TANKS = {4, 5, 6, 19, 20, 32, 33, 90, 91, 99, 106}
SPOILERS = {54, 55, 117}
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


def role_of(class_id: int) -> str:
    """The party role of a class: ``healer``, ``tank``, ``spoiler`` or ``dps``."""
    if class_id in HEALERS:
        return "healer"
    if class_id in TANKS:
        return "tank"
    return "spoiler" if class_id in SPOILERS else "dps"


@dataclass
class Plan:
    """What the character does about a request: port commands (in order) and the key of its answer."""

    commands: list[dict] = field(default_factory=list)
    answer: str = "ok"
    args: dict = field(default_factory=dict)  # for the answer's words, e.g. {"count": 500}
    #: commands sent only when the agent reports this event (a trade window opens before items go in)
    then_on: str = ""
    then: list[dict] = field(default_factory=list)


class IntentMapper:
    """Requests -> port commands for one character."""

    def plan(self, intent: Intent, speaker: str, status: dict, trusted: bool, attitude: float = 0.0) -> Plan:
        """What to do about ``intent`` of ``speaker``; ``status`` is the agent's ``status.json``."""
        if not trusted:
            return Plan(answer="refuse_stranger")
        if attitude < REFUSE_BELOW:
            return Plan(answer="refuse_angry")
        why = f"{speaker} asked in the chat: {intent.name}"
        role = role_of(int(status.get("class_id") or 0))
        mode = (status.get("step") or ["", ""])[-1]
        healer = next((m["name"] for m in status.get("party") or [] if int(m.get("class_id") or 0) in HEALERS), "")
        n = intent.name

        def cmd(kind: str, **args) -> dict:
            return {"kind": kind, "args": args, "why": why}

        if n == "follow":
            return Plan([cmd("party_play", leader=speaker, role=role)], "follow")
        if n == "come":
            return Plan([cmd("go_to", player=speaker)], "come")
        if n == "wait":
            return Plan([cmd("hold")], "wait")
        if n == "sit":
            return Plan([cmd("sit")], "sit")
        if n == "stand":
            return Plan([cmd("stand")], "stand")
        if n == "pull":
            if role != "tank":
                leader = status.get("party_leader")
                if mode == "hold" and leader not in (None, "", "me"):  # stopped by a "стій": back behind the leader
                    return Plan([cmd("party_play", leader=leader, role=role)], "")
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
