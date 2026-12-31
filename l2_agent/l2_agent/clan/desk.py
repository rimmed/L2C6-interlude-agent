"""
The clan in the character's day: what it may do about its clan now and how much it wants each step
(:meth:`ClanDesk.options`, for :meth:`character.Character.options`), and the steps themselves (:meth:`ClanDesk.run`).

A player without a clan that is a founder by its nature founds one; a member gives adena to the clan's warehouse; the
leader sets the ranks, raises the clan's level, learns its skills, founds the academy and the guards, bids on a hall.
The talk (ads, asking to join, invitations, goodbyes) is the society's part (:mod:`l2_agent.society.clan_talk`): it
reads :meth:`ClanDesk.brief` in the status and sends the mind's clan commands.
"""

from __future__ import annotations

import logging
import random
import time
from pathlib import Path

from l2_client import packets

from ..dialog import Talker
from ..session import Session
from ..trade import Trader
from ..travel import Traveller
from .ambition import CLAN_LEVEL as AMBITION_LEVEL
from .ambition import PART_MONSTERS
from .ambition import QUEST as AMBITION_QUEST
from .ambition import ClanAmbition
from .muster import LATER, MUSTER
from .bank import ClanBank
from .calendar import ClanCalendar
from .charter import ClanCharter, clan_name
from .choice import ClanChoice
from .growth import ADENA, CALL_GIFT_EVERY_S, CALL_S, ITEM, ClanDuty, ClanGrowth, ClanNeed
from .hall import HALL_LEVEL, HallDesk
from .leader import DEPUTY, OFFICER, RANK_PRIVILEGES, ClanLeader
from .leaning import ClanLeaning
from .memory import ClanMemory
from .office import (
    ACADEMY_LEVEL,
    ALLIANCE_LEVEL,
    FOUNDER_LEVEL,
    KNIGHTS_COST,
    KNIGHTS_LEVEL,
    LEVELS,
    MAX_LEVEL,
    NO_MASTER,
    ROYAL_GUARD_COST,
    ROYAL_GUARD_LEVEL,
    WAREHOUSE_LEVEL,
    ClanOffice,
)
from .proof import CLAN_LEVEL as PROOF_LEVEL
from .proof import DELIVER, DONE, START, AllianceProof
from .proof import QUEST as PROOF_QUEST
from .state import Privilege

log = logging.getLogger(__name__)

#: a step that failed is not tried again for so long
AGAIN_S = 3600.0
#: ... but one that only found no village master (a late answer of the knowledge service) is tried again soon
NO_MASTER_AGAIN_S = 300.0
#: a part of the clan's quest that did not get on is tried again after so long: others wait for it, and a poison runs
QUEST_PAUSE_S = 20.0
#: a leader leaves everything else for the quest this long after it got on last (a clan that does not come ...)
QUEST_PATIENCE_S = 5400.0
#: how much a part of it under way is wanted: before a shop of its own, after the potions for the way
UNDER_WAY = 0.98
#: the leader looks into the clan's warehouse this often
BANK_EVERY_S = 4 * 3600.0
#: ... and this often while it waits for a thing it called the clan for
CALLED_BANK_EVERY_S = 1800.0
#: the status brings the memory up to the game this often
WATCH_EVERY_S = 10.0
#: what a graduate of an academy gets
ACADEMY_CIRCLET = 8181
#: "after a member is dismissed the clan must wait a day before accepting a new one": to who expels, and to who invites
DISMISSED_LATELY = 231
#: the clan's data are asked for this often while the character's alliance is not the one they name
ALLY_ASK_S = 60.0
#: members listed in the brief at most
MEMBERS_SHOWN = 60
#: a member does the part of the clan's quest it was sent on for so long
ERRAND_S = 4 * 3600.0
#: a part that cannot be done as things are is tried so often, then it is closed for so long and the leader hears of it
ERRAND_TRIES, ERRAND_CLOSED_S = 3, 2 * 3600.0
#: ... and so is one it died so often at. 2026-12-28 five members died 33 times in an hour on their way to the giants, one by
#: one, and one five times at the shamans of the third herb
ERRAND_DEATHS = 3
#: where the leader said it hunts is good for so long
PLACE_S = 900.0
STEPS = ("create", "ranks", "level_up", "give", "handed", "bring", "quest", "errand", "bank", "skills", "academy", "guard", "knights",
         "halls", "bid", "ally", "own", "leave")


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _unit_name(clan: str, tail: str) -> str:
    """A name for a unit of the clan: letters and digits, 16 at most."""
    return (clan[:16 - len(tail)] + tail)[:16]


class ClanDesk:
    """One character's clan business."""

    def __init__(self, session: Session, agent: str, persona, traveller: Traveller, talker: Talker, trader: Trader,
                 state_dir: Path, reserve: int = 0, rng: random.Random | None = None, plan=None, own: str = ""):
        self.session = session
        self.persona = persona
        self.rng = rng or random.Random()
        self._reserve = reserve
        #: adena put aside for the character's own purposes (``Savings.besides``): no gift for the clan
        self.kept = lambda: 0
        self.leaning = ClanLeaning.of(persona)
        if plan is not None:  # what the player wants tonight (``l2_agent.aims``)
            self.leaning = self.leaning.lifted(plan.lift("clan"), plan.lift("lead"))
        self.memory = ClanMemory(agent, Path(state_dir) / "clan" / f"{own or agent}.json")
        self.choice = ClanChoice(self.leaning, self.memory, self.rng)
        self.leader = ClanLeader(self.leaning, self.memory, rng=self.rng)
        self.calendar = ClanCalendar(self.leaning)
        self.growth = ClanGrowth()
        self.duty = ClanDuty(self.leaning, self.rng)
        self.office = ClanOffice(session, traveller, talker)
        self.bank = ClanBank(session, traveller, trader)
        self.hall = HallDesk(session, traveller, talker)
        #: it counts the character's deaths
        self.fighter = getattr(traveller, "fighter", None)
        #: the clan's quest for its fourth level (the character gives it its quest runner and hunter)
        self.proof: AllianceProof | None = None
        #: ... and the one for its fifth
        self.ambition: ClanAmbition | None = None
        #: the player's other characters beside this one that are in no clan: [(name, object id)] (``Pilot.clanless``)
        self.windows = lambda: []
        #: why the character leaves its clan (set before the request, read when the server lets it go)
        self.leaving = ""
        self.refusal = ""
        self._failed: dict[str, float] = {}
        self._invited_own: dict[str, float] = {}
        self._rank_asked: set[str] = set()
        self._watched_at = 0.0
        self._ally_asked_at = 0.0
        #: the newest message about the day without new members that was read
        self._closed_heard = 0.0
        #: a leader: when a member said last that it put something into the warehouse
        self._put_at = 0.0

    # ------------------------------------------------------------------
    # What is
    # ------------------------------------------------------------------

    @property
    def state(self):
        return self.session.clan

    @property
    def is_leader(self) -> bool:
        return self.state.is_leader(self.session.char.name)

    def may(self, what: Privilege) -> bool:
        return self.is_leader or self.state.may(int(getattr(self.session.char, "clan_privileges", 0) or 0), what)

    def watch(self, now: float | None = None) -> None:
        """Bring the memory up to the game: joined, left or thrown out, who of the clan is seen, how quiet it is."""
        now = time.time() if now is None else now
        self._watched_at = now
        s, m, state = self.session, self.memory, self.state
        if state.in_clan and state.listed_at:
            if m.current.get("clan") != state.name:
                if m.current.get("clan"):
                    m.left("expelled", now)
                m.joined(state.name, now)
                m.save()
            own = state.member(s.char.name)
            if own is not None and m.current.get("unit") != own.pledge_type:
                m.current["unit"] = own.pledge_type
                m.save()
            others = [member.name for member in state.online() if member.name != s.char.name]
            m.watch(len(others), now)
            m.saw_members([*others, s.char.name], now)
            if int(getattr(s.char, "ally_id", 0) or 0) != state.ally_id and now - self._ally_asked_at > ALLY_ASK_S:
                # into an alliance or out of it: only the UserInfo says so, the clan's data are asked for
                self._ally_asked_at = now
                s.send(packets.build_request_pledge_member_list())
            for at, msg in list(s.system_messages):
                if msg == DISMISSED_LATELY and at > self._closed_heard:
                    self._closed_heard = at
                    if m.closed(at):
                        m.save()
            self._ask_rank()
        elif not state.in_clan and m.current and (self.leaving or not state.settling(now)):
            was_leader = bool(m.charter)
            # the second class ends the academy: the server lets the member go with a circlet
            graduated = m.current.get("unit") == packets.PLEDGE_ACADEMY and s.item_count(ACADEMY_CIRCLET) > 0
            m.left(self.leaving or ("graduated" if graduated else "expelled"), now, leader=was_leader and self.leaving == "dissolved")
            self.leaving = ""
            m.save()

    def _ask_rank(self) -> None:
        """The member list has no ranks: the leader asks for one member's at a time."""
        if not self.is_leader:
            return
        name = next((member.name for member in self.state.members.values()
                     if not member.grade and member.name not in self._rank_asked
                     and not self.state.is_leader(member.name)), None)
        if name is not None:
            self._rank_asked.add(name)
            self.session.send(packets.build_request_pledge_member_power_info(name))

    def missing(self) -> dict:
        """What the clan's next level still needs, with what lies in the clan's warehouse counted in."""
        return self.office.missing(self.state, self.bank.adena or 0, self.bank.items)

    # ------------------------------------------------------------------
    # The leader's call and the member's answer
    # ------------------------------------------------------------------

    def called(self, need: dict, now: float | None = None) -> bool:
        """The leader called the clan for a need (heard in the clan's chat): the member keeps it for a while."""
        heard = ClanNeed.load(need)
        if heard is None or not self.state.in_clan or self.is_leader:
            return False
        self.memory.current["call"] = {**heard.dump(), "at": time.time() if now is None else now}
        self.memory.save()
        return True

    def call(self, now: float | None = None) -> ClanNeed | None:
        """The need the character knows of: the leader's own for its clan, a member's as it heard it."""
        now = time.time() if now is None else now
        if not self.state.in_clan:
            return None
        if self.is_leader:
            return self.growth.need(self.state.level, self.missing())
        heard = self.memory.current.get("call")
        if not heard or now - float(heard.get("at") or 0.0) > CALL_S or int(heard.get("level") or 0) <= self.state.level:
            return None  # old, or the clan has that level by now
        return ClanNeed.load(heard)

    def _founds(self, now: float) -> bool:
        """The player is about to found a clan of its own."""
        lean, state = self.leaning, self.state
        return not state.in_clan and lean.founder and not state.invite and self.memory.can_create(now) \
            and self.memory.can_join(now) and self.session.char.level >= FOUNDER_LEVEL + int(30 * (1.0 - lean.leadership))

    def saving(self) -> tuple[int, int]:
        """Adena and SP a leader (or who is about to found a clan) keeps for its next level: not for shops and trainers."""
        state = self.state
        if self._founds(time.time()):  # 2026-12-28: one spent half its adena on gear three minutes before it founded
            return LEVELS[1].adena, LEVELS[1].sp
        if not state.in_clan or not self.is_leader or state.level >= MAX_LEVEL:
            return 0, 0
        cost = LEVELS[state.level + 1]
        return self.growth.saved(state.level, self.missing(), cost.adena, cost.sp)

    def hands(self, now: float | None = None) -> int:
        """
        Adena a member hands to its leader in a trade when they meet: the clan has no warehouse yet, the leader called
        for the first level's price, and the member is as willing as it would be at a warehouse.
        """
        now = time.time() if now is None else now
        state = self.state
        if not state.in_clan or self.is_leader or state.level >= WAREHOUSE_LEVEL:
            return 0
        need = self.call(now)
        if need is None or need.kind != ADENA or now - float(self.memory.current.get("gave_at", 0.0)) < CALL_GIFT_EVERY_S:
            return 0
        return self.duty.gift(need, self.session.adena, self.reserve)

    @property
    def reserve(self) -> int:
        """The adena a gift to the clan leaves it."""
        return self._reserve + self.kept()

    def told_of_gift(self, now: float | None = None) -> bool:
        """A member said that something for the clan lies in the warehouse now: the leader goes to look."""
        if not self.is_leader:
            return False
        self._put_at = time.time() if now is None else now
        return True

    def _gave(self, adena: int, item: int = 0) -> None:
        """A member's gift for its clan's chat (the status carries it)."""
        self.memory.current["gift"] = {"adena": int(adena), "item": int(item), "at": time.time()}

    def sent(self, errand: dict, now: float | None = None) -> bool:
        """The leader sent the member on a part of the clan's quest (agreed in the clan's chat)."""
        if self.quest(int(errand.get("quest") or 0)) is None or not self.state.in_clan or self.is_leader \
                or not errand.get("part"):
            return False
        now = time.time() if now is None else now
        if errand["part"] == LATER:  # the muster is over
            if (self.memory.current.get("errand") or {}).get("part") == MUSTER:
                self.memory.current.pop("errand")
                self.memory.save()
            return True
        told = {"quest": int(errand.get("quest") or 0), "part": str(errand["part"]), "monster": int(errand.get("monster") or 0)}
        closed = self.closed(now)
        if closed is not None and closed.get("quest") == told["quest"] and closed.get("part") == told["part"] \
                and (closed.get("monster") == told["monster"] or told["part"] in PART_MONSTERS):
            return False  # tried again and again a while ago
        errand_now = self.memory.current.get("errand")
        if errand.get("x") is not None and errand.get("y") is not None:
            told["place"] = [int(errand["x"]), int(errand["y"]), now]
            if errand_now and all(errand_now.get(key) == told[key] for key in ("quest", "part", "monster")):
                errand_now["place"] = told["place"]  # the same part, only where the leader is by now: no new order
                return True
        self.memory.current["errand"] = {**told, "at": now}
        self.memory.save()
        return True

    def closed(self, now: float) -> dict | None:
        """The part of the clan's quest the member could not do and leaves alone for now."""
        closed = self.memory.current.get("errand_closed")
        return closed if closed and now - float(closed.get("at") or 0.0) <= ERRAND_CLOSED_S else None

    def errand(self, now: float | None = None) -> dict | None:
        """The part of the clan's quest the member is on; one that carries a thing of it is on its way to the leader."""
        now = time.time() if now is None else now
        if not self.state.in_clan or self.is_leader:
            return None
        errand = self.memory.current.get("errand")
        if errand and now - float(errand.get("at") or 0.0) <= ERRAND_S \
                and (quest := self.quest(int(errand["quest"]))) is not None and quest is self.quest_of(self.state.level):
            return errand  # until the clan has the level the quest is for
        if self.proof is not None and self.proof.holds():
            return {"quest": PROOF_QUEST, "part": DELIVER, "monster": 0, "at": now}
        return None

    def quest(self, quest_id: int) -> AllianceProof | ClanAmbition | None:
        """The clan's quest ``quest_id`` as this character plays it."""
        return {PROOF_QUEST: self.proof, AMBITION_QUEST: self.ambition}.get(quest_id)

    def quest_of(self, level: int) -> AllianceProof | ClanAmbition | None:
        """The quest a clan of this level needs for the next one."""
        return {PROOF_LEVEL: self.proof, AMBITION_LEVEL: self.ambition}.get(level)

    @staticmethod
    def _under_way(quest: AllianceProof | ClanAmbition, now: float) -> bool:
        """The clan is at it: begun and not done, or just given up to be begun anew."""
        stage = quest.stage()
        return stage != DONE and (stage != START or now - quest.anew_at <= QUEST_PATIENCE_S)

    def pressing(self, now: float | None = None) -> str:
        """
        The step the clan waits for now, ``""``: none. The character does nothing else before it: a member sent on a
        part of the clan's quest, a leader whose quest is under way and got on lately.
        """
        now = time.time() if now is None else now
        if not self.state.in_clan or not self.state.listed_at:
            return ""
        if not self.is_leader:
            return "errand" if self.errand(now) is not None else ""
        quest = self.quest_of(self.state.level)
        if quest is not None and quest.stage() == DONE and not self.missing() and self._open("level_up", now):
            return "level_up"  # the clan got the thing together: it is not carried round the market first
        if quest is None or not self._under_way(quest, now) or quest.rests(now):
            return ""
        mark = str(quest.brief(True))
        kept = self.memory.current.get("quest_mark") or ["", 0.0]
        if kept[0] != mark:
            kept = self.memory.current["quest_mark"] = [mark, now]
            self.memory.save()
        return "quest" if now - kept[1] <= QUEST_PATIENCE_S else ""

    def wanted(self) -> dict[int, int]:
        """Things the clan needs that this character would hunt for: item id -> what one is worth to it."""
        need = self.call()
        if need is None or need.kind != ITEM or self.session.item_count(need.item) > 0:
            return {}
        worth = self.duty.goes_for(need, int(self.session.char.level))
        if self.is_leader:
            worth *= 2  # its own clan: twice as keen
        return {need.item: int(worth)} if worth else {}

    def brief(self) -> dict:
        """The player and its clan for the status: the society's clan talk and a planner read it."""
        now = time.time()
        if now - self._watched_at >= WATCH_EVERY_S:  # in a party the options are not looked at for hours
            self.watch(now)
        s, m, state = self.session, self.memory, self.state
        out: dict = {**self.leaning.brief(), "can_join": m.can_join(now), "can_create": m.can_create(now)}
        if state.invite:
            out["invite"] = {"clan": state.invite["clan"], "by": state.invite["requester_id"],
                             "unit": state.invite["pledge_type"]}
        if state.ally_invite:
            out["ally_invite"] = {"ally": state.ally_invite["ally"], "by": state.ally_invite["requester_id"]}
        if not state.in_clan:
            return out
        leads = self.is_leader
        out.update({"since": m.current.get("joined", 0.0), "given": m.current.get("given", 0), "leader": leads,
                    "may_invite": self.may(Privilege.INVITE_MEMBER), "may_expel": self.may(Privilege.REMOVE_MEMBER),
                    "room": state.room(), "quiet_s": round(now - m.quiet_since) if m.quiet_since else 0,
                    "units": {str(unit): state.room(unit) for unit in state.units}})
        need = self.call(now)
        if need is not None:
            out["call"] = need.dump()
        if m.current.get("gift"):
            out["gift"] = m.current["gift"]
        if not leads and (hand := self.hands(now)):
            out["hand"] = hand
            leader = state.member(state.leader)
            out["leader_online"] = bool(leader is not None and leader.online)
        if leads and (quest := self.quest_of(state.level)) is not None:
            out["quest"] = quest.brief(True)
            if quest is self.ambition and (ground := quest.ground()) is not None:
                out["quest"]["ground"] = list(ground)
            if quest is self.ambition and (muster := quest.gathers(now)) is not None:
                out["quest"]["muster"] = muster
        else:
            if (errand := self.errand(now)) is not None:
                out["errand"] = {**errand, **self.quest(int(errand["quest"])).brief(False)}
                if errand["part"] == MUSTER:  # whose invitation it takes
                    out["errand"]["mates"] = [member.name for member in state.online() if member.name != s.char.name]
            if (closed := self.closed(now)) is not None:
                out["errand_closed"] = closed
        if waits := self.pressing(now):
            out["pressing"] = waits
        if not leads and self.proof is not None and self.proof.gave():
            out["gave_symbol"] = True
            if herb := self.proof.herb():
                out["herb"] = herb
        if leads or out["may_invite"]:
            out["recruits"] = self.leader.recruits
            members = sorted(state.members.values(), key=lambda member: (not member.online, member.name))
            out["members"] = [{"name": member.name, "level": member.level, "online": member.online,
                               "grade": member.grade, "unit": member.pledge_type,
                               "seen": round(m.members_seen.get(member.name, 0.0))}
                              for member in members[:MEMBERS_SHOWN]]
        if leads:
            out.update({"charter": self.leader.charter.dump(), "needs": self.missing(), "bank": self.bank.adena,
                        "next": self.growth.step(state.level, self.missing()),
                        "ally_leads": bool(state.ally_id) and state.ally_id == state.clan_id,
                        "bid": self.hall.bid_on or None})
        return out

    # ------------------------------------------------------------------
    # What to do
    # ------------------------------------------------------------------

    def _open(self, step: str, now: float) -> bool:
        return now - self._failed.get(step, 0.0) > AGAIN_S

    def options(self) -> list[tuple[tuple, float]]:
        """The clan steps open to the character now and how much the player wants each."""
        now = time.time()
        self.watch(now)
        s, state, lean = self.session, self.state, self.leaning
        out: list[tuple[tuple, float]] = []

        def offer(step: str, score: float) -> None:
            if self._open(step, now):
                out.append((("clan", step), _clamp(score)))

        if not state.in_clan:
            if self._founds(now):
                offer("create", 0.3 + 0.5 * lean.leadership)
            return out
        if not state.listed_at:
            return out
        gift = self.choice.gift(s.adena, self.reserve, now, s.char.level) if state.level >= WAREHOUSE_LEVEL else 0
        need = None if self.is_leader else self.call(now)
        if need is not None and state.level >= WAREHOUSE_LEVEL:
            if need.kind == ADENA and now - float(self.memory.current.get("gave_at", 0.0)) >= CALL_GIFT_EVERY_S \
                    and self.duty.gift(need, s.adena, self.reserve):
                offer("give", 0.45 + 0.3 * lean.loyalty + 0.15 * lean.affinity)  # the leader asked: sooner than by itself
                gift = 0
            elif need.kind == ITEM and s.item_count(need.item) > 0:
                offer("bring", 0.5 + 0.3 * lean.loyalty)
        if gift:
            offer("give", 0.25 + 0.3 * lean.loyalty + 0.15 * lean.affinity)
        own = self.windows()
        if own and self.may(Privilege.INVITE_MEMBER) and state.room() > 0 \
                and any(now - self._invited_own.get(name, 0.0) > 600.0 for name, _ in own):
            offer("own", 0.7)
        if not self.is_leader:
            if self.errand(now) is not None:
                offer("errand", UNDER_WAY)
            return out
        quest = self.quest_of(state.level)
        if quest is not None and not quest.rests(now) and (stage := quest.stage()) != DONE:
            if self._under_way(quest, now):
                offer("quest", UNDER_WAY)  # the members wait for it, and the poison does not
            elif quest.may_start():
                offer("quest", 0.55)
        if not self.memory.charter:  # a clan made for it (by a GM, or before this code): it writes its charter now
            self.leader.charter = ClanCharter.draw(self.persona, s.char.level, self.rng)
            self.memory.charter = self.leader.charter.dump()
        if not self.memory.current.get("ranks_set"):
            offer("ranks", 0.9)
        asked = self.call(now)  # a thing asked for may lie in the warehouse by now: the leader looks more often
        looks_every = CALLED_BANK_EVERY_S if asked is not None and asked.kind == ITEM else BANK_EVERY_S
        if state.level >= WAREHOUSE_LEVEL and (self.bank.adena is None or now - self.bank.seen_at > looks_every):
            offer("bank", 0.3 + 0.2 * getattr(self.persona, "conscientiousness", 0.5) + (0.2 if asked is not None else 0.0))
        elif state.level >= WAREHOUSE_LEVEL and self._put_at > self.bank.seen_at:
            offer("bank", 0.65)  # a member says that something lies there
        missing = self.missing()
        if state.level < MAX_LEVEL and not missing:
            offer("level_up", 0.85)
        if state.level >= ACADEMY_LEVEL and self.leader.charter.academy and packets.PLEDGE_ACADEMY not in state.units:
            offer("academy", 0.6)
        keep = LEVELS[state.level + 1].reputation if state.level < MAX_LEVEL else 0
        if state.level >= ACADEMY_LEVEL and self.office.learnable(state, keep):
            offer("skills", 0.6)
        if state.room() == 0 and self._captain() is not None:
            guards = sum(1 for unit in packets.PLEDGE_ROYAL_GUARDS if unit in state.units)
            knights = sum(1 for unit in packets.PLEDGE_KNIGHTS if unit in state.units)
            if state.level >= ROYAL_GUARD_LEVEL and guards < 2 and state.reputation - ROYAL_GUARD_COST >= keep:
                offer("guard", 0.55)
            elif state.level >= KNIGHTS_LEVEL and knights < 2 * guards and state.reputation - KNIGHTS_COST >= keep:
                offer("knights", 0.5)
        if state.level >= HALL_LEVEL and self.leader.charter.wants_hall and not state.hall_id:
            if self.hall.stale(now):
                offer("halls", 0.3)
            elif not self.hall.bid_on and self.hall.affordable(self.bank.adena or 0) is not None:
                offer("bid", 0.6)
        if state.level >= ALLIANCE_LEVEL and not state.ally_id and self.leader.charter.kind == "fame":
            offer("ally", 0.3)
        return out

    def _captain(self) -> str | None:
        """A member to lead a new guard or order: an officer of the main clan that leads no unit yet."""
        state = self.state
        leading = {unit.get("leader", "").lower() for unit in state.units.values()}
        fit = [member for member in state.unit(packets.PLEDGE_MAIN)
               if member.grade in (DEPUTY, OFFICER) and member.name.lower() not in leading
               and not state.is_leader(member.name)]
        return max(fit, key=lambda member: member.level).name if fit else None

    def steer(self, **wishes) -> None:
        """A planner's wishes for the clan it leads (:meth:`leader.ClanLeader.steer`)."""
        self.leader.steer(**wishes)
        self.memory.save()

    # ------------------------------------------------------------------
    # Doing it
    # ------------------------------------------------------------------

    def run(self, what: str, **args) -> bool:
        """Do a clan step; false with :attr:`refusal` when it did not work."""
        self.refusal = ""
        step = getattr(self, f"_{what}", None) if what in STEPS else None
        if step is None:
            self.refusal = f"no clan step {what}"
            return False
        ok = bool(step(**args))
        if not ok:
            self.refusal = self.refusal or self.office.refusal or self.bank.refusal or self.hall.refusal
            if what in ("quest", "errand"):
                self.session.idle(QUEST_PAUSE_S)
            else:
                soon = AGAIN_S - NO_MASTER_AGAIN_S if self.refusal == NO_MASTER else 0.0
                self._failed[what] = time.time() - soon
            log.info("Clan step %s failed: %s", what, self.refusal)
        self.watch()
        self.memory.save()
        return ok

    def _create(self, name: str = "") -> bool:
        s = self.session
        charter = ClanCharter.draw(self.persona, s.char.level, self.rng)
        taken = {known[0] for known in self.state.names.values()} | set(self.memory.clans)
        for _ in range(2):  # a name may be taken: one more try with another
            wanted = name or clan_name(self.rng, taken)
            if self.office.create(wanted):
                self.leader.charter, self.memory.charter = charter, charter.dump()
                self.memory.joined(wanted)
                return True
            taken.add(wanted)
            name = ""
        return False

    def _ranks(self) -> bool:
        s = self.session
        if not self.is_leader:
            self.refusal = "only the leader sets the ranks"
            return False
        for grade, mask in RANK_PRIVILEGES.items():
            s.send(packets.build_pledge_power(grade, int(mask)))
            s.idle(self.rng.uniform(0.6, 1.5))
        self.memory.current["ranks_set"] = True
        return True

    def _level_up(self) -> bool:
        s, state = self.session, self.state
        if state.level >= MAX_LEVEL:
            self.refusal = "the clan is at the top level"
            return False
        cost = LEVELS[state.level + 1]
        if s.adena < cost.adena and (self._no_warehouse() or self.bank.take(cost.adena - s.adena) <= 0):
            return False
        if cost.item and s.item_count(cost.item) < 1 and self.bank.items.get(cost.item, 0) > 0 \
                and self.bank.take_item(cost.item) <= 0:  # a member brought it
            return False
        return self.office.level_up()

    def _no_warehouse(self) -> bool:
        """The clan is too young for a warehouse (sets the refusal)."""
        if self.state.level >= WAREHOUSE_LEVEL:
            return False
        self.refusal = f"the clan has a warehouse from level {WAREHOUSE_LEVEL} on"
        return True

    def _quest(self) -> bool:
        """The leader's next step of the clan's quest."""
        quest = self.quest_of(self.state.level)
        if quest is None or not self.is_leader:
            self.refusal = "no quest of the clan to lead now"
            return False
        ok = quest.lead()
        self.refusal = quest.refusal
        return ok

    def _errand(self) -> bool:
        """The member's part of the clan's quest, as far as it goes now."""
        errand = self.errand()
        if errand is None:
            self.refusal = "sent on no part of the clan's quest"
            return False
        quest = self.quest(int(errand["quest"]))
        sent = self.memory.current.get("errand")
        fighter = self.fighter
        died, before = int(errand.get("deaths") or 0), getattr(fighter, "deaths", 0)

        def deaths() -> int:
            """How often it died at this part; its party's deaths are none of it."""
            return 0 if errand["part"] == MUSTER else died + max(getattr(fighter, "deaths", 0) - before, 0)

        def called_off() -> bool:
            """The leader sent it on something else meanwhile, the clan has the level already, or it died too often."""
            if deaths() >= ERRAND_DEATHS:
                return True
            if self.state.settling(time.time()):
                return False  # the server sends the list of members anew. 2026-12-28 that broke off three hunts for a herb
            return self.memory.current.get("errand") is not sent or sent is not None and self.errand() is None

        def place() -> tuple[int, int] | None:
            """Where the leader said it hunts, a while ago at most."""
            x, y, at = (self.memory.current.get("errand") or {}).get("place") or (0, 0, 0.0)
            return (x, y) if time.time() - at <= PLACE_S else None

        quest.called_off, quest.place = called_off, place
        following = quest.errand(errand["part"], errand.get("monster", 0))
        self.refusal = quest.refusal
        if following and deaths() >= ERRAND_DEATHS and self.memory.current.get("errand") is sent:
            self.refusal = f"died {deaths()} times at it"
            self._close(errand, deaths())
            return False
        if called_off():
            return not self.refusal
        tries = int(errand.get("tries") or 0) + 1 if getattr(quest, "stuck", False) else 0
        if following and tries >= ERRAND_TRIES:
            log.info("The clan's quest: %s is left alone for now after %d tries: %s", errand["part"], tries, self.refusal)
            self._close(errand)
        elif following:
            self.memory.current["errand"] = {**errand, "part": following, "tries": tries,
                                             "deaths": deaths() if following == errand["part"] else 0,
                                             "at": errand["at"] if following == errand["part"] else time.time()}
        else:
            self.memory.current.pop("errand", None)
        return not self.refusal

    def _close(self, errand: dict, deaths: int = 0) -> None:
        """The member leaves the part alone for long; its clan hears of it."""
        log.info("The clan's quest: %s is left alone for now (%d deaths)", errand["part"], deaths)
        self.memory.current.pop("errand", None)
        self.memory.current["errand_closed"] = {
            "quest": int(errand["quest"]), "part": errand["part"], "monster": int(errand.get("monster") or 0),
            "at": time.time(), **({"deaths": deaths} if deaths else {})}
        self.memory.save()

    def _bring(self) -> bool:
        """Put the thing the leader called for into the clan's warehouse."""
        need = self.call()
        if need is None or need.kind != ITEM:
            self.refusal = "the clan asked for no thing"
            return False
        if self._no_warehouse() or not self.bank.give_item(need.item, need.amount):
            return False
        self._gave(0, need.item)
        return True

    def _give(self, adena: int = 0) -> bool:
        if self._no_warehouse():
            return False
        need = None if self.is_leader else self.call()
        called = self.duty.gift(need, self.session.adena, self.reserve) if need is not None else 0
        amount = int(adena) or called or self.choice.gift(self.session.adena, self.reserve, time.time(), self.session.char.level)
        given = self.bank.give(amount) if amount > 0 else 0
        if given:
            self.memory.gave(given)
            self._gave(given)
        return given > 0

    def _handed(self, adena: int = 0) -> bool:
        """The member gave the leader adena in a trade (the clan has no warehouse yet): noted as its gift."""
        if int(adena) <= 0 or not self.state.in_clan:
            self.refusal = "nothing handed over"
            return False
        self.memory.gave(int(adena))
        return True

    def _bank(self) -> bool:
        return not self._no_warehouse() and self.bank.look() is not None

    def _skills(self) -> bool:
        state = self.state
        keep = LEVELS[state.level + 1].reputation if state.level < MAX_LEVEL else 0
        offered = self.office.learnable(state, keep)
        if not offered:
            self.refusal = "no clan skill to learn now"
            return False
        skill_id, level, _ = offered[0]
        return self.office.learn(skill_id, level)

    def _academy(self) -> bool:
        return self.office.found_academy(_unit_name(self.state.name, "Acad"))

    def _guard(self, knights: bool = False) -> bool:
        captain = self._captain()
        if captain is None:
            self.refusal = "no officer to lead the unit"
            return False
        tail = ("Kn" if knights else "Gd") + str(len(self.state.units) + 1)
        return self.office.found_unit(_unit_name(self.state.name, tail), captain, knights)

    def _knights(self) -> bool:
        return self._guard(knights=True)

    def _halls(self) -> bool:
        return bool(self.hall.look()) or not self.hall.refusal

    def _bid(self, amount: int = 0) -> bool:
        auction = self.hall.affordable(self.bank.look() or 0)
        if auction is None:
            self.refusal = "no hall the clan's warehouse pays for"
            return False
        return self.hall.bid(auction, max(int(amount), auction.min_bid))

    def _ally(self, name: str = "") -> bool:
        return self.office.found_alliance(name or clan_name(self.rng, set(self.memory.clans)))

    def _own(self) -> bool:
        """Invite the player's own other characters that stand beside this one (they say yes themselves)."""
        s, now, asked = self.session, time.time(), 0
        for name, object_id in self.windows():
            if now - self._invited_own.get(name, 0.0) <= 600.0 or self.state.room() - asked <= 0:
                continue
            self._invited_own[name] = now
            s.send(packets.build_request_join_pledge(object_id, packets.PLEDGE_MAIN))
            asked += 1
            s.wait_until(lambda name=name: self.state.member(name) is not None, 8.0)
        return asked > 0

    def _leave(self, why: str = "own") -> bool:
        s = self.session
        if not self.state.in_clan or self.is_leader:
            self.refusal = "the leader cannot leave its clan" if self.is_leader else "in no clan"
            return False
        self.leaving = why
        s.transact(packets.build_withdraw_pledge())
        if not s.wait_until(lambda: not self.state.in_clan, 6.0):
            self.leaving, self.refusal = "", "the server did not let the character go (in a fight?)"
            return False
        return True

