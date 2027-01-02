"""
A party for a raid boss (:class:`RaidOuting`), gathered by the agents themselves. What the player thinks of the bosses comes
with its status (``raids``, :class:`..raid.desk.RaidDesk`), how the trip goes as well (``raid``, :class:`..raid.play.RaidPlay`);
here it is agreed on with the others, in the chat alone:

    a wish -> a boss -> "збираю паті на рб Kutus" -> who goes to see whether it is there -> all ready -> the trip -> goodbye

One or two go ahead to look (``scout``): a friend asked in a whisper, a member that offers itself, or the one who gathers. Who
finds the boss stays by it; when people of another party stand there it asks them whether they wait for theirs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from .ads import GATHERS, Ad
from .outing import ALONE, PLAYING, SEEKING, Outing
from .raid_share import RaidShare
from .raid_talk import ALIVE, GONE, KILLED, TAKEN, RaidTalk

log = logging.getLogger(__name__)

#: levels of the members: from so many under the boss to so many above it (then the curse)
UNDER, OVER = 2, 8
SIZE, TANKS, HEALERS = 9, 1, 2
#: a player goes along from this wish on, gathers a party itself the more its wish is over that
JOINS_FROM, GATHERS_FROM = 0.42, 0.5
#: who gathers for a boss thinks about it so often, who looks for company for one reads the ads so often
WEIGH_S, READS_S = 900.0, 45.0
#: a boss with this score is worth all the trouble
TEMPTS = 0.12
#: a party that can take the boss waits for more so long, a strong one shorter; one that cannot gives up after so long
WAITS_S, STRONG_WAITS_S, STRONG, GIVES_UP_S = 900.0, 420.0, 0.85, 1900.0
#: the scout is waited for so long; an answer to a question in a whisper; the scout stays by the boss so long
LOOK_S, ANSWER_S, STAYS_S = 900.0, 60.0, 2400.0
#: who gathers asks its party for a scout so often, so long after the last time
ASKS, ASKS_AGAIN_S = 2, 300.0
#: who gathers looks itself when the boss is no farther than this
NEAR = 25000.0
#: a boss seen so surely needs no scout
SURE = 0.93
#: a party goes on to another boss so often; after an "відбій" its members wait so long for another call
OTHERS, CALL_S = 2, 90.0
#: from a hunting party to a raid: not before so long with it, and with this wish
TEMPTED_AFTER_S, TEMPTED_FROM = 1800.0, 0.55
FRIEND = 0.3


@dataclass
class Look:
    """A look at the boss by one of us: who goes (``me`` for itself), since when, whether it said yes."""

    who: str
    since: float
    agreed: bool = False
    #: for whom it goes when it is in no party
    leader: str = ""


@dataclass
class Trip:
    """What is known of the boss the party is for."""

    boss: int = 0
    #: :data:`..raid_talk.ALIVE` and so on, as somebody of us saw it
    state: str = ""
    look: Look | None = None
    #: how often it was asked for in the party chat, and when last
    called: int = 0
    called_at: float = 0.0
    #: the bosses that came to nothing
    tried: set[int] = field(default_factory=set)
    said_item: bool = False
    #: somebody else waits there, and who leads goes all the same
    first: bool = False


class RaidOuting(Outing):
    """One boss, up to nine, and home."""

    kind = "raid"
    strangers, merges, roams, own_end = True, False, False, True
    way_s, most, waits_s = 3300.0, SIZE, 2700.0

    def __init__(self, finder):
        super().__init__(finder)
        self.talk = RaidTalk(finder.rng)
        self.trip = Trip()
        self.share = RaidShare(finder, self.talk)
        #: leader -> the boss it gathers for, from its ad or its offer
        self.goals: dict[str, int] = {}
        #: a friend asked it to look at a boss, and it does
        self.errand: Look | None = None
        self.errand_boss = 0
        #: it stands by the boss since then, 0: it does not
        self.there = 0.0
        #: a stranger by the boss was asked whether he waits for his party: (name, until)
        self.question = ("", 0.0)
        #: when it offers itself to look, 0: it does not
        self.offers_at = 0.0
        self.over = ""
        #: after the leader's "відбій" it waits until then for another call
        self.call_until = 0.0
        #: the trip (its beginning) whose end has been dealt with
        self.ended_trip = 0.0
        self.homeward = False
        self._weigh_at = self._read_at = 0.0
        #: whether it would go with this one to this boss: decided once
        self._decided: dict[tuple[str, int], bool] = {}

    # -- what the player thinks of the bosses -------------------------------------------------------------------------------

    @property
    def raids(self) -> dict:
        return self.status.get("raids") or {}

    @property
    def bosses(self) -> list[dict]:
        return self.raids.get("bosses") or []

    def boss(self, boss_id: int | None = None) -> dict:
        boss_id = self.trip.boss if boss_id is None else boss_id
        return next((b for b in self.bosses if b["id"] == boss_id), {"id": boss_id, "name": self.finder.place or "рб", "level": 0})

    @property
    def wish(self) -> float:
        return float(self.raids.get("wish") or 0.0)

    def _free(self) -> bool:
        """Nothing else calls: its class, its clan, the end of the evening."""
        f, s = self.finder, self.status
        return bool(self.bosses) and not f.leaving and not f.clan_waits and not s.get("class_quest") and not s.get("dead")

    def _draw(self, now: float, party: bool = False) -> dict | None:
        """One of the best, by chance; ``party``: of those the party it is in can take."""
        able = [b for b in self.bosses if b["id"] not in self.trip.tried and b.get("score", 0) > 0
                and (not party or (b.get("party") or [False])[0])][:5]
        return self.finder.rng.choices(able, [b["score"] ** 1.5 for b in able])[0] if able else None

    # -- before it begins ---------------------------------------------------------------------------------------------------

    def begins(self, now: float) -> bool:
        f = self.finder
        if self.errand is not None:
            return self._on_errand(now)
        if not self._free():
            return False
        if f.outing is self and f.organizes:
            return self._gathers_alone(now)
        if f.state not in (ALONE, SEEKING) or f.organizes or f.talk is not None or f.expected[0] or f.promised or f.trip is not None:
            return False
        if now >= self._read_at:
            self._read_at = now + READS_S * f.rng.uniform(0.7, 1.3)
            if ads := self._ads(now):
                f.state, f.since, f._waits_until = SEEKING, now, now + 900.0
                f._ask_leader(now, ads)
                return True
        if now < self._weigh_at:
            return False
        first, self._weigh_at = not self._weigh_at, now + WEIGH_S * f.rng.uniform(0.7, 1.3)
        if first:
            self._weigh_at = now + WEIGH_S * f.rng.random()  # not all at once after a start
            return False
        leads = 0.3 + 0.5 * f.trait("extraversion") + 0.3 * f.trait("status") + 2.0 * float((self.status.get("aims") or {}).get("lead") or 0.0)
        best = max((b.get("score", 0) for b in self.bosses), default=0.0)
        if f.rng.random() >= max(self.wish - GATHERS_FROM, 0.0) * 0.6 * leads * min(best / TEMPTS, 1.0):
            return False
        return self._sets_out(now)

    def _ads(self, now: float) -> list[Ad]:
        f = self.finder
        return [ad for ad in f._gatherers(now) if ad.goal.startswith("raid:") and ad.fits(f._level, f._role, OVER)]

    def _sets_out(self, now: float) -> bool:
        """It gathers a party itself."""
        boss, f = self._draw(now), self.finder
        if boss is None:
            return False
        self.trip, self.over, self.share = Trip(boss["id"]), "", RaidShare(f, self.talk)
        f.talk, f.outing, f.organizes, f.state, f.since = None, self, True, SEEKING, now
        f.size, f.place, f.place_level, f._ads, f._ad_at = SIZE, boss["name"], f._level, 0, 0.0
        log.info("%s gathers for %s", self.status.get("name"), boss["name"])
        self._sends_someone(now)
        return True

    def _sends_someone(self, now: float) -> None:
        """Before the ads: a friend is asked to look whether the boss is there, or it goes itself when that is near."""
        f, boss = self.finder, self.boss()
        if boss.get("up", 0.0) >= SURE:
            return
        friend = next((n for n in f.friends_around(now) if n not in f._asked), "")
        if friend and f.rng.random() < 0.3 + 0.6 * f.trait("extraversion"):
            f._asked[friend] = now
            self.trip.look = Look(friend, now)
            self._whisper(friend, "look_friend")
        elif boss.get("distance", 1e9) < NEAR and f.rng.random() < f.trait("risk") * 0.7:
            self._goes_to_look(now)

    def _goes_to_look(self, now: float) -> None:
        boss = self.errand_boss or self.trip.boss
        if self.errand is None:
            self.trip.look = Look("me", now, True)
        self.finder._start("scout", now, f"looks whether {self.boss(boss)['name']} is there", "scout", raid=boss)
        self.finder.trip.owner = self

    def _gathers_alone(self, now: float) -> bool:
        """Still without a party: its own look and its friend's; the ads go out as for any party."""
        f = self.finder
        self._ticks(now)
        if f.trip is not None and f.trip.owner is self:
            return True
        if self.trip.state in (GONE, KILLED, TAKEN):
            if not self._another(now):
                f._give_up(now)
            return True
        look = self.trip.look
        if look is not None and not look.agreed and now - look.since < ANSWER_S:
            return True  # first the friend's answer
        if self.there:  # it waits by the boss and calls the others there
            f._mode("hold", now)
            if f.talk is None and not f.expected[0] and not f.promised:
                f._recruit(now)
            return now - f.since < self.waits_s
        return False

    def is_ours(self) -> bool:
        f, leader = self.finder, self.status.get("party_leader")
        if leader == "me":
            return f.outing is self
        boss = self.goals.get(leader or "")
        if not boss or not self.bosses:
            return False
        if self.errand is not None:
            self.errand = None  # it was asked for by this one: along with the party now
        self.trip, self.over, self.share = Trip(boss), "", RaidShare(f, self.talk)
        f.place = self.boss()["name"]
        return True

    def reads(self, name: str, text: str, ad: Ad | None, now: float) -> Ad | None:
        if ad is None or ad.kind != GATHERS:
            return ad
        boss = self.talk.boss_in(text, self.bosses) if self.bosses else None
        if boss is None:
            return replace(ad, goal="raid:0") if self.talk.about_raid(text) else ad
        return replace(ad, goal=f"raid:{boss['id']}", place=boss["name"])

    def joins(self, ad: Ad, now: float) -> bool:
        boss_id = int(ad.goal.partition(":")[2] or 0)
        boss = next((b for b in self.bosses if b["id"] == boss_id), None)
        if boss is None or not self._free():
            return False
        key = (ad.author, boss_id)
        if key not in self._decided:
            self._decided = {k: v for k, v in self._decided.items() if len(self._decided) < 60}
            self._decided[key] = self._would_go(ad.author, boss)
        if self._decided[key]:
            self.goals[ad.author] = boss_id
        return self._decided[key]

    def _would_go(self, leader: str, boss: dict) -> bool:
        """It trusts who gathers to bring enough people, but not for a boss it knows to be dead or takes for too strong."""
        wish = self.wish + 0.3 * self.finder._attitude(leader) + (0.15 if any(wears for _, wears in boss.get("wants") or ()) else 0.0)
        if boss.get("up", 1.0) < 0.1 or not boss.get("fits") and self.finder.rng.random() > self.finder.trait("risk") * 0.6:
            return False
        return wish >= JOINS_FROM + self.finder.rng.uniform(-0.05, 0.08)

    def offered(self, name: str, text: str, now: float) -> bool | None:
        boss = self.talk.boss_in(text, self.bosses) if self.bosses else None
        if boss is None:
            return False if self.talk.about_raid(text) else None
        ok = self._free() and self._would_go(name, boss)
        if ok:
            self.goals[name] = boss["id"]
        return ok

    def ask(self, ad: Ad) -> str:
        boss = self.boss(int(ad.goal.partition(":")[2] or 0))
        return self.talk.say("ask", boss=self.talk.short(boss["name"]), level=self.finder._level, role=self.finder._role, item=self._item(boss, 0.5))

    def offer(self) -> str:
        return self.talk.say("offer", boss=self.boss()["name"], level=self.finder._level, role=self.finder._role)

    def _item(self, boss: dict, chance: float) -> str:
        """", цікавить Scale Mail": what it would wear."""
        own = [name for name, wears in boss.get("wants") or () if wears]
        return f", цікавить {own[0]}" if own and self.finder.rng.random() < chance else ""

    def tempts(self, now: float) -> bool:
        f = self.finder
        if self.leads or now < self._read_at or not self._free() or self.wish < TEMPTED_FROM or now - f.life.since < TEMPTED_AFTER_S:
            return False
        self._read_at = now + 2 * READS_S
        if not self._ads(now) or f.rng.random() > 0.5:
            return False
        self._read_at = 0.0  # it asks at once when it is out of this party
        f._goodbye_with(self.talk.say("farewell"), "goes to a raid boss", now)
        return True

    # -- what is said about it ----------------------------------------------------------------------------------------------

    def heard(self, channel: str, name: str, text: str, now: float) -> bool:
        if not self.bosses or channel == "party":
            return False
        look = self.trip.look
        if channel == "whisper" and look is not None and look.who == name:
            return self._from_scout(name, text, now)
        if channel == "whisper" and self.question[0] == name:
            if self.talk.agrees(text) or self.talk.state_in(text) == TAKEN:
                self.question = ("", 0.0)
                self._tells(TAKEN, now, who=name)
                return True
            if self.talk.refuses(text):
                self.question = ("", 0.0)
                self._tells(ALIVE, now)
                return True
        state = self.talk.state_in(text)
        if not state or state == TAKEN or (boss := self.talk.boss_in(text, self.bosses)) is None:
            return False
        self._learns(boss["id"], state, name)
        return channel == "whisper"  # an ad may say so as well ("Kutus стоїть, збираю паті")

    def answer(self, name: str, text: str) -> str | None:
        f = self.finder
        if not self.bosses or "?" not in text:
            return None
        boss = self.talk.boss_in(text, self.bosses)
        mine = self.errand_boss or (self.trip.boss if f.outing is self else 0)
        if self.talk.asks_waiting(text) and mine and (boss is None or boss["id"] == mine):
            return self.talk.say("ours")
        if boss is None:
            return None
        if self.talk.asks_look(text):
            return self._asked_to_look(name, boss)
        seen = boss.get("seen")
        if self.talk.asks_state(text) and seen and not seen[2]:
            return self.talk.say(f"state_{seen[0]}", boss=boss["name"])
        return None

    def _asked_to_look(self, name: str, boss: dict) -> str | None:
        """A friend gathers for a boss: will it look, or go along with him to look."""
        f = self.finder
        busy = self.status.get("party") or self.errand is not None or f.trip is not None or f.organizes or not self._free()
        likes = 0.35 * f.trait("agreeableness") + 0.25 * f.trait("risk") + 0.2 * f.trait("openness") + f._attitude(name)
        if busy or likes + 0.5 * self.wish < f.rng.uniform(0.4, 0.9):
            return self.talk.say("looks_not")
        now = f.now
        self.errand, self.errand_boss, self.goals[name] = Look("me", now, True, name), boss["id"], boss["id"]
        f.talk, f.state = None, ALONE
        return self.talk.say("looks_both" if f.rng.random() < 0.25 * (0.5 + f.trait("teamplay")) else "looks_friend")

    def _from_scout(self, name: str, text: str, now: float) -> bool:
        """The friend that looks for us: whether it goes, and what it found."""
        look = self.trip.look
        if self.talk.together(text):
            look.agreed = True
            if not self.status.get("party") and self.finder.trip is None and not self.there:
                self._goes_to_look(now)
                self.trip.look = look  # the friend's word counts, its own look comes along
            return True
        if self.talk.looks(text):
            look.agreed = True
            return True
        if state := self.talk.state_in(text):
            self._reported(name, state, now)
            return True
        if self.talk.refuses(text) or self.talk.agrees(text):
            look.agreed = self.talk.agrees(text) and not self.talk.refuses(text)
            if not look.agreed:
                self.trip.look = None
            return True
        return False

    def _reported(self, name: str, state: str, now: float) -> None:
        """What a scout of ours tells."""
        f = self.finder
        self._learns(self.trip.boss, state, name)
        if self.trip.look is not None:
            self.trip.look.agreed = True
        if state == TAKEN and self.trip.first:  # decided already, another scout tells the same
            state = ALIVE
        if state == TAKEN and self.leads_it and f.rng.random() > 0.3 + 0.35 * f.trait("agreeableness") + 0.3 * f.trait("honesty"):
            state = ALIVE  # it does not give way to the others
            self.trip.first = True
            if self.status.get("party"):
                self._party("first")
        self.trip.state = state
        members = {m.get("name") for m in self.status.get("party") or []}
        if state == ALIVE and self.leads_it and name not in members and name not in f.promised and f._count() < f.size:
            f.promised[name] = now + 3.0  # he stands there already: with us

    @property
    def leads_it(self) -> bool:
        return self.finder.organizes and self.finder.outing is self

    def _learns(self, boss_id: int, state: str, who: str) -> None:
        """What others tell goes into the player's memory of the bosses."""
        if state == TAKEN:
            state = ALIVE
        self.finder._out.append(self.finder._command("raid_news", f"{who} told of it", raid=boss_id, state=state, who=who))

    def _whisper(self, to: str, key: str, **words) -> None:
        self._say("whisper", key, to, **words)

    def _party(self, key: str, **words) -> None:
        self._say("party", key, **words)

    def _say(self, channel: str, key: str, to: str = "", **words) -> None:
        from .party_finder import Say  # noqa: PLC0415 (it imports this module)

        name = self.boss(self.errand_boss or None)["name"]
        self.finder._out.append(Say(channel, self.talk.say(key, **{"boss": name, **words}), to, exact=True))

    # -- the look -----------------------------------------------------------------------------------------------------------

    def _on_errand(self, now: float) -> bool:
        """It looks at a boss for a friend, and waits by it for the party."""
        f, e = self.finder, self.errand
        self._ticks(now)
        if f.trip is not None:
            return f.trip.owner is self
        if not e.since or now - e.since > STAYS_S or f.leaving or f.clan_waits or self.status.get("dead"):
            self._reset()
            return False
        if not self.there and not self.question[0]:
            self._goes_to_look(now)
            return True
        f._mode("hold", now)
        return True

    def expects(self, inviter: str, now: float) -> bool:
        return self.errand is not None and self.errand.leader == inviter

    def done(self, trip, ok: bool, note: str, now: float) -> None:
        """Its look is over."""
        if trip.what != "scout":
            return
        if not ok:
            self._tells("", now)
            return
        state, _, others = note.partition(": ")
        members = {m.get("name") for m in self.status.get("party") or []} | {self.errand.leader if self.errand else ""}
        members |= {self.trip.look.who} if self.trip.look else set()
        strangers = [n for n in others.split(", ") if n and n not in members]
        if state == "fought":
            self._tells("fought", now)
        elif state == ALIVE:
            self.there = now
            if strangers:
                self.question = (strangers[0], now + ANSWER_S)
                self._whisper(strangers[0], "waiting")
            else:
                self._tells(ALIVE, now)
        else:
            self._tells(GONE, now)

    def _tells(self, state: str, now: float, who: str = "") -> None:
        """What it saw: to the friend that asked, to the party, or only to itself."""
        key = {TAKEN: "taken", "fought": "fought", ALIVE: "alive", GONE: "gone"}.get(state, "lost_way")
        words = {"who": who} if who else {}
        if self.errand is not None:
            self._whisper(self.errand.leader, key, **words)
            if state != ALIVE:
                self._reset()
            return
        if self.status.get("party"):
            self._party(key, **words)
        state = TAKEN if state == "fought" else state
        if state:
            self._reported("me", state, now) if self.leads_it else setattr(self.trip, "state", state)
        elif self.trip.look is not None and self.trip.look.who == "me":
            self.trip.look = None
        if state not in (ALIVE, ""):
            self.there = 0.0

    def _ticks(self, now: float) -> None:
        """What runs out by itself."""
        if self.question[0] and now >= self.question[1]:  # he only passes by, or says nothing
            self.question = ("", 0.0)
            self._tells(ALIVE, now)
        look = self.trip.look
        if look is not None and look.who != "me" and now - look.since > (LOOK_S if look.agreed else ANSWER_S) and not self.trip.state:
            self.trip.look = None

    def away(self) -> bool:
        return bool(self.there or self.question[0])

    # -- while it gathers ---------------------------------------------------------------------------------------------------

    @property
    def title(self) -> str:
        return self.boss()["name"]

    def levels(self) -> tuple[int, int]:
        level = self.boss()["level"] or self.finder._level
        return max(level - UNDER, 1), level + OVER

    def verdict(self) -> tuple[bool, float, str]:
        """(whether the party as it is can take the boss, its strain, the role it lacks)."""
        fits, strain, missing = self.boss().get("party") or (False, 9.0, "")
        return bool(fits), float(strain), str(missing)

    def wanted(self, now: float) -> list[str]:
        f = self.finder
        roles = list(f.contract.roles.values()) if self.status.get("party") else [f._role]
        free = SIZE - f._count()
        want = ["tank"] * (TANKS - roles.count("tank")) + ["healer"] * (HEALERS - roles.count("healer"))
        missing = self.verdict()[2]
        if missing and missing not in want and self.status.get("party"):
            want.append(missing)
        return [*want, *(["dps"] if "dps" not in want else []), *["dps"] * SIZE][:max(free, 0)]

    def line(self, wanted: list[str], now: float) -> str | None:
        f = self.finder
        if not f.ad_due(now):
            return None
        boss, (low, high) = self.boss(), self.levels()
        # "треба танк і хіл", and who hits once these are there
        roles = list(dict.fromkeys(wanted))
        key = "ad_there" if self.there else "ad"
        return self.talk.say(key, boss=self.talk.short(boss["name"]), low=low, high=high, roles=roles, item=self._item(boss, 0.3))

    def gathers(self, members: set[str], now: float) -> bool:
        f, trip = self.finder, self.trip
        self._ticks(now)
        if self.call_until:  # the one who gathered them has called it off and gone: now it leads those who are left
            self.over = "off"
            return True
        if trip.state in (GONE, KILLED, TAKEN):
            if not self._another(now):
                self._party("off")
                self.over = "off"
            return True
        self._wishes(now)
        up = self.boss().get("up", 1.0)
        if trip.look is None and trip.called < ASKS and now - trip.called_at > ASKS_AGAIN_S and not trip.state and up < SURE and len(members) >= 2:
            trip.called, trip.called_at = trip.called + 1, now
            self._party("look_party")
            return True
        if now - f.since > GIVES_UP_S and not self.verdict()[0] and not f._asked_ready and not self._another(now):
            self._party("off")
            self.over = "off"
            return True
        return False

    def waits(self, now: float) -> bool:
        """A member while the leader gathers: it may offer itself to look; it says what it would like to have."""
        f, trip = self.finder, self.trip
        self._ticks(now)
        if self.offers_at and now >= self.offers_at:
            self.offers_at = 0.0
            self._party("looks")
            self._goes_to_look(now)
            return True
        self._wishes(now)
        if self.call_until and now > self.call_until:
            self.over = self.over or "off"
        return False

    def _wishes(self, now: float) -> None:
        """Before the fight it says, or does not, what it would like to have of the drop."""
        f, own = self.finder, self.boss().get("own") or []
        if self.trip.said_item or now - f.since < 40.0 or len(self.status.get("party") or []) < 2:
            return
        self.trip.said_item = True
        if own and f.rng.random() < 0.3 + 0.5 * f.trait("extraversion"):
            self.share.own = own[0]
            self._party("item", item=own[0]["name"])

    def full(self, size: int, waited: float) -> bool:
        fits, strain, _ = self.verdict()
        look = self.trip.look
        if look is not None and look.agreed and not self.trip.state:
            return False  # the scout is on its way
        return fits and (size >= SIZE or waited > WAITS_S or waited > STRONG_WAITS_S and strain < STRONG)

    def call(self) -> str:
        return self.talk.say("call", boss=self.boss()["name"])

    def _another(self, now: float) -> bool:
        """This boss came to nothing: the one who leads thinks of another one the party can take."""
        f, old = self.finder, self.boss()
        self.trip.tried.add(old["id"])
        party = bool(self.status.get("party"))
        if len(self.trip.tried) > OTHERS or f.rng.random() > 0.5 + 0.5 * self.wish:
            return False
        boss = self._draw(now, party and f.state == PLAYING)
        if boss is None or boss.get("up", 0.0) < 0.25:
            return False
        self.trip = Trip(boss["id"], tried=self.trip.tried)
        self.there = 0.0
        f.place, f.place_level, f._ad_at, f.since = boss["name"], f._level, 0.0, max(f.since, now - 600.0)
        if party:
            self._party("other" if f.state == PLAYING else "other_gather", old=self.talk.short(old["name"]))
        return True

    # -- on the way and there -----------------------------------------------------------------------------------------------

    def way(self) -> dict:
        self.there = 0.0
        return {"raid": self.trip.boss}

    def arrived(self, ok: bool, note: str, now: float) -> bool:
        from ..knowledge import NO_WAY  # noqa: PLC0415

        if ok or not note.startswith(NO_WAY):
            return False
        if self.leads:
            self._next_or_off(now)
        return True

    def _next_or_off(self, now: float) -> None:
        if self._another(now):
            self.finder._travel(now)
        else:
            self._party("off")
            self.over = "off"

    def told(self, name: str, text: str, now: float) -> bool:
        f, trip, t = self.finder, self.trip, self.talk
        leader = any(m.get("name") == name and m.get("leader") for m in self.status.get("party") or [])
        if self.share.hears(name, text, now):
            return True
        if t.asks_look(text) and leader:
            likes = 0.35 * f.trait("agreeableness") + 0.35 * f.trait("risk") + 0.2 * f.trait("openness") + 0.2 * f.trait("teamplay")
            if trip.look is None and f.trip is None and f.rng.random() < likes * 0.8:
                self.offers_at = now + f.rng.uniform(4.0, 25.0)
            return True
        if t.looks(text) and "місто" not in text:
            if trip.look is None:
                trip.look = Look(name, now, True)
            if self.offers_at and f.rng.random() > 0.25 * f.trait("teamplay"):
                self.offers_at = 0.0  # one is enough, mostly
            return True
        if leader and t.off(text):
            self.call_until = now + CALL_S
            return True
        boss = t.boss_in(text, self.bosses)
        if leader and boss is not None and t.goes(text):
            self._called(boss, now)
            return True
        if leader and boss is not None and boss["id"] != trip.boss and "збира" in text:
            self._turns_to(boss)
            return True
        state = t.state_in(text)
        if state and boss is not None and boss["id"] == trip.boss:
            if self.leads_it:
                self._reported(name, state, now)
            else:
                trip.state = state
                self._learns(boss["id"], state, name)
            return True
        return False

    def proposes(self, name: str, text: str, now: float) -> bool:
        """The leader of a party that came for something else calls it to a boss ("йдемо на рб Kutus")."""
        leader = any(m.get("name") == name and m.get("leader") for m in self.status.get("party") or [])
        if not leader or not self.bosses or not self.talk.goes(text) or self.finder.clan_waits:
            return False
        boss = self.talk.boss_in(text, self.bosses)
        if boss is None:
            return False
        self.finder.outing, self.over = self, ""
        self._turns_to(boss)
        self._called(boss, now)
        return True

    def _turns_to(self, boss: dict) -> None:
        self.trip = Trip(boss["id"], said_item=self.trip.said_item)
        self.finder.place, self.call_until, self.there = boss["name"], 0.0, 0.0

    def _called(self, boss: dict, now: float) -> None:
        """"йдемо на Kutus": the leader sets out, or calls those who came to life in a town."""
        f = self.finder
        if boss["id"] != self.trip.boss:
            self._turns_to(boss)
            f._travel(now)
        elif f.trip is None and (not f._went or (self.status.get("supplies") or {}).get("in_town")):
            f._travel(now)
        self.call_until = 0.0

    def plays(self, members: set[str], now: float) -> bool:
        f, trip = self.finder, self.status.get("raid") or {}
        if trip.get("boss") == self.trip.boss and trip.get("phase") == "over" and trip.get("began") != self.ended_trip:
            self.ended_trip = trip.get("began")
            self._after(str(trip.get("why") or ""), now)
            return True
        if self.call_until:
            if now > self.call_until or self.leads:
                self.over = self.over or "off"
            return True
        if f.life.lost(self.status, now):  # it came to life in a town: back to them
            f.life.goes_back(now)
            f.party_says("back_soon")
            f._prepare(now, "return")
            return True
        healers = sorted(n for n, r in f.contract.roles.items() if r == "healer" and n != self.status.get("name"))
        healer = {"healer": healers[0]} if healers else {}
        if self.leads:
            f._mode("lead", now, raid=self.trip.boss, **healer)
        else:
            leader = str(self.status.get("party_leader") or "")
            f._mode("party_play", now, leader=leader, role="dps" if f._role == "support" else f._role, raid=self.trip.boss, **healer)
        return True

    def _after(self, why: str, now: float) -> None:
        """The trip is over, one way or another."""
        if why == "killed":
            self.over = "killed"
        elif why in ("absent", "taken"):
            self.trip.state = GONE if why == "absent" else TAKEN
            if self.leads:
                self._next_or_off(now)
            else:
                self.call_until = now + CALL_S
        elif why == "called off" and not self.leads:
            self.call_until = now + CALL_S
        else:
            self.over = why or "off"

    def moves(self, why: str, now: float) -> bool:
        return True  # nothing but the boss

    # -- its end --------------------------------------------------------------------------------------------------------------

    def still(self) -> bool:
        return not self.over

    def closes(self, now: float) -> bool:
        """What fell goes round, then home by a scroll, then the goodbye: the guards are back in five minutes."""
        f = self.finder
        members = {str(m.get("name")) for m in self.status.get("party") or []}
        if self.over == "killed" and not self.homeward and self.share.busy(now, self.raids.get("spoils") or [], members):
            return True
        if f.trip is not None and f.trip.what == "home":
            return True
        if not self.homeward and (self.status.get("supplies") or {}).get("in_town") is False:
            self.homeward = True
            f._start("town", now, "the trip to the raid boss is over", "home")
            return True
        key = "done" if self.over == "killed" else "failed"
        f._goodbye_with(self.talk.say(key, boss=self.talk.short(self.boss()["name"])), f"raid boss: {self.over}", now)
        return True

    def ended(self, now: float) -> None:
        self._reset()

    def _reset(self) -> None:
        self.trip, self.errand, self.errand_boss, self.there, self.over = Trip(), None, 0, 0.0, ""
        self.share = RaidShare(self.finder, self.talk)
        self.question, self.offers_at, self.call_until, self.homeward = ("", 0.0), 0.0, 0.0, False


__all__ = ["RaidOuting"]
