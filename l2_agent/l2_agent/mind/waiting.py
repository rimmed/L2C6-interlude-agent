"""
Why the leader of a party does not pull now: one reason at a time, said in the party chat when it lasts.

The conditions lived all over the party play and the player saw a tank that stands. Here :meth:`Waiting.why` names the
one that holds; «веди» of a member lifts every wait but two: «стій» and the character's own HP below half.
"""

from __future__ import annotations

import re
import time

from ..roles import role_of

GO = re.compile(r"\b(веди|ведіть|го далі|пішли далі|йдем(о)? далі)\b")
STOP = re.compile(r"\b(стій|стійте|стоп|чекай|зачекай|почекай|не веди|сідаємо|сідаєм|сядьмо|на реген)\b")
#: ... and these let it leave the room as well («веди далі» only means: go on leading)
FURTHER = re.compile(r"\b(го|пішли|йдемо?) далі\b")
#: «веди» holds this long, own HP below this share waits all the same
OVERRIDE_S, OVERRIDE_HP = 120.0, 0.5
#: standing this long the character says why; the same reason again only after this long or after a fight
SAY_AFTER_S, SAY_AGAIN_S = 10.0, 120.0
#: reason -> (what the status shows, what the party reads)
REASONS = {
    "stop": ("told to stop", "стою, скажи «веди» як можна"),
    "trade": ("hands over shots", "секунду, передам соски"),
    "hp": ("little HP", "хп мало, трохи відновлюсь"),
    "healer_missing": ("waits for the healer to join", "чекаю хіла в паті"),
    "healer_dead": ("the healer is dead", "хіл лежить, треба підняти"),
    "healer_far": ("waits for the healer", "хіл далеко, чекаю"),
    "healer_sits": ("the healer sits", "хіл на регені, чекаю"),
    "healer_mp": ("waits for the healer's MP", "чекаю на твою ману"),
    "rest": ("rests (the room is clear)", "кімната чиста, відновлююсь"),
    "nobody": ("looks for a monster", "поруч нікого, йдемо далі?"),
}


class Waiting:
    """The waits of one party play."""

    def __init__(self, play):
        self.play = play
        self._heard_at = time.time() - 15.0  # the word that brought this play about counts too
        self.stopped = False
        self._go_until = self._further_until = 0.0
        self._sits_since = 0.0
        #: shots are about to change hands (:class:`supplies.Supplies`) until then
        self.trade_until = 0.0
        self._since = 0.0
        self._said: dict[str, float] = {}

    def _listen(self) -> None:
        """The words of the party's people since the last look."""
        play = self.play
        names = {(m.get("name") or "").lower() for m in play.members().values()} - {""}
        for line in list(getattr(play.session, "chat", ())):
            if line["time"] <= self._heard_at or line["own"] or line["channel"] != "party":
                continue
            self._heard_at = line["time"]
            text = str(line["text"]).lower()
            if "?" in text or any(re.search(rf"\b{re.escape(n)}\b", text) for n in names):
                continue  # a question, or a word to another member
            if STOP.search(text):
                self.stopped, self._go_until, self._further_until = True, 0.0, 0.0
            elif GO.search(text):
                self.stopped, self._go_until = False, line["time"] + OVERRIDE_S
                self._further_until = self._go_until if FURTHER.search(text) else 0.0
                self._said.clear()

    def override(self, now: float) -> bool:
        """«веди»: every wait is over, but not «стій» and not with the character's own HP below half."""
        self._listen()
        return not self.stopped and now < self._go_until and self._hp() >= OVERRIDE_HP

    def further(self, now: float) -> bool:
        """«го далі»: the next room too."""
        self._listen()
        return now < self._further_until

    def _hp(self) -> float:
        char = self.play.session.char
        return char.cur_hp / char.max_hp if char.max_hp else 1.0

    def healer(self) -> str | None:
        """What about the healer keeps the leader waiting."""
        play, t = self.play, self.play.tuning
        members, healer = play.members(), play.healer_id()
        if play.healer and healer not in members:
            return "healer_missing"
        if healer is None:
            return None  # alone, or a party without one: nobody to wait for
        spot, m = play.where(healer), members.get(healer, {})
        if m.get("max_hp") and m.get("cur_hp", 1) <= 0:
            return "healer_dead"
        if spot is None or play.session.distance(spot[0], spot[1]) > t["healer_near"]:
            return "healer_far"
        if healer in play.session.players_sitting:
            return "healer_sits"  # it rests: what attacks the party is fought, nothing new is brought
        # a tank does not wait for the MP of its healer: who runs dry says so
        tank = play.role == "tank" and role_of(getattr(play.session.char, "class_id", 0)) == "tank"
        if not tank and m.get("max_mp") and m.get("cur_mp", 0) / m["max_mp"] < t["healer_mp"]:
            return "healer_mp"
        return None

    def why(self, now: float) -> str | None:
        """The one reason not to pull now, ``None``: none."""
        go = self.override(now)
        if self.stopped:
            return "stop"
        if now < self.trade_until:
            return "trade"
        if self._hp() < (OVERRIDE_HP if go else self.play.tuning["pull_hp"]):
            return "hp"
        sits = self.play.healer_id() in self.play.session.players_sitting
        self._sits_since = (self._sits_since or now) if sits else 0.0
        if go:  # but who sat down after the word rests again
            return "healer_sits" if self._sits_since > self._go_until - OVERRIDE_S else None
        healer = self.healer()
        if healer is not None:
            return healer
        if self.play.recovering() and not self.play.room_monsters(now):
            return "rest"
        return None

    def offer(self, now: float) -> None:
        """A tank told to follow stands beside its leader among monsters: once it asks whether to begin."""
        play = self.play
        self._since = self._since or now
        if self.stopped or play.say is None or "offer" in self._said or now - self._since < SAY_AFTER_S \
                or play.leader_id_sits() or not play.room_monsters(now):
            return
        self._said["offer"] = now
        play.say("ми на місці? скажи «веди», і почну")

    def tick(self, now: float, idle: bool) -> None:
        """``idle``: the leader stands, neither fights nor walks. Says the reason once when it lasts."""
        play = self.play
        if not idle:
            self._since = 0.0
            if play.pull:
                self._said.clear()
            return
        self._since = self._since or now
        reason = self.why(now) or "nobody"
        play.note = REASONS[reason][0]
        if play.say is None or not play.members() or now - self._since < SAY_AFTER_S \
                or now - self._said.get(reason, -1e9) < SAY_AGAIN_S:
            return
        self._said[reason] = now
        play.say(REASONS[reason][1])
