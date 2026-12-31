"""
Why the leader of a party does not pull now: one reason at a time, said in the party chat when it lasts.

In a catacomb or necropolis the keeper of the rooms decides (:mod:`..rooms.keeper`); there only the words count: «веди»
ends its wait for the HP of a member too.

The conditions lived all over the party play and the player saw a tank that stands. Here :meth:`Waiting.why` names the
one that holds; «веди» of a member lifts every wait but two: «стій» and the character's own HP below half.
"""

from __future__ import annotations

import re
import time

from ..roles import role_of

#: «не чекай», «не стій»: the words of a stop, denied
DENIED = r"не (?:за|по)?чекай(?:те)?|не стій(?:те)?"
GO = re.compile(rf"\b(веди|ведіть|го далі|пішли далі|йдем(о)? далі|{DENIED})\b")
#: ... of these two the first also ends the waits for the healer's MP, until the next «стій»
NO_WAIT = re.compile(r"\bне (?:за|по)?чекай(?:те)?\b")
STOP = re.compile(r"(?<!\bне )\b(стій|стійте|стоп|(?:за|по)?чекай(?:те)?|сідаємо|сідаєм|сядьмо|на реген)\b|\bне веди\b")
#: "збігаю в місто, чекай тут": the wait is for that member, and ends by itself when it is back (gone farther than
#: the first, near again within the second), out of the party or this long away
AWAY = re.compile(r"\b(збігаю|збігаємо|в місто|в магазин)\b")
GONE, BACK, AWAY_S = 3000.0, 1000.0, 600.0
#: ... and these let it leave the room as well («веди далі» only means: go on leading)
FURTHER = re.compile(r"\b(го|пішли|йдемо?) далі\b")
#: «веди» holds this long, own HP below this share waits all the same
OVERRIDE_S, OVERRIDE_HP = 120.0, 0.5
#: standing this long the character says why; the same reason again only after this long or after a fight
SAY_AFTER_S, SAY_AGAIN_S = 10.0, 120.0
#: the healer that was named and is not in the party is waited for this long: it may come (back) in a moment
HEALER_GONE_S = 300.0
#: reason -> (what the status shows, what the party reads)
REASONS = {
    "stop": ("told to stop", "стою, скажи «веди» як можна"),
    "trade": ("hands over shots", "секунду, передам соски"),
    "hp": ("little HP", "хп мало, трохи відновлюсь"),
    "healer_missing": ("waits for the healer to join", "чекаю хіла в паті"),
    "healer_dead": ("the healer is dead", "хіл лежить, треба підняти"),
    "healer_far": ("waits for the healer", "хіл далеко, чекаю"),
    "healer_mp": ("waits for the healer's MP", "чекаю на твою ману"),
    "rest": ("rests (the room is clear)", "кімната чиста, відновлююсь"),
    "nobody": ("looks for a monster", "поруч нікого"),
    # monsters are in sight, and why each is left alone (PartyPlay.refused): the nearest one's reason
    "camp": ("too many aggressive monsters there", "там забагато агресивних"),
    "field": ("the monsters are off the field", "моби є, але далеко від нашого місця"),
    "far": ("the monsters are far off", "моби є, але далеко"),
    "floor": ("the monsters are higher up or lower down", "моби є, але на іншій висоті"),
    "no_way": ("no way to the monsters", "до тих мобів звідси не дійти"),
    "strong": ("the monsters are too strong", "ті моби нам зависокі"),
    "preparing": ("gets ready", "секунду, готуюсь"),
    "straggler": ("waits for one on the way", "чекаю, поки всі дійдуть"),
}
#: ... those with nothing to fight where the character stands
NOTHING_LEFT = ("nobody", "camp", "field", "far", "floor", "no_way", "strong")


def stops(text: str) -> bool:
    """Whether a line of the party chat makes its leader stand (a question does not)."""
    return "?" not in text and STOP.search(text.lower()) is not None


class Waiting:
    """The waits of one party play."""

    def __init__(self, play):
        self.play = play
        self._heard_at = time.time() - 15.0  # the word that brought this play about counts too
        self.stopped = False
        #: who went away and asked to be waited for (small letters), since when, and whether it has gone already
        self._waits_for, self._away_since, self._gone = "", 0.0, False
        self._go_until = self._further_until = 0.0
        #: «не чекай»: the healer minds its MP itself
        self._mp_is_its_own = False
        #: when somebody last said to go on
        self._told_go = 0.0
        #: shots are about to change hands (:class:`supplies.Supplies`) until then
        self.trade_until = 0.0
        self._since = 0.0
        #: since when the healer named is not in the party, 0: it is
        self._no_healer_since = 0.0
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
                self._mp_is_its_own = False
                self._waits_for = (line.get("name") or "").lower() if AWAY.search(text) else ""
                self._away_since, self._gone = line["time"], False
            elif GO.search(text):
                self.stopped, self._go_until, self._told_go = False, line["time"] + OVERRIDE_S, line["time"]
                self._mp_is_its_own = self._mp_is_its_own or NO_WAIT.search(text) is not None
                self._further_until = self._go_until if FURTHER.search(text) else 0.0
                self._said.clear()
        if self.stopped and self._waits_for and self._is_back(time.time()):
            self.stopped, self._waits_for = False, ""

    def _is_back(self, now: float) -> bool:
        """Whether the one who went to the town needs no more waiting."""
        play = self.play
        oid = next((o for o, m in play.members().items() if (m.get("name") or "").lower() == self._waits_for), None)
        if oid is None or now - self._away_since > AWAY_S:
            return True
        spot = play.where(oid)
        away = play.session.distance(spot[0], spot[1]) if spot is not None else GONE
        self._gone = self._gone or away >= GONE
        return self._gone and away <= BACK

    def override(self, now: float) -> bool:
        """«веди»: every wait is over, but not «стій» and not with the character's own HP below half."""
        self._listen()
        return not self.stopped and now < self._go_until and self._hp() >= OVERRIDE_HP

    def lifts(self, now: float) -> tuple[float, float]:
        """«веди» that lifts the waits now: when it was said and until when it holds; (0, 0): none."""
        return (self._told_go, self._go_until) if self.override(now) else (0.0, 0.0)

    def told_to_stop(self) -> bool:
        """«стій», until «веди»."""
        self._listen()
        return self.stopped

    def told_to_go_after(self, at: float) -> bool:
        """«веди» later than ``at``."""
        self._listen()
        return self._told_go > at

    def further(self, now: float) -> bool:
        """«го далі»: the next room too."""
        self._listen()
        return now < self._further_until

    def went(self) -> None:
        """The next room is reached: the word is done, else the character would turn round in the door of each room."""
        self._further_until = 0.0

    def _hp(self) -> float:
        char = self.play.session.char
        return char.cur_hp / char.max_hp if char.max_hp else 1.0

    def healer(self, now: float) -> str | None:
        """What about the healer keeps the leader waiting."""
        play, t = self.play, self.play.tuning
        members, healer = play.members(), play.healer_id()
        if play.healer and healer not in members:
            self._no_healer_since = self._no_healer_since or now
            return "healer_missing" if now - self._no_healer_since < HEALER_GONE_S else None
        self._no_healer_since = 0.0
        if healer is None:
            return None  # alone, or a party without one: nobody to wait for
        spot, m = play.where(healer), members.get(healer, {})
        if m.get("max_hp") and m.get("cur_hp", 1) <= 0:
            return "healer_dead"
        if spot is None or play.session.distance(spot[0], spot[1]) > t["healer_near"]:
            return "healer_far"
        # a tank does not wait for the MP of its healer: who runs dry says so
        tank = play.role == "tank" and role_of(getattr(play.session.char, "class_id", 0)) == "tank"
        if not tank and not self._mp_is_its_own and m.get("max_mp") and m.get("cur_mp", 0) / m["max_mp"] < t["healer_mp"]:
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
        if go:
            return None
        healer = self.healer(now)
        if healer is not None:
            return healer
        if self.play.recovering() and not self.play.room_monsters(now):
            return "rest"
        return None

    def tick(self, now: float, idle: bool) -> None:
        """``idle``: the leader stands, neither fights nor walks. Says the reason once when it lasts."""
        play = self.play
        if not idle:
            self._since = 0.0
            if play.pull:
                self._said.clear()
            return
        self._since = self._since or now
        reason = self.why(now) or next((why for _, why in play.refused), "nobody")
        play.note = REASONS[reason][0]
        if play.say is None or not play.party_here() or now - self._since < SAY_AFTER_S \
                or now - self._said.get(reason, -1e9) < SAY_AGAIN_S:
            return
        self._said[reason] = now
        play.say(REASONS[reason][1])
