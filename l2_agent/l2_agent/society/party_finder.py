"""
How one agent finds a party and plays in it (:class:`PartyFinder`), as a player does: it reads the ads of the others in
the open chat, writes its own, agrees in whispers, goes to the others, answers "всі готові?", and says goodbye when it
has had enough. It knows of the others only what they wrote and what the game shows it: no agent looks into another.

    alone -> seeking -> (talk) -> gathering -> playing -> alone

One player gathers (its party's leader then), the others ask to be taken or say yes. The leader names the place, asks
whether all are ready, everybody looks its bag over (``prepare``, :mod:`l2_agent.huntcheck`) and goes there itself.

:meth:`PartyFinder.step` gives what to say (:class:`Say`) and the mind's commands; the society sends them.
"""

from __future__ import annotations

import itertools
import random
import time
from dataclasses import dataclass, field

from ..clan.muster import MUSTER
from ..density import CROWD_BASE, CROWD_EACH, HIGH, PACK, fits, most_fierce, most_tough, of_the_level, place_for, stands, worth
from ..knowledge import NO_WAY
from ..mind.directives import BIASES, MODES
from ..mind.rally import AHEAD, NOBODY, WITH
from .ads import GATHERS, SEEKS, Ad, AdMemory, AdReader
from .outing import (  # noqa: F401 (the limits of each kind are read from here too)
    ALONE, ANYBODY_S, CANCEL_S, CLAN_AGAIN_S, CLAN_DEATHS, CLAN_GATHER_S, CLAN_NEXT_S, CLAN_WAY_S, COMMAND_S, GATHER_LONG_S, GATHER_S, GATHERING,
    PLAYING, REGROUPS, SEEKING, SIZES, SPREAD, ClanOuting, HuntOuting, Outing)
from .party_contract import ROLE_WORDS, PartyContract
from .party_life import PartyLife
from .party_talk import AGREE, ASK, BOTH, FACTS, LACK_WORDS, OFFER, REFUSE, WHO, PartyTalk
from .party_wish import LOOKS_FROM, SAYS_YES_FROM, PartyWish
from .raid_outing import RaidOuting
from .rift_outing import RiftOuting

#: one LFP line per agent at most this often; a friend is called at most this often
LFP_EVERY_S, CALL_EVERY_S = 300.0, 900.0
#: ... and the ads of who gathers get rarer up to this
AD_MOST_S = 1200.0
#: who gathers without luck this long asks another who gathers
JOINS_S = 240.0
#: the wish is weighed this often; a search without luck is given up after so long
WEIGH_S, SEEK_S = 60.0, 2400.0
#: who waits for others to gather a party begins one itself after so long
WAITS_S = (300.0, 900.0)
#: an answer in a whisper is waited for so long, an invitation agreed on so long
ANSWER_S, INVITE_S = 90.0, 120.0
#: "+, кидаю інвайт" is typed first; the server gives an invited player 15 s
TYPES_S, ANSWERS_S = 8.0, 20.0
#: the same player is not asked again for so long
AGAIN_S = 1200.0
#: a party that is still of two after so long asks another one that gathers to take both. 2026-12-28: 18 of 22 parties
#: set out as two, 7 of them had read the ad of another leader for their levels, and no two parties ever became one
MERGE_S = 120.0
#: ... they leave their party first: the invitations go out this much later
MERGE_LEAVES_S = 20.0
#: who waits for the others out among the monsters goes to a town after so long. 2026-12-27 a healer of level 59 stood a
#: quarter of an hour between them for the party it had joined, at half of its HP
SHELTER_S = 30.0
#: a party that stands in a town again for so long, shopping and journeys apart. 2026-12-28: of 115 characters of
#: levels 40-78 parties stood there for 35 hours of 460, at 76 and higher for up to two hours at a time
STANDS_S = 480.0
#: the members' "готовий" is waited for so long; who is late comes after them, and is met before the monsters
#: (:class:`~l2_agent.mind.rally.Rally`)
READY_S = 150.0
#: a mode is sent again when the status still shows another one after so long
MODE_S = 45.0
#: a member of a party whose leader says nothing (a player) follows it after so long
SILENT_S = 120.0
#: after its goodbye the status may show the party a little longer: one goodbye is enough
GONE_S = 30.0
#: "банки закінчились" at most this often
RESUPPLY_S = 1500.0
#: another one of the party went for shots: it brings some for all within so long
OTHER_SHOPS_S = 900.0
#: ... after a trip that brought nothing so soon again; so many looks into the shop before a party leaves without shots
RESUPPLY_AGAIN_S, SHOPS_BEFORE = 240.0, 2
#: this far from the middle of the party's place its people are not there (they came to life in a town); nearer than
#: this the leader has looked there
AT_PLACE, IN_PLACE = 8000.0, 1200.0
#: one who leads the fight goes to another spot of the same place at most so often and this many times: then another place
ASIDE_S, ASIDES = 600.0, 2
#: a member that stands so long far from both the place and the leader, with nothing to do there, goes back to the place
BEHIND_S = 30.0
#: the first class' quest is done alone: whose has opened leaves the party for it, not before so long with it. 2026-12-29: of
#: 25 with the quest begun 14 were in a party, where it stood still. The next night, with 900 s: 35-39 such goodbyes for 100
#: hours in parties, none before, and the parties stood and gathered anew instead of fighting
QUEST_AFTER_S = 3600.0
#: who follows one that hunts this far off (``party_play.LEADER_AWAY``: it stands and waits then) goes there after so long, later
#: when that one may be in a town; so many times in a row, then it leaves. 2026-12-29: the ground of one name each finds for
#: its own level, 8000 apart: 125 of 299 stood at theirs, 7 % of all time in parties, up to 49 minutes at a stretch
APART, APART_S, APART_LONG_S, FETCHES = 4000.0, 90.0, 300.0, 3
#: who stands at the party's place waits APART_LONG_S for one this far off as well: that one is still on its way here.
#: 2027-01-02: 21 went after it over the gatekeepers in an hour, one from Schuttgart to Heine, and 16 of them had to go back
ABROAD = 30000.0
#: a place that went badly is left alone for so long
BAD_PLACE_S = 7200.0
#: the leader calls its party back to the same place at most this often, and so often without having been there in
#: between; then it looks for another one
CALLS_S, CALLS = 180.0, 3
#: who stands at the gatekeeper's exit alone waits there so long to be fetched and tries again, so many times; a leader goes
#: back for one so near to it, so often at most
AT_GATE_S, AT_GATE = 150.0, 1
FETCH_FAR, FETCH_AGAIN_S = 10000.0, 600.0
#: ... and goes on with who comes this near
AT_GATE_NEAR = 1200.0
#: each aggressive monster on the way over what one alone can take makes a place so much less likely. 2026-12-26: 10 of
#: the 30 deaths of 48 minutes were four healers and mages who went back alone past the same camp, up to three times each
WAY_EACH = 0.6
#: a place where the monsters come by twos is chosen so much less (0.3-0.8 deaths an hour and head against 0.2-0.3)
TWOS = 0.3
#: a friend is around when it wrote anything within so long
AROUND_S, FRIEND = 1800.0, 0.3
#: a question after what a member must have (:class:`~.outing.Requirement`)
NEED = "need"
#: a status older than this tells nothing
FRESH_S = 60.0

_ids = itertools.count(1)


@dataclass(frozen=True)
class Say:
    """A line for the chat; ``then``: commands sent with it."""

    channel: str
    text: str
    to: str = ""
    then: tuple = ()
    #: party moves are typed after a moment, an ad has no hurry
    kind: str = "party_talk"
    #: goes out as it is: a player's name in it must not be mistyped
    exact: bool = False


@dataclass
class Talk:
    """A whispering with one player: what was asked, until when an answer is waited for."""

    player: str
    asked: str  # ASK, OFFER, WHO, NEED or BOTH
    until: float
    level: int | None = None
    role: str = ""


@dataclass
class Trip:
    """A command that takes a while: its id, what it is for."""

    id: str
    what: str
    since: float
    args: dict = field(default_factory=dict)
    #: kind and reason of the command
    kind: str = ""
    why: str = ""
    #: the outing that gave it itself and hears of its end (:meth:`~.outing.Outing.done`)
    owner: Outing | None = None


class PartyFinder:
    """The party side of one persona; without :meth:`step` it only judges invitations and words the ads."""

    def __init__(self, persona, rng: random.Random | None = None):
        self.persona = persona
        self.rng = rng or random.Random()
        self._lfp_at = 0.0
        self._called: dict[str, float] = {}
        self.state = ALONE
        self.since = 0.0
        #: its session is over: it says goodbye and wants no other party
        self.leaving = False
        self.reader, self.ads = AdReader(), AdMemory()
        self.wish = PartyWish(persona, self.rng)
        self.talk_words = PartyTalk(self.rng)
        self.life = PartyLife(persona, self.rng)
        self.contract = PartyContract()
        self.talk: Talk | None = None
        self.organizes = False
        self.size = SIZES[1]
        self.place = ""
        self.place_level = 0
        #: who said yes to our whisper: its invitation is taken until then
        self.expected: tuple[str, float] = ("", 0.0)
        #: whom we invited, until its answer
        self.invited: tuple[str, float] = ("", 0.0)
        #: who was promised a place, and when its invitation goes out: one at a time, as the server takes them
        self.promised: dict[str, float] = {}
        #: what is known of a player from its own words: name -> (level, role)
        self.known: dict[str, tuple[int | None, str]] = {}
        self.trip: Trip | None = None
        #: a command that was turned down because the character lay dead: given again once it is up
        self._refused: Trip | None = None
        self._status: dict = {}
        self._role = "dps"
        self._attitude = lambda name: 0.0
        self._weigh_at = self._waits_until = self._mode_at = self._resupply_at = self._behind_since = self._apart_since = 0.0
        #: when another one of the party went for shots
        self._other_shops_at = -1e9
        #: standing in a town with its party, with nothing to do there, since then
        self._stands_since = 0.0
        self._out: list = []
        self._ready: set[str] = set()
        self._asked_ready = 0.0
        #: how often it shopped for shots before leaving with its party
        self._shopped = 0
        #: it died so often on the way to the place, alone
        self._way_deaths = self._fetched = 0
        #: it stands at the gatekeeper's exit alone until then, for the so manieth time; when it went back for a member last
        self._gate_until, self._gates, self._fetch_at = 0.0, 0, -1e9
        self._told_shopping = False
        #: while this party gathers it went to a town to wait there
        self._sheltered = False
        self._went = False
        self._asked: dict[str, float] = {}
        self._bad: dict[str, float] = {}
        #: the leader's calls back to the place since it was last there: how many, when the last was
        self._calls, self._called_at = 0, 0.0
        #: the place where it went to other spots, how many times, when last
        self._aside: tuple[str, int, float] = ("", 0, 0.0)
        self._tuned = False
        self._seen: set[str] = set()
        self._mode_sent: tuple = ()
        #: it said goodbye and sent ``leave_party``: until then the party still shown is the one it left
        self._gone_until = 0.0
        #: what a party is for: the kinds there are, asked in this order, and the one under way
        self.hunt, self.clan, self.raid, self.rift = HuntOuting(self), ClanOuting(self), RaidOuting(self), RiftOuting(self)
        self.outings: tuple[Outing, ...] = (self.clan, self.raid, self.rift, self.hunt)
        self.outing: Outing = self.hunt
        #: what a player said it has for an outing (:class:`~.outing.Requirement`): (player, requirement) -> enough
        self.has: dict[tuple[str, str], bool] = {}
        #: when a player wrote anything last; the time of the last event
        self._heard: dict[str, float] = {}
        self.now = 0.0
        #: when the next ad of its own party is due, and how many went out
        self._ad_at, self._ads = 0.0, 0

    def trait(self, name: str) -> float:
        try:
            return float(getattr(self.persona, name))
        except (AttributeError, TypeError, ValueError):
            return 0.5

    def accept_chance(self, attitude: float, friend: bool) -> float:
        """How likely the persona takes an invitation: a friend always, an enemy never, a stranger by its character."""
        if friend:
            return 1.0
        if attitude <= -0.2:
            return 0.0
        return max(0.0, min(1.0, 0.1 + 0.4 * self.trait("teamplay") + 0.3 * self.trait("extraversion") + attitude))

    def should_accept(self, attitude: float, friend: bool) -> bool:
        if self.organizes and self.outing is not self.hunt and not self._status.get("party"):
            return False  # it gathers for something of its own: 2027-01-02 a healer left that for the first hunt offered
        return not self.clan_waits and self.rng.random() < self.accept_chance(attitude, friend)

    def lfp_line(self, status: dict, role: str, now: float | None = None) -> str | None:
        """A line looking for a party, at most every :data:`LFP_EVERY_S`; ``None`` when in a party or too soon."""
        now = time.time() if now is None else now
        if status.get("party") or now - self._lfp_at < LFP_EVERY_S:
            return None
        self._lfp_at = now
        level, area, word = status.get("level", "?"), status.get("area") or "", ROLE_WORDS.get(role, role)
        return self.rng.choice((f"LFP {level} {word}", f"LFP {level} {word}, {area}", f"шукаю паті, {level} {word}",
                                f"{word} {level} шукає паті в {area}"))

    def seek_line(self, status: dict, missing: list[str], now: float | None = None) -> str | None:
        """A leader's line looking for the roles its party misses ("шукаю хіла в Necropolis")."""
        now = time.time() if now is None else now
        if not missing or now - self._lfp_at < LFP_EVERY_S:
            return None
        self._lfp_at = now
        words = " і ".join(ROLE_WORDS.get(r, r) + ("а" if r in ("healer", "tank") else "") for r in missing)
        return f"шукаю {words}, {status.get('level', '?')}+, {status.get('area') or ''}".rstrip(", ")

    def whom_to_call(self, online: set[str], friends: set[str], party: set[str], now: float | None = None) -> list[str]:
        """Friends who came in sight and are not in the party, each at most every :data:`CALL_EVERY_S`."""
        now = time.time() if now is None else now
        out = []
        for name in sorted((online & friends) - party):
            if now - self._called.get(name, float("-inf")) >= CALL_EVERY_S:
                self._called[name] = now
                out.append(name)
        return out

    # -- what it is told ------------------------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """In a party or agreeing on one: how it plays is its own business now, not the planner's."""
        return self.state in (GATHERING, PLAYING) or self.talk is not None or bool(self.expected[0] or self.promised)

    @property
    def for_clan(self) -> bool:
        """The party is the clan's, for a hunt of its quest."""
        return self.outing is self.clan

    @property
    def clan_waits(self) -> bool:
        """
        A part of the clan's quest waits for it: no new party until then. 2026-12-28 a leader took an invitation in the
        middle of its quest and played 77 minutes elsewhere, while its clan looked for it in the Dragon Valley.
        """
        return bool((self._status.get("clan_self") or {}).get("pressing"))

    def expects(self, inviter: str, now: float) -> bool:
        """Whether an invitation of ``inviter`` was agreed on, or comes from a clanmate at the muster."""
        errand = (self._status.get("clan_self") or {}).get("errand") or {}
        if errand.get("part") == MUSTER and inviter in (errand.get("mates") or ()):
            return True
        return bool(inviter) and self.expected[0] == inviter and now < self.expected[1] or any(o.expects(inviter, now) for o in self.outings)

    def friends_around(self, now: float) -> list[str]:
        """Players it likes that have written something of late, the best friend first."""
        party = {m.get("name") for m in self._status.get("party") or []}
        found = [n for n, t in self._heard.items() if now - t < AROUND_S and n not in party and self._attitude(n) >= FRIEND]
        return sorted(found, key=lambda n: -self._attitude(n))

    def told(self, status: dict, role: str, attitude=None) -> None:
        """What the game shows now; before the events of a turn."""
        self._status, self._role = status, role
        if attitude is not None:
            self._attitude = attitude

    def event(self, e: dict, now: float) -> bool:
        """An event of the agent; ``True``: a chat line it has taken care of, nobody else answers it."""
        self.now, kind = now, e.get("kind")
        if kind == "chat":
            return not e.get("own") and self._line(str(e.get("channel") or ""), str(e.get("name") or ""),
                                                  str(e.get("text") or ""), now)
        if kind == "died":
            self.wish.died(now)
            self.life.died(now)
            if self.trip is not None and self.trip.what in ("travel", "catch_up"):
                self.life.died(now)  # alone on the way: the next try leads past the same monsters
                self._way_deaths += 1
        elif kind == "invite_answer" and e.get("name") == self.invited[0]:
            if not e.get("accepted"):
                self.ads.forget(self.invited[0])
            self.promised.pop(self.invited[0], None)
            if not e.get("accepted"):
                self.outing.declined(self.invited[0], now)
            self.invited = ("", 0.0)
        elif kind in ("directive_done", "directive_failed") and self.trip is not None and e.get("id") == self.trip.id:
            self._arrived(kind == "directive_done", str(e.get("note") or ""), now)
        elif kind == "ack" and not e.get("ok") and self.trip is not None and e.get("command_id") == self.trip.id:
            if e.get("error") == "dead":  # once it is up again
                self.trip, self._refused = None, self.trip
            else:
                self._arrived(False, str(e.get("error") or ""), now)
        elif kind == "deal_done":
            self.raid.share.dealt(str(e.get("player") or ""))
        elif kind == "agent_started":  # what it was doing before is not known to it any more
            self.trip = self._refused = None
        return False

    def _line(self, channel: str, name: str, text: str, now: float) -> bool:
        if not name or name == self._status.get("name"):
            return False
        self._heard[name] = now
        if any(o.heard(channel, name, text, now) for o in self.outings):
            return True
        if channel in ("all", "shout", "trade", "clan"):
            ad = self.reader.read(name, text, now)
            for outing in self.outings:
                ad = outing.reads(name, text, ad, now)
            if ad is None:
                return False
            self.ads.heard(ad)
            self.known[name] = (ad.level, ad.role)
            return True
        if channel == "party":
            return self._party_line(name, text, now)
        return channel == "whisper" and self._whisper(name, text, now)

    # -- the whispers -----------------------------------------------------------------------------------------------------

    def _whisper(self, name: str, text: str, now: float) -> bool:
        talk = self.talk if self.talk is not None and self.talk.player == name and now < self.talk.until else None
        if talk is not None and talk.asked == NEED and self._has_it(name, text, now):
            return True
        for outing in self.outings:
            if (said := outing.answer(name, text)) is not None:
                if talk is not None:
                    talk.until = now + ANSWER_S
                self._out.append(Say("whisper", said, name))
                return True
        if talk is None and not self.talk_words.about_party(text) and not self._answers_ad(text) \
                and self.talk_words.asks_for_both(text) is None:
            return False
        move = self.talk_words.read(text)
        if (both := self.talk_words.asks_for_both(text)) is not None:
            self._asked_by_two(name, *both, now)
            return True
        if move is None:
            return False
        level, role = self.known.get(name, (None, ""))
        level, role = move.level or level, move.role or role
        if move.kind in (ASK, FACTS):
            self.known[name] = (level, role)
        if talk is None:
            if move.kind in (ASK, FACTS):
                self._asked_by(name, level, role, now)
            elif move.kind == OFFER:
                self._offered(name, now, next((w for o in self.outings if (w := o.offered(name, text, now)) is not None), None))
            else:
                return False
            return True
        if move.kind == WHO:
            self._whisper_to(name, "facts", now, level=self._level, role=self._role)
            talk.until = now + ANSWER_S
        elif move.kind == REFUSE:
            self.talk = None
            self.ads.forget(name)
        elif talk.asked == WHO:
            self.talk = None
            self._asked_by(name, level, role, now)
        elif talk.asked == OFFER and move.kind in (AGREE, ASK, FACTS):
            self.talk = None
            if self._count() >= self.size or not self.outing.recruits():  # others were quicker
                self._whisper_to(name, "full", now)
            else:
                self._agreed(name, now)
        elif talk.asked == ASK and move.kind == ASK:  # both asked each other
            self.talk = None
            self._asked_by(name, level, role, now)
        elif talk.asked == ASK and move.kind in (AGREE, OFFER):
            self.talk = None
            self.expected = (name, now + INVITE_S)
        elif talk.asked == BOTH and move.kind in (AGREE, OFFER):
            self.talk = None
            if self.state == GATHERING and not self._went and self.outing.unites(self._count()):
                self._out.append(Say("party", self.talk_words.say("joins", leader=name), exact=True,
                                     then=(self._command("leave_party", f"both go over to the party of {name}"),)))
                self._goes_over(name, now)
                self._gone_until = now + GONE_S
        return True

    def _goes_over(self, leader: str, now: float) -> None:
        """Out of its party of two and into that of ``leader``, who invites it in a moment; without that it looks on."""
        self.outing.goes_over(leader, now)
        self._leave(now, rests=False)
        self.state, self._waits_until, self.expected = SEEKING, now + WAITS_S[0], (leader, now + INVITE_S)

    def _asked_by_two(self, name: str, level: int, role: str, mate: str, mate_level: int, mate_role: str, now: float) -> None:
        """The leader of a party of two offers to come over with its other one."""
        asked_it = self.talk is not None and self.talk.asked == BOTH and self.talk.player == name
        if asked_it and name < str(self._status.get("name")):
            return  # both asked each other: that one takes us
        self.known[name], self.known[mate] = (level, role), (mate_level, mate_role)
        if self._status.get("party") and self._status.get("party_leader") != "me":
            self._whisper_to(name, "in_party", now)
        elif self.leaving or self.clan_waits or not self.outing.strangers or not self.organizes \
                or min(self._attitude(name), self._attitude(mate)) <= -0.2:
            self._whisper_to(name, "no", now)
        elif self._count() + 2 > self.outing.most or not self.outing.recruits():
            self._whisper_to(name, "full", now)
        elif not (self.outing.takes(level) and self.outing.takes(mate_level)):
            self._whisper_to(name, "not_fit", now)
        else:
            if self.talk is not None and self.talk.asked == BOTH:
                self.talk = None  # it stays: others come to it
            self.size = max(self.size, self._count() + 2, self.outing.united)  # better one more than it had in mind than two small ones
            self._invite(name, now)
            self.promised[name] = self.promised[mate] = now + MERGE_LEAVES_S

    def _answers_ad(self, text: str) -> bool:
        """"25 хіл" as a whisper right after our own ad: it asks to be taken."""
        move = self.talk_words.read(text) if self.organizes else None
        return move is not None and move.kind in (FACTS, ASK)

    def _asked_by(self, name: str, level: int | None, role: str, now: float) -> None:
        """A player wants into our party."""
        party = self._status.get("party") or []
        if any(m.get("name") == name for m in party):
            return
        if party and self._status.get("party_leader") != "me":
            self._whisper_to(name, "in_party", now)
        elif self.leaving or self.clan_waits or self._attitude(name) <= -0.2:
            self._whisper_to(name, "no", now)
        elif name in self.promised:
            return
        elif self.organizes and (self._count() >= self.size or not self.outing.recruits()
                                 or role and not self.outing.seat(role)):
            self._whisper_to(name, "full", now)
        elif not party and not self.organizes and self._wish(now) < SAYS_YES_FROM:
            self._whisper_to(name, "no", now)
        elif level is None or not role:
            self.talk = Talk(name, WHO, now + ANSWER_S)
            self._whisper_to(name, "who", now)
        elif not self.outing.takes(level):
            self._whisper_to(name, "not_fit", now)
        else:
            if not self.organizes:
                self._begin_party(now)
            self._agreed(name, now)

    def _offered(self, name: str, now: float, willing: bool | None = None) -> None:
        """A player calls us into its party; ``willing``: an outing has its own mind about it."""
        if self._status.get("party"):
            self._whisper_to(name, "in_party", now)
        elif self.leaving or self.clan_waits:
            self._whisper_to(name, "no", now)
        elif willing is False or willing is None and self.organizes and self.outing is not self.hunt:
            self._whisper_to(name, "no", now)
        elif willing or self.state == SEEKING and self._attitude(name) > -0.2 or self._wish(now) >= SAYS_YES_FROM \
                and self.should_accept(self._attitude(name) + 0.3, False):
            self.expected, self.talk = (name, now + INVITE_S), None
            self._whisper_to(name, "agree", now)
        else:
            self._whisper_to(name, "no", now)

    def party_says(self, key: str, **words) -> None:
        self._out.append(Say("party", self.talk_words.say(key, **words)))

    def _whisper_to(self, name: str, key: str, now: float, **words) -> None:
        self._out.append(Say("whisper", self.talk_words.say(key, **words), name))

    def _agreed(self, name: str, now: float) -> None:
        """Both want it; what the outing asks of its members is asked first."""
        need = self.outing.asks()
        if need is None or self.has.get((name, need.name)):
            self._invite(name, now)
            return
        self.talk = Talk(name, NEED, now + ANSWER_S)
        self._out.append(Say("whisper", self.rng.choice(need.question), name))

    def _has_it(self, name: str, text: str, now: float) -> bool:
        """The answer to the question of :meth:`_agreed`."""
        need = self.outing.asks()
        enough = need.reads(text) if need is not None else True
        if enough is None:
            return False
        self.talk = None
        if need is not None:
            self.has[(name, need.name)] = enough
        if not enough:
            self.ads.forget(name)
            self._out.append(Say("whisper", self.rng.choice(need.refusal), name))
        elif self._count() >= self.size or not self.outing.recruits():
            self._whisper_to(name, "full", now)
        else:
            self._invite(name, now)
        return True

    def _invite(self, name: str, now: float) -> None:
        self.promised[name] = now + TYPES_S
        self._whisper_to(name, "agree_invite", now)

    def _send_invite(self, now: float) -> None:
        """The next invitation of those promised, once the last one is answered."""
        party = {m.get("name") for m in self._status.get("party") or []}
        if party and (self._status.get("party_leader") != "me" or not self.outing.recruits()):
            self.promised.clear()
        self.promised = {n: t for n, t in self.promised.items() if n not in party and now - t < INVITE_S}
        name = next((n for n, t in self.promised.items() if t <= now), None)
        if name is None or self.invited[0]:
            return
        self.invited = (name, now + ANSWERS_S)
        self._out.append(self._command("invite", f"agreed with {name} on a party", player=name,
                                       **({} if self.outing.loot is None else {"distribution": self.outing.loot})))

    def _count(self) -> int:
        """The party's size with those who have our word."""
        party = {m.get("name") for m in self._status.get("party") or []}
        return 1 + len(party | set(self.promised))

    # -- the party's chat -------------------------------------------------------------------------------------------------

    def _party_line(self, name: str, text: str, now: float) -> bool:
        words = self.talk_words
        if words.goes_for_shots(text):
            self._other_shops_at = now
        self.life.heard(text, words.is_empty(text), now)
        if words.is_ready(text):
            self._ready.add(name)
            return self.state == GATHERING
        if words.asks_ready(text) and self.state in (GATHERING, PLAYING):
            if self.outing.away():  # it is there already and does not go back for the shops
                self._out.append(Say("party", words.say("ready")))
            else:
                self._prepare(now)
            return True
        if self.outing.told(name, text, now) or any(o.proposes(name, text, now) for o in self.outings if o is not self.outing):
            return True
        if words.asks_to_fetch(text) and self._fetch(name, now):
            return True
        other = words.joins(text)
        if other and self.state == GATHERING and any(m.get("name") == name and m.get("leader") for m in self._status.get("party") or []):
            self.outing.goes_over(other, now)
            self.expected = (other, now + INVITE_S)  # once this party is no more (:meth:`_parted`)
            return True
        place = words.goes_to(text)
        leader = next((m for m in self._status.get("party") or [] if m.get("name") == name and m.get("leader")), None)
        if place and leader is not None:
            if place != self.place or self.state == GATHERING and not self._went \
                    or self.state == PLAYING and self.trip is None \
                    and self._off_place() > (IN_PLACE if self.life.quiet(now) else AT_PLACE):
                if self.state == PLAYING and place != self.place:
                    self._remember(now)
                    self.life.moved()
                self.place, self.place_level = place, int(leader.get("level") or 0)
                self._travel(now)
            return True
        return False

    def _fetch(self, name: str, now: float) -> bool:
        """The leader goes back to the gatekeeper's exit for a member that asks for it, the party behind it."""
        far = next((m.get("distance") for m in self._status.get("party") or [] if m.get("name") == name), None)
        if self._status.get("party_leader") != "me" or self.state != PLAYING or self.trip is not None or not self.outing.roams \
                or self._status.get("dead") or far is None or far > FETCH_FAR or now - self._fetch_at < FETCH_AGAIN_S:
            return False
        self._fetch_at = now
        self._out.append(Say("party", self.talk_words.say("fetch", name=name)))
        self._start("go_to", now, f"fetches {name}, who does not pass the monsters alone", "fetch", player=name)
        return True

    # -- a turn -----------------------------------------------------------------------------------------------------------

    def step(self, now: float) -> list:
        """What it does now: :class:`Say` and commands."""
        status = self._status
        if status and now - float(status.get("time") or now) <= FRESH_S:
            self._tune()
            self._forget(now)
            if not status.get("party"):
                self._gone_until = 0.0
            if now < self._gone_until:
                pass  # on its way out of the party
            elif not self.leaving and not status.get("party") and any(o.begins(now) for o in self.outings):
                pass  # the outing has begun to gather
            elif (self.leaving or self.clan_waits and self.state not in (GATHERING, PLAYING)) and not status.get("party"):
                self.talk, self.expected, self.organizes, self.state = None, ("", 0.0), False, ALONE
                self.promised.clear()
                if not self.leaving:
                    # the clan's quest is its own to play: left to wait for a party it stood in town for an hour, or
                    # followed a leader it had lost, and the quest stood with it (2026-12-28: five of two clans)
                    self._mode("free", now)
            elif status.get("party"):
                self._in_party(now)
            elif self.state in (GATHERING, PLAYING):
                self._parted(now)
            else:
                self._without(now)
            self._send_invite(now)
        out, self._out = self._out, []
        return out

    @property
    def _level(self) -> int:
        return int(self._status.get("level") or 1)

    def _wish(self, now: float) -> float:
        return self.wish.value(self._status, self._role, now)

    def _command(self, kind: str, why: str, ttl: float = 0.0, **args) -> dict:
        return {"id": f"p{int(time.time())}-{next(_ids)}", "kind": kind, "args": args, "why": why,
                **({"ttl": ttl} if ttl else {})}

    def _tune(self) -> None:
        if not self._tuned:  # it asks its friends itself, in words
            self._tuned = True
            self._out.append(self._command("tune", "parties are agreed on in the chat", auto_invite=0.0))

    def _forget(self, now: float) -> None:
        if self.talk is not None and now >= self.talk.until:
            self._asked[self.talk.player] = now
            self.talk = None
        if now >= self.expected[1]:
            self.expected = ("", 0.0)
        if now >= self.invited[1]:
            self.invited = ("", 0.0)
        if self.trip is not None and now - self.trip.since > self.outing.way_s:
            self._arrived(False, "no word of it", now)
        self._asked = {n: t for n, t in self._asked.items() if now - t < AGAIN_S}
        self._bad = {p: t for p, t in self._bad.items() if now - t < BAD_PLACE_S}

    # -- alone, and looking for others --------------------------------------------------------------------------------------

    def _without(self, now: float) -> None:
        self._mode("free", now)
        if self.state == ALONE:
            if now < self._weigh_at:
                return
            self._weigh_at = now + WEIGH_S * self.rng.uniform(0.7, 1.3)
            wish = self._wish(now)
            if wish >= SAYS_YES_FROM and self._fitting(now):  # not looking, but this ad is for it
                self.state, self.since, self._waits_until = SEEKING, now, now + WAITS_S[1]
            elif wish >= LOOKS_FROM:
                self.state, self.since = SEEKING, now
                self._waits_until = now + self.rng.uniform(*WAITS_S)
                chance = 0.1 + 0.35 * self.trait("extraversion") + 0.25 * self.trait("teamplay") \
                    + (0.15 if self._role == "tank" else 0.0)
                if self.rng.random() < chance:
                    self._begin_party(now)
            return
        if self.talk is not None or self.expected[0] or self.promised:
            return
        if now - self.since > SEEK_S:
            self._give_up(now)
        elif self.organizes:
            if self.outing.merges and now - self.since > JOINS_S and self._ask_leader(now):
                return  # two who gather for the same place: one of them gives way
            self._recruit(now)
        else:
            self._ask_in(now)

    def _give_up(self, now: float) -> None:
        self.state, self.since, self.organizes, self.place = ALONE, now, False, ""
        self.outing.ended(now)
        self.outing = self.hunt
        self._weigh_at = now + self.rng.uniform(600.0, 1800.0)

    def _begin_party(self, now: float) -> None:
        """It gathers a party itself: how many, and where to."""
        self.organizes, self._ads, self.outing = True, 0, self.hunt
        self.size = self.rng.choices(SIZES, (0.4, 0.35, 0.25))[0]
        self.place = self._choose_place(now)
        self.place_level = self._level
        if self.state == ALONE:
            self.state, self.since = SEEKING, now

    def _open_places(self, members: int) -> list[dict]:
        """
        The places for so many, each once with the monsters they can take (:func:`..density.place_for`): none where it
        went badly. With none for them the least bad ones, no crowd though; from level HIGH on none, a death costs too much.
        """
        packed, entries = self._packed(), {}
        for p in self._status.get("places") or []:
            if p["place"] not in self._bad and p["place"] not in packed:
                entries.setdefault(p["place"], []).append(p)
        places = [place_for(found, members, self._level) for found in entries.values()]
        places = [p for p in places if not p.get("deadly") and p.get("crowd", 0) <= CROWD_BASE + CROWD_EACH * members]
        fit = [p for p in places if fits(p, members, self._level)]
        # not where the aggressive ones stand too close for so many; with nothing better the least of them
        if fit or not places or self._level >= HIGH:
            return fit
        over = [(p.get("fierce", 0) - stands(p, members, self._level), p.get("tough", 0) - most_tough(members)) for p in places]
        return [p for p, much in zip(places, over) if much == min(over)]

    def _packed(self) -> set[str]:
        """The places where a monster brings a big pack along, at the spot or on the way; none when all are like that."""
        places = [p for p in self._status.get("places") or [] if p["place"] not in self._bad and not p.get("deadly")]
        names = {p["place"] for p in places}
        packed = names - {p["place"] for p in places if p.get("pack", 0) <= PACK}
        return packed if len(packed) < len(names) else set()

    def _choose_place(self, now: float, going: int = 0) -> str:
        """
        A place for its level: rich and near, not where others gather already, not where it went badly. ``going``: how
        many go there now; without it, how many it means to gather.
        """
        members = going or max(len(self._status.get("party") or []) + 1, self.size)
        taken = {ad.place for ad in self.ads.recent(GATHERS, now)}
        places = of_the_level(self._open_places(members), self._level, taken)
        if not places:
            return ""
        # a party does not walk in step, and who died comes back alone: the way is weighed as for one
        weights = [p["count"] / (1.0 + p.get("distance", 0) / 30000.0) * (0.3 if p["place"] in taken or p.get("taken") else 1.0)
                   * (TWOS if p.get("pack", 0) > 1 else 1.0)
                   * p.get("ordered", 1.0)  # players buy what falls there
                   * worth(members, self._level, p.get("fierce", 0), p.get("tough", 0), p.get("under", 0))
                   * WAY_EACH ** max(p.get("way", 0) - most_fierce(1), 0) for p in places]
        return self.rng.choices(places, weights)[0]["place"]

    def _recruit(self, now: float) -> None:
        """The leader: a player whose ad fits is asked, else its own ad."""
        wanted = self.outing.wanted(now)
        if not wanted:
            return
        able = [ad for ad in self.ads.recent(SEEKS, now)
                if ad.author not in self._asked and self._attitude(ad.author) > -0.2
                and (ad.level is None or self.outing.takes(ad.level))
                and (not ad.role or ad.role in wanted or ad.role in ("spoiler", "support") and "dps" in wanted)]
        if able:
            ad = max(able, key=lambda a: (a.role == wanted[0], self._attitude(a.author), a.at))
            self._asked[ad.author] = now
            self.talk = Talk(ad.author, OFFER, now + ANSWER_S, ad.level, ad.role)
            if (offer := self.outing.offer()) is not None:
                self._out.append(Say("whisper", offer, ad.author, exact=True))
            else:
                self._whisper_to(ad.author, "offer", now, level=self._level, role=self._role, place=self.outing.title)
            return
        self._advertise(self.outing.line(wanted, now))

    def _advertise(self, text: str | None) -> None:
        """
        To everybody around, and to the clan: a shout is heard in one region only. 2026-12-27 a healer of level 59
        called three times by itself while two of its clan with levels that fit hunted alone in other regions.
        """
        if text:
            self._out.append(Say("shout", text, kind="party_ad"))
            if (self._status.get("clan") or {}).get("name"):
                self._out.append(Say("clan", text, kind="party_ad"))

    def _ask_in(self, now: float) -> None:
        """Who looks for a place: an ad that wants it is answered, else its own ad; and it does not wait for ever."""
        if self._ask_leader(now):
            return
        if now >= self._waits_until:
            self._begin_party(now)
            return
        self._advertise(self.lfp_line(self._status, self._role, now))

    def _fitting(self, now: float) -> list[Ad]:
        """The ads of others who gather a party and want one like it."""
        return [ad for ad in self._gatherers(now) if ad.fits(self._level, self._role, SPREAD)]

    def _gatherers(self, now: float) -> list[Ad]:
        """The ads of others who gather a party, not asked yet, for a place it would go to."""
        avoided = {*self._bad, *self._packed(), *(p["place"] for p in self._status.get("places") or [] if p.get("deadly"))}
        return [ad for ad in self.ads.recent(GATHERS, now) if ad.author not in self._asked and ad.place not in avoided
                and self._attitude(ad.author) > -0.2 and self._of(ad).joins(ad, now)]

    def _of(self, ad: Ad) -> Outing:
        """The kind of outing an ad is for."""
        return next((o for o in self.outings if o.kind == ad.goal.partition(":")[0]), self.hunt)

    def _merge(self, now: float) -> bool:
        """
        The leader of a small party asks another one who gathers for the same and their levels to take it and another one of
        it, of more the others ask for themselves; ``True``: it waits for the answer.
        """
        if self.talk is not None:
            return self.talk.asked == BOTH
        mate = self._status["party"][0]
        level, role = int(mate.get("level") or 0), _role_of(int(mate.get("class_id") or 0))
        # any role of the two will do: the ad names the first two of those it lacks
        party = {m.get("name") for m in self._status["party"]}
        able = [ad for ad in self._gatherers(now) if ad.author not in party and self._of(ad).kind == self.outing.kind
                and any(ad.goal or ad.fits(self._level, r, SPREAD) and ad.fits(level, r, SPREAD) for r in (self._role, role))]
        if not able or not level:
            return False
        ad = max(able, key=lambda a: (self._attitude(a.author), a.at))
        self._asked[ad.author] = now
        self.talk = Talk(ad.author, BOTH, now + ANSWER_S)
        self._out.append(Say("whisper", self.talk_words.say(
            "ask_both", level=self._level, role=self._role, mate=mate["name"], mate_level=level, mate_role=role), ad.author, exact=True))
        return True

    def _ask_leader(self, now: float, able: list[Ad] | None = None) -> bool:
        able = self._fitting(now) if able is None else able
        if not able:
            return False
        ad = max(able, key=lambda a: (self._attitude(a.author), a.at))
        self._asked[ad.author] = now
        self.talk = Talk(ad.author, ASK, now + ANSWER_S)
        if (ask := self._of(ad).ask(ad)) is not None:
            self._out.append(Say("whisper", ask, ad.author, exact=True))
        else:
            self._whisper_to(ad.author, "ask", now, level=self._level, role=self._role)
        return True

    def ad_due(self, now: float) -> bool:
        """Whether the next ad of its own party may go out (and then it does); the longer nobody answers, the rarer."""
        if now < self._ad_at:
            return False
        self._ad_at = now + min(LFP_EVERY_S * (1.0 + 0.5 * self._ads), AD_MOST_S) * self.rng.uniform(0.9, 1.3)
        self._ads += 1
        return True

    def gather_line(self, status: dict, wanted: list[str], place: str, now: float) -> str | None:
        """The ad of one who gathers a party."""
        if not self.ad_due(now):
            return None
        level = int(status.get("level") or 1)
        words = " і ".join(dict.fromkeys(ROLE_WORDS.get(r, r) for r in wanted[:2]))
        span = f"{max(level - SPREAD, 1)}-{level + SPREAD}"
        where = f" в {place}" if place else ""
        return self.rng.choice((f"збираю паті{where} {span}, треба {words}", f"LFM {words} {span}{', ' + place if place else ''}",
                                f"набираю в паті {span}, треба {words}{', йдемо' + where if place else ''}",
                                f"паті{where}, потрібен {words}, {span}, пм"))

    # -- in a party ------------------------------------------------------------------------------------------------------------

    def _in_party(self, now: float) -> None:
        status = self._status
        if self.state not in (GATHERING, PLAYING):
            self.state, self.since, self.talk, self.expected = GATHERING, now, None, ("", 0.0)
            self._ready, self._asked_ready, self._went, self._told_shopping = set(), 0.0, False, False
            self._shopped = self._way_deaths = self._fetched = self._gates = 0
            self._gate_until = 0.0
            self._apart_since = 0.0
            self._sheltered = False
            self._refused = None
            self.life.begin(now)
            self._seen = set()
            if not self.organizes:
                self.place = ""
            self.outing = next((o for o in self.outings if o.is_ours()), self.hunt)
            if self.outing is self.clan and not self.place and status.get("party_leader") == "me":
                self.place, self.place_level = self.clan.place(), self._level
        me = str(status.get("name") or "me")
        self.contract = PartyContract.from_status(me, self._role, status, _role_of)
        leads = status.get("party_leader") == "me"
        self.organizes = leads
        if status.get("dead"):
            return
        self.life.sees(status.get("party") or [], now)
        self.life.sees_itself(status, now)
        bye = "farewell" if self.leaving else self.life.farewell(status, now) if self.state == PLAYING else None
        if bye == "farewell" and self.outing.own_end and not self.leaving:
            bye = None
        if bye:
            if bye == "farewell_deaths" and self.place:
                self._bad[self.place] = now
            self._out.append(Say("party", self.talk_words.say(bye),
                                 then=(self._command("leave_party", f"{bye}: had enough"),)))
            self._leave(now)
            self._gone_until = now + GONE_S
            return
        if not self.outing.still() and self.outing.closes(now):
            return
        if self.clan_waits and self.outing is not self.clan:  # 2026-12-28: with the poisoned leader waiting for its herb it went hunting with a party
            self._goodbye("farewell_clan", "the clan's quest waits for it", now)
            return
        if status.get("class_quest") and not self.outing.own_end and now - self.life.since > QUEST_AFTER_S:
            self._goodbye("farewell_quest", "the quest of its class waits for it", now)
            return
        if self._refused is not None:  # the dead are told nothing: 2026-12-29 a leader stood in Gludin for it, 25 minutes
            told = self._refused
            self._start(told.kind, now, told.why, told.what, **told.args)
            return
        if self.trip is not None:
            if self.trip.what == "prepare" and now - self.trip.since > 12.0 and not self._told_shopping:
                self._told_shopping = True
                self._out.append(Say("party", self.talk_words.say("shopping")))
            return
        if self._stands(now) and not self.outing.own_end:
            self._goodbye("farewell_wait", "stood in a town for long", now)
        elif self.state == GATHERING:
            self._gather(now, leads)
        else:
            self._play(now, leads)

    def _goodbye(self, words: str, why: str, now: float) -> None:
        self._goodbye_with(self.talk_words.say(words), why, now)

    def _goodbye_with(self, line: str, why: str, now: float) -> None:
        self._out.append(Say("party", line, then=(self._command("leave_party", why),)))
        self._leave(now)
        self._gone_until = now + GONE_S

    def _stands(self, now: float) -> bool:
        """The party plays, but it has been in a town for :data:`STANDS_S` with nothing to do there."""
        busy = any(d.get("kind") not in (*MODES, *BIASES) for d in self._status.get("directives") or [])
        if self.state != PLAYING or busy or not (self._status.get("supplies") or {}).get("in_town"):
            self._stands_since = 0.0
            return False
        self._stands_since = self._stands_since or now
        return now - self._stands_since > STANDS_S

    def _gather(self, now: float, leads: bool) -> None:
        members = {m["name"] for m in self._status["party"] if m.get("name")}
        if now - self.since > self.outing.waits_s:
            self._goodbye("farewell_wait", "the party did not set out", now)
            return
        if self._shelter(now):
            return
        if not leads:
            if self.outing.waits(now):
                return
            self._mode("hold", now)
            if now - self.since > SILENT_S and not self.place and not self._asked_ready \
                    and any(m.get("leader") and m.get("distance") is not None for m in self._status["party"]):
                self.state = PLAYING  # a leader of few words: go with it
            return
        self._mode("hold", now)
        waited, size = now - self.since, len(members) + 1
        if self.outing.gathers(members, now):
            return
        full = self.outing.full(size, waited)
        if waited > MERGE_S and not self._asked_ready and self.outing.unites(size) and not self.promised \
                and self._merge(now):
            return
        if not full:
            if self.talk is None and not self.promised and self.outing.strangers:
                self._recruit(now)
            return
        if not self._asked_ready:
            self._asked_ready = now
            self._out.append(Say("party", self.talk_words.say("ready_ask")))
            self._prepare(now)
            return
        if members <= self._ready or now - self._asked_ready > READY_S:
            if "shots" in self._short() and self._shopped < SHOPS_BEFORE:  # nobody leads a party out without them
                self._shopped += 1
                self._out.append(Say("party", self.talk_words.say("shopping")))
                self._prepare(now, "shopping")
                return
            known = {p["place"] for p in self._status.get("places") or []}
            if not self.outing.roams:
                pass  # the outing names the place
            elif not self.place or self.place in known - {p["place"] for p in self._open_places(size)}:
                self.place = self._choose_place(now, size) or self.place  # chosen for more than have come
            if self.organizes and self.outing.roams:
                self.place_level = self._level  # the others take the level it has when it says where to go
            self.place_level = self.place_level or self._level
            if self.place:
                self._out.append(Say("party", self.outing.call()))
                self._travel(now)
            elif (self._status.get("supplies") or {}).get("in_town"):  # each by itself rather than all in the town
                self._goodbye("farewell_wait", "no place for so many", now)
                return
            else:
                self.state = PLAYING  # no place known: where they stand
            self._seen = members

    def _shelter(self, now: float) -> bool:
        """Out among the monsters: to a town, the others are waited for there."""
        in_town = (self._status.get("supplies") or {}).get("in_town")
        if self._sheltered or self.outing.away() or self._asked_ready or in_town is not False or now - self.since < SHELTER_S:
            return False
        self._sheltered = True
        self._start("town", now, "waits for the others in a safe place")
        return True

    def _play(self, now: float, leads: bool) -> None:
        status = self._status
        members = {m["name"] for m in status["party"] if m.get("name")}
        if self._shops(now):
            return
        if self.outing.plays(members, now) or self.outing is self.hunt and any(o.tempts(now) for o in self.outings):
            return
        if leads and self.outing.roams:
            if members - self._seen and self.place:
                self._out.append(Say("party", self.talk_words.say("here", place=self.place)))
            self._seen = members
            if self.life.too_hard(now) and self._move(now) or self._back_to_place(now):
                return
            if len(members) + 1 < self.size and self.talk is None and not self.promised:
                self._recruit(now)
        if self.life.lost(status, now) and self.place:
            self.life.goes_back(now)
            self._out.append(Say("party", self.talk_words.say("back_soon")))
            self._prepare(now, "return")
            return
        if now < self._gate_until:
            if any((m.get("distance") or 1e9) <= AT_GATE_NEAR for m in status["party"]):  # they have come
                self._gate_until = now
            self._mode("hold", now)
            return
        if self._gate_until:
            self._gate_until = 0.0
            self._travel(now)
            return
        if not leads and self._left_behind(now):
            self._behind_since = 0.0
            self._travel(now)
            return
        puller = self.contract.puller
        if self._apart(now):
            self._apart_since, self._fetched = 0.0, self._fetched + 1
            if self._fetched > FETCHES:
                self._goodbye("farewell_lost", "does not get to the one it follows", now)
            else:
                self._start("go_to", now, f"to {puller}, who hunts elsewhere", "catch_up", player=puller)
            return
        if self.outing.goes_first(now):
            return
        if status.get("spot_held") and puller == status.get("name") and (self._go_aside(now, "aside") or leads and self._crowded_out(now)):
            return
        healers = [n for n, r in self.contract.roles.items() if r == "healer" and n != status.get("name")]
        named = (self._mode_now().get("args") or {}).get("healer")
        healer = named if named in healers else next(iter(healers), "")  # two of them: the one it has already
        if puller == status.get("name"):
            self._mode("lead", now, **({"healer": healer} if healer else {}))
        else:
            role = "dps" if self._role == "support" else self._role
            self._mode("party_play", now, leader=puller, role=role, **({"healer": healer} if healer else {}))

    def _short(self) -> list[str]:
        """What it has the adena for and too little of, the most needed first."""
        supplies = self._status.get("supplies") or {}
        short = [lack["what"] for lack in supplies.get("lacks") or [] if lack.get("stops")]
        if (supplies.get("sold_in") or supplies.get("look_in")) and "shots" not in short:  # no merchant has them: players do
            short.append("shots")
        return short

    def _shops(self, now: float) -> bool:
        """
        Something ran out: to a town for it, or into the shops of the one it stands in (a death took it there), before
        the hunt goes on. The leader too: 2026-12-27 two led their parties for an hour and more without a shot.
        """
        short = self._short()
        if short == ["shots"] and now - self._other_shops_at <= OTHER_SHOPS_S:
            return False  # one goes for all (:class:`l2_agent.mind.errand.PartyErrand`)
        if not short or now - self._resupply_at <= RESUPPLY_S \
                or not self.outing.roams and not self._status["supplies"].get("in_town") \
                or any(m.get("attacks_me") for m in self._status.get("monsters") or []):
            return False
        self._resupply_at = now
        supplies = self._status["supplies"]
        if supplies.get("in_town") and not supplies.get("sold_in") and not supplies.get("look_in"):
            self._out.append(Say("party", self.talk_words.say("shopping")))
            self._prepare(now, "return" if self.place else "shopping")
        else:
            self._out.append(Say("party", self.talk_words.say("resupply", lack=LACK_WORDS.get(short[0], short[0]))))
            self._start("resupply", now, "out of supplies")
        return True

    def _off_place(self) -> float:
        """
        How far the middle of the party's place is, 0: not known. The place it travelled to is meant (``went``): the one
        of that name in ``places`` is for its present level and may lie 10 000 away from it.
        """
        went = self._status.get("went") or {}
        if went.get("place") == self.place:
            return float(went.get("distance") or 0.0)
        return next((float(p.get("distance") or 0.0) for p in self._status.get("places") or []
                     if p["place"] == self.place), 0.0)

    def _left_behind(self, now: float) -> bool:
        """A member went to a town on its own and is done there: the leader waits for it at the place."""
        leader = next((m for m in self._status["party"] if m.get("leader")), {})
        near = leader.get("distance") is None or leader["distance"] <= AT_PLACE  # None: PartyLife.lost
        busy = any(d.get("kind") not in (*MODES, *BIASES) for d in self._status.get("directives") or [])
        if near or busy or self._off_place() <= AT_PLACE:
            self._behind_since = 0.0
            return False
        self._behind_since = self._behind_since or now
        return now - self._behind_since > BEHIND_S

    def _apart(self, now: float) -> bool:
        """Whether the one it follows has been hunting without it for a while, on another ground of the same place."""
        puller = self.contract.puller
        other = next((m for m in self._status["party"] if m.get("name") == puller), {})
        far = other.get("distance")
        busy = any(d.get("kind") not in (*MODES, *BIASES) for d in self._status.get("directives") or [])
        if far is None or far <= APART or busy or not self.outing.roams:  # the clan's hunt marches together (Rally.march)
            self._apart_since = 0.0
            self._fetched = 0 if far is not None and far <= APART else self._fetched
            return False
        self._apart_since = self._apart_since or now
        hunts = far <= AT_PLACE or other.get("in_town") is False and not (far > ABROAD and 0.0 < self._off_place() <= AT_PLACE)
        return now - self._apart_since > (APART_S if hunts else APART_LONG_S)

    def _back_to_place(self, now: float) -> bool:
        """The leader stands in a town after a death, or where no monsters are: to the place, or on to another one."""
        off = self._off_place()
        empty = self.life.empty(self._status, now) or self.contract.puller != self._status.get("name") \
            and self.life.nobody_near(now)
        if off <= AT_PLACE:
            self._calls = 0
        else:
            if self._calls and now - self._called_at < CALLS_S:
                return False
            if self._calls >= CALLS and self._move(now):
                return True  # it does not get there
            self._calls, self._called_at = self._calls + 1, now
            self._out.append(Say("party", self.talk_words.say("go", place=self.place)))
            self._prepare(now, "return")
            return True
        if self.outing.roams and self.life.thin(self._status, now) and not empty:
            self.life.moved_on(now)
            return self._go_aside(now, "aside_thin") or self._move(now, "thin")
        if not empty:
            return False
        self.life.moved_on(now)
        if off <= IN_PLACE:
            return self._move(now, "empty")
        self._out.append(Say("party", self.talk_words.say("go", place=self.place)))
        self._travel(now)
        return True

    def _go_aside(self, now: float, why: str) -> bool:
        """
        Who leads the fight goes to another spot of the same place, the others behind it: another party was here first, or
        there are too few monsters. Not again and again (:data:`ASIDES`).
        """
        place, times, at = self._aside
        times = times if place == self.place else 0
        if not self.outing.roams or not self.place or times >= ASIDES or now - at < ASIDE_S or self._off_place() > AT_PLACE \
                or self.contract.puller != self._status.get("name") or any(m.get("attacks_me") for m in self._status.get("monsters") or []):
            return False
        self._aside = (self.place, times + 1, now)
        self.life.moved_on(now)
        self._out.append(Say("party", self.talk_words.say(why)))
        self._start("travel", now, "another spot of the place", "aside", place=self.place, level=self.place_level or self._level,
                    elsewhere=True)
        return True

    def _crowded_out(self, now: float) -> bool:
        """The leader has tried the other spots of the place and still stands beside another party: to another place."""
        place, times, at = self._aside
        if not self.outing.roams or place != self.place or times < ASIDES or now - at < ASIDE_S:
            return False
        self._aside = (place, times, now)
        return self._move(now, "busy")

    def _move(self, now: float, why: str = "move") -> bool:
        """The leader takes the party to another place: an easier one, or (``empty``, ``thin``) where there is more to fight."""
        if (moved := self.outing.moves(why, now)) is not None:
            return moved
        self._bad[self.place] = now
        place = self._choose_place(now, len(self._status.get("party") or []) + 1)
        self.life.moved()
        self._way_deaths = self._fetched = 0
        if not place or place == self.place:
            return False
        self.place, self.place_level, self._calls = place, self._level, 0
        self._out.append(Say("party", self.talk_words.say(why, place=place)))
        self._travel(now)
        return True

    def _parted(self, now: float) -> None:
        """No party any more: it fell apart or it left."""
        if self.expected[0]:  # its leader took it along to another one
            self._goes_over(self.expected[0], now)
            return
        if self.state == GATHERING and self.organizes and not self._went and self.outing.strangers:
            self.state = SEEKING  # the only member left again before they went: look on
            return
        self._leave(now)

    def _remember(self, now: float) -> None:
        """The place it goes away from, when the party died there again and again: with the next party neither."""
        if self.place and self.life.too_hard(now):
            self._bad[self.place] = now

    def _leave(self, now: float, rests: bool = True) -> None:
        self._remember(now)
        self.state, self.since, self.organizes, self.place = ALONE, now, False, ""
        self._refused = None
        self.trip, self.talk, self._went, self._calls = None, None, False, 0
        self.outing.ended(now)
        self.outing = self.hunt
        self.promised.clear()
        self.contract = PartyContract()
        if rests:
            self.wish.parted(now)
        self._weigh_at = now + WEIGH_S

    # -- commands that take a while --------------------------------------------------------------------------------------------

    def _start(self, kind: str, now: float, why: str, what: str = "", **args) -> None:
        command = self._command(kind, why, ttl=900.0, **args)
        self.trip, self._refused = Trip(command["id"], what or kind, now, args, kind, why), None
        self._out.append(command)

    def _prepare(self, now: float, what: str = "prepare") -> None:
        self._told_shopping = what != "prepare"
        self._asked_ready = self._asked_ready or now
        self._start("prepare", now, "looks the bag over before the hunt", what, trip=True)

    def _travel(self, now: float) -> None:
        self._went = True
        puller = self.contract.puller
        args = {"leader": puller} if puller and puller not in ("me", self._status.get("name")) else {}
        if more := self.outing.way():
            args |= more
        elif self._way_deaths:
            args["alone"] = False  # it died there by itself once: not again without the others
        self._start("travel", now, "to the party's place", place=self.place, level=self.place_level or self._level, **args)

    def _arrived(self, ok: bool, note: str, now: float) -> None:
        """The end of a command that took a while."""
        trip, self.trip = self.trip, None
        if trip.owner is not None:
            trip.owner.done(trip, ok, note, now)
            return
        if self.state not in (GATHERING, PLAYING):
            return
        if trip.what == "prepare":
            short = [LACK_WORDS[w] for w in LACK_WORDS if f"{w} " in note] if not ok or "short" in note else []
            key, words = ("ready_less", {"lack": short[0]}) if short else ("ready", {})
            if self._status.get("party_leader") != "me":
                self._out.append(Say("party", self.talk_words.say(key, **words)))
        elif trip.what == "resupply":
            if not ok:
                self._resupply_at = now - RESUPPLY_S + RESUPPLY_AGAIN_S
        elif trip.what == "regroup":
            self._prepare(now, "return")
        elif trip.what == "return":
            self._travel(now)
        elif trip.what == "fetch":
            self._travel(now)
        elif trip.what == "aside":
            if not ok and self._status.get("party_leader") == "me" and not self._status.get("dead"):
                self._move(now, "busy")
        elif trip.what == "travel":
            if ok and self.state == GATHERING and self._status.get("party_leader") != "me":
                self._out.append(Say("party", self.talk_words.say("arrived")))
            if not ok:
                self.life.goes_back(now)
            self.state = PLAYING
            if self.outing.arrived(ok, note, now):
                pass
            elif ok and note.startswith(WITH):  # they set out from the gatekeeper together: no call to the place meanwhile
                self._calls, self._called_at = max(self._calls, 1), now
            elif note.startswith(NO_WAY) and self._status.get("party_leader") == "me" and not self._move(now):
                self._goodbye("farewell_wait", "no place to go to", now)
            elif note in (NOBODY, AHEAD):
                self._alone_at_gate(note, now)

    def _alone_at_gate(self, note: str, now: float) -> None:
        """At the gatekeeper's exit without company, and the way on is too hard for one: nobody walks it alone."""
        if self._status.get("party_leader") == "me":
            if note == NOBODY and self._calls < CALLS:  # it calls them once more
                self._calls, self._called_at = self._calls + 1, now
                self._out.append(Say("party", self.talk_words.say("go", place=self.place)))
                self._prepare(now, "return")
            elif not self._move(now):
                self._goodbye("farewell_wait", "nobody comes to the place", now)
        elif self._gates >= AT_GATE or self._way_deaths and note == NOBODY:  # the others are there: they may fetch it
            self._goodbye("farewell_lost", "nobody to pass the monsters with", now)
        else:
            self._gates, self._gate_until = self._gates + 1, now + AT_GATE_S
            self._out.append(Say("party", self.talk_words.say("at_gate" if note == AHEAD else "where")))

    def _mode_now(self) -> dict:
        """The mode of play the status shows."""
        return next((d for d in self._status.get("directives") or [] if d.get("kind") in
                     ("hold", "free", "lead", "party_play")), {"kind": "hold", "id": "default"})

    def _mode(self, kind: str, now: float, **args) -> None:
        """
        The mode of play, sent when the status shows another one. Who leads hears of another healer too: 2026-12-26
        leaders waited up to 106 minutes for one that had left the party.
        """
        mode = self._mode_now()
        has, sent = mode.get("args") or {}, (kind, args.get("leader"), args.get("healer"), args.get("raid"), args.get("rift"))
        same = mode.get("kind") == kind and (kind != "party_play" or has.get("leader") == args["leader"]) \
            and (kind != "lead" or (has.get("healer") or "") == (args.get("healer") or "")) and has.get("raid") == args.get("raid") and has.get("rift") == args.get("rift")
        if same or now - self._mode_at < MODE_S and self._mode_sent == sent:
            return
        if kind == "free" and mode.get("kind") == "hold" and mode.get("id") != "default" and self.state == ALONE \
                and not str(mode.get("id")).startswith("p"):
            return  # a player told it to wait
        self._mode_at, self._mode_sent = now, sent
        self._out.append(self._command(kind, "alone again" if kind == "free" else f"{self.state} with the party", **args))


def _role_of(class_id: int) -> str:
    from ..roles import party_role  # noqa: PLC0415 (reads the skill data)

    return party_role(class_id)


__all__ = ["ALONE", "GATHERING", "PLAYING", "SEEKING", "Ad", "PartyFinder", "Say"]
