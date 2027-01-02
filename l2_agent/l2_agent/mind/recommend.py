"""
Recommendations (the blue name) on the character's side: giving one (:class:`Evaluation`, the action ``recommend``) and
seeing who has earned one (:class:`HelpWatch`, the events ``helped`` and ``recommended``). Whom to recommend and when is up
to the society (:mod:`l2_agent.society.recommend`).

The server gives the recommendation to whoever the character has as its *target*, at any distance and in any fight; it
asks level 10, one of the 3 / 6 / 9 a day (from level 10 / 20 / 40), and a player not recommended since the last 13:00. The
rest - not in a fight, not one with karma, not an own character - is ours.
"""

from __future__ import annotations


from l2_client import packets
from l2_client.packets import GameServerPacket as G
from l2_client.packets import SystemMessageId as M

from ..selection import aim
from ..session import RESURRECTION_ASKED
from .favour import SINGLE

LEAST_LEVEL, FULL = 10, 255
ANSWER_S = 3.0
#: how it ended, the first word of the note
DONE, FIGHT, AWAY, BUSY, FLAGGED, OWN, YOUNG, NONE_LEFT, ALREADY, IS_FULL, SILENT = (
    "recommended", "fight", "away", "busy", "flagged", "own", "level", "none_left", "already", "full", "no_answer")
#: the server's refusals
REFUSALS = {M.CANNOT_RECOMMEND_YOURSELF: OWN, M.ALREADY_RECOMMENDED: ALREADY, M.NO_RECOMMENDATIONS_LEFT: NONE_LEFT,
            M.TOO_YOUNG_TO_RECOMMEND: YOUNG, M.TAKES_NO_RECOMMENDATION: IS_FULL}

#: what a healer gives one other: Heal, Battle Heal, Greater Heal, Greater Battle Heal, Major Heal
HEALS = frozenset((1011, 1015, 1217, 1218, 1401))
#: a set of buffs and a row of heals is one help
ONE_HELP_S = 600.0
#: the raise follows the click on its dialog within this
RAISED_S = 15.0


class Evaluation:
    """Gives one player a recommendation."""

    def __init__(self, character):
        self.character, self.session = character, character.session
        self._answer = ""
        self.session.listeners.append(self.listen)

    def listen(self, body: bytes, _now: float) -> None:
        if body[0] != G.SYSTEM_MESSAGE:
            return
        msg = packets.parse_system_message(body).get("msg_id")
        if msg == M.YOU_RECOMMENDED:
            self._answer = DONE
        elif msg in REFUSALS:
            self._answer = REFUSALS[msg]

    def give(self, name: str, oid: int | None, why: str = "") -> tuple[bool, str]:
        """Recommend the player; whether it was given, and how it ended (:data:`DONE` ...)."""
        s = self.session
        note = self._unfit(name, oid)
        if not note:
            if s.world.target_id != oid:
                aim(s, oid)
            note = self._unfit(name, oid)  # the click took a moment
        if note:
            return False, note
        self._answer = ""
        s.send(packets.build_evaluate(oid))
        s.wait_until(lambda: bool(self._answer), ANSWER_S)
        note = self._answer or SILENT
        s.journal.write({"kind": "recommend", "status": "ok" if note == DONE else "failed", "player": name,
                         "reason": why if note == DONE else note})
        return note == DONE, note

    def status(self) -> dict:
        char = self.session.char
        return {"left": int(getattr(char, "recom_left", 0)), "have": int(getattr(char, "recom_have", 0))}

    def _unfit(self, name: str, oid: int | None) -> str:
        """Why not now, or not at all; ``""``: it may."""
        s = self.session
        if name.lower() in s.own_windows or oid == s.char.object_id:
            return OWN
        if s.char.level < LEAST_LEVEL:
            return YOUNG
        if s.char.recom_left <= 0:
            return NONE_LEFT
        if s.world.dead or self.character.in_fight:
            return FIGHT
        if s.trade is not None:
            return BUSY
        if oid is None or oid not in s.players:
            return AWAY
        info = s.player_info.get(oid) or {}
        if info.get("karma"):
            return FLAGGED
        return IS_FULL if info.get("rec_have", 0) >= FULL else ""


class HelpWatch:
    """
    Tells who outside the party has raised, healed or buffed the character, who made it a thing in a craft store, and
    who recommended it. ``emit`` is that of the event feed.
    """

    def __init__(self, session, emit):
        self.session, self.emit = session, emit
        self._told: dict[tuple[str, str], float] = {}
        self._raiser: tuple[str, float] = ("", 0.0)
        jobs = session.craft_jobs
        self._job = jobs[-1] if jobs else None
        session.listeners.append(self.listen)

    def listen(self, body: bytes, now: float) -> None:
        s, kind = self.session, body[0]
        if kind == G.MAGIC_SKILL_USE:
            cast = packets.parse_magic_skill_use(body)
            if cast and cast["target_id"] == s.char.object_id != cast["caster_id"]:
                how = "buffed" if cast["skill_id"] in SINGLE else "healed" if cast["skill_id"] in HEALS else ""
                if how:
                    self._helped(self._stranger(cast["caster_id"]), how, now)
        elif kind == G.CONFIRM_DLG:  # the session has read it already
            asked = s.confirm
            if asked and asked["message_id"] == RESURRECTION_ASKED and asked["received"] == now and s.world.dead:
                self._raiser = (self._outsider(asked["name"]), now)
        elif kind == G.REVIVE and packets.parse_int(body) == s.char.object_id:
            name, asked_at = self._raiser
            self._raiser = ("", 0.0)
            if now - asked_at < RAISED_S:
                self._helped(name, "raised", now)
        elif kind == G.SYSTEM_MESSAGE:
            msg = packets.parse_system_message(body)
            if msg.get("msg_id") == M.RECOMMENDED_BY and msg["params"]:
                self.emit("recommended", name=str(msg["params"][0]))
            job = s.craft_jobs[-1] if s.craft_jobs else None
            if job is not self._job:
                self._job = job
                if job["side"] == "by" and job["count"]:
                    self._helped(str(job["with"]), "crafted", now)

    def _stranger(self, oid: int) -> str:
        """The name of a player who is neither of the party nor an own character, ``""``."""
        return self._outsider(str((self.session.player_info.get(oid) or {}).get("name") or ""))

    def _outsider(self, name: str) -> str:
        """``name``, or ``""`` for one of the party and for an own character."""
        s = self.session
        mates = (m.get("name") or "" for m in s.party.members.values()) if s.party else ()
        return "" if name.lower() in s.own_windows or name.lower() in map(str.lower, mates) else name

    def _helped(self, name: str, how: str, now: float) -> None:
        self._told = {k: t for k, t in self._told.items() if now - t < ONE_HELP_S}
        if name and (name, how) not in self._told:
            self._told[name, how] = now
            self.emit("helped", name=name, how=how)
