"""
What the real game tells the plan of a player: :class:`PlanWatch` looks at the session of the character in play and
reports the events :class:`~.plan.PlayerPlan` cares about. It changes nothing in the game and sends nothing.
"""

from __future__ import annotations

import logging
import time

from .exp import STARTS, share
from .plan import PlayerPlan
from .view import PlayerView

log = logging.getLogger(__name__)

#: seconds between two looks, and the hours of play after which the player thinks about how it goes
LOOK_S, THINK_H = 5.0, 0.25
#: a longer gap between two looks was no play (a new login, a machine that slept)
GAP_S = 120.0
#: a line within this many seconds of one's own is an answer; one's own line after such a silence begins a talk
ANSWER_S, SILENCE_S = 90.0, 600.0
#: the channels people talk to one another in: an ad in the trade channel is no talk
TALK = frozenset({"say", "whisper", "party", "clan"})
SUPPORTS = frozenset({15, 16, 17, 21, 29, 30, 34, 42, 43, 50, 51, 52, 97, 98, 100, 105, 107, 112, 115, 116})
#: what is remembered at most
KEPT = 300
#: so long after the login the lists of the server come in: what they show was so before
LOGIN_S = 60.0
ADENA_ID = 57
#: companions of this many parties are friends
FRIEND_AT = 3


class PlanWatch:
    """One character in the game (``character``: its session, market, clan and fight) and the plan of its player."""

    def __init__(self, plan: PlayerPlan, character, clock=time.time):
        self.plan = plan
        self.character = character
        self.session = character.session
        self.clock = clock
        self._looked = self._since = clock()
        self._hours = 0.0
        s = self.session
        self._exp, self._level = float(getattr(s.char, "exp", 0) or 0), s.char.level
        self._class = s.char.class_id
        self._quests = len(character.state.done_quests)
        self._dead = bool(s.world.dead)
        self._party: set[str] = set()
        self._clan: tuple[str, int] | None = None
        self._crafter: bool | None = None
        self._steps: list[str] = []
        #: the time of the last line read; what was said before the login is not news
        self._heard = self._looked
        self._said = 0.0
        if character.market is not None:
            character.market.log.listener = self.market_line
        plan.begin(self.view())
        log.info("Plan: %s", plan.brief())
        s.tickers.append(self.tick)

    # -- what the plan needs to know -----------------------------------------------------------------------------------------

    def view(self) -> PlayerView:
        s, clan = self.session, self.session.clan
        recipes = getattr(self.character, "recipes", None)
        crafter = bool(recipes is not None and recipes.skill())
        return PlayerView(s.char.level, s.adena, crafter, s.char.class_id in (54, 55), crafter, s.char.class_id in SUPPORTS,
                          clan.in_clan, clan.in_clan and clan.is_leader(self._name), 0,
                          sum(n >= FRIEND_AT for n in self.plan.met.values()),
                          getattr(self.character, "raids", None) is not None and s.char.level >= 20,
                          (desk := getattr(self.character, "pet_desk", None)) is not None and desk.open())

    def status(self) -> dict:
        """For the society, which decides on parties and clans and talks: the lifts of its wishes, and the words."""
        return {**{w: round(self.plan.lift(w), 3) for w in ("party", "clan", "lead", "talk", "friends")},
                "brief": self.plan.brief()}

    @property
    def _name(self) -> str:
        return self.session.conn.character_name or ""

    # -- the looks -------------------------------------------------------------------------------------------------------------

    def tick(self, now: float) -> None:
        if now - self._looked < LOOK_S or not self.session.world.ready:
            return
        hours, self._looked = (now - self._looked) / 3600.0, now
        if hours * 3600.0 > GAP_S:
            hours = 0.0
        self._growth()
        self._parties(hours)
        self._clans(hours)
        self._talk()
        if not self._dead and not self._party and self.character.mood.boredom < 0.6:
            self.plan.note("calm_hour", hours)
        if self.character._step[:1] == ("hunt",) or self._party:
            self.plan.note("hunt_hour", hours)
        self._hours += hours
        if self._hours >= THINK_H:
            self._think()

    def close(self) -> None:
        """The character leaves the game: the time since the last thought counts too."""
        self._think()
        if self.tick in self.session.tickers:
            self.session.tickers.remove(self.tick)

    def _think(self) -> None:
        was = self.plan.brief()
        self.plan.played(self._hours, self.view())
        self._hours = 0.0
        self.plan.save()
        if (brief := self.plan.brief()) != was:
            log.info("Plan: %s", brief)

    def _growth(self) -> None:
        s, plan = self.session, self.plan
        level, exp, dead = s.char.level, float(getattr(s.char, "exp", 0) or 0), bool(s.world.dead)
        if exp > self._exp > 0.0 and level < len(STARTS):
            plan.note("xp_share", share(level, exp - self._exp))
        self._exp = exp
        if level > self._level:
            plan.note("level_up", level - self._level)
        self._level = level
        if dead and not self._dead:
            plan.note("died")
        self._dead = dead
        if s.char.class_id != self._class:
            self._class = s.char.class_id
            plan.note("career")
        done = len(self.character.state.done_quests)
        if done > self._quests:
            plan.note("quest_done", done - self._quests)
        self._quests = done
        crafter = self.view().crafter
        if crafter and self._crafter is False:
            plan.note("became_crafter")
        self._crafter = crafter
        place = self.character.traveller.here.name
        if place and place not in plan.places:
            if plan.places:  # the very first one is where it already was
                plan.note("new_place")
            plan.places = [*plan.places, place][-KEPT:]

    def _parties(self, hours: float) -> None:
        s, plan = self.session, self.plan
        own = s.own_windows
        now = {name for m in s.party.members.values() if (name := m.get("name")) and name.lower() not in own
               and name != self._name} if s.party else set()
        for name in now - self._party:
            times = plan.met.pop(name, 0) + 1  # the last one met stands last: the oldest are forgotten
            plan.met[name] = times
            if times > 1:
                plan.note("met_again")
            if times == FRIEND_AT:
                plan.note("friend")
        for name in list(plan.met)[:max(len(plan.met) - KEPT, 0)]:
            del plan.met[name]
        if now:
            plan.note("party_hour", hours)
            if s.party.leader_id == s.char.object_id:
                plan.note("led_hour", hours)
        self._party = now

    def _clans(self, hours: float) -> None:
        clan, plan = self.session.clan, self.plan
        early = self.clock() - self._since < LOGIN_S
        if not clan.in_clan:
            if not early and not clan.settling(self.clock()):
                self._clan = ("", 0)
            return
        if not clan.listed_at:
            return
        leads, size = clan.is_leader(self._name), len(clan.members)
        if self._clan is not None and self._clan[0] != clan.name:
            plan.note("clan_founded" if leads and size <= 1 else "clan_joined")
        elif self._clan is not None and leads and size > self._clan[1]:
            plan.note("clan_grew", size - self._clan[1])
        self._clan = (clan.name, size)
        if len(clan.online()) >= 3:
            plan.note("clan_hour", hours)

    def _talk(self) -> None:
        for line in list(self.session.chat):
            at = line["time"]
            if at <= self._heard or line["channel"] not in TALK:
                continue
            self._heard = at
            if line["own"]:
                if at - self._said > SILENCE_S:
                    self.plan.note("spoke_first")
                self._said = at
            elif at - self._said <= ANSWER_S:
                self.plan.note("talked")

    # -- what others tell ------------------------------------------------------------------------------------------------------

    def step_done(self, step: tuple, ok: bool) -> None:
        name = step[0]
        if name == "mind" or not ok:
            return
        if name not in self._steps:
            self.plan.note("change")
        self._steps = [*self._steps[-2:], name]
        if name in ("gear", "recipe"):
            self.plan.note(name)

    def crafted(self, item_id: int, runs: int) -> None:
        self.plan.note("crafted", min(runs, 5))
        if item_id not in self.plan.made:
            self.plan.made = [*self.plan.made, item_id][-KEPT:]

    def invited(self) -> None:
        """It asked somebody into its party itself."""
        self.plan.note("party_asked")

    def market_line(self, line: dict) -> None:
        """A line of the market's own log: deals and stores."""
        kind = line.get("kind")
        if kind == "store_deal" and line.get("store") != "buy":
            self._sold(line)
        elif kind == "offline_back" and line.get("store") != "buy":
            for deal in line.get("deals") or []:
                self._sold(deal)
            if not line.get("deals"):
                self.plan.note("unsold")
        elif kind == "store_close" and line.get("store") != "buy" and not line.get("deals"):
            self.plan.note("unsold")
        elif kind == "deal" and line.get("side") == "sold":
            self._sold(line)
        elif kind == "deal" and line.get("side") == "bought":
            if self.character._step[:1] == ("shop_buy",):
                self.plan.note("bargain")
            self._bought(line.get("item_id"))
        elif kind == "deal" and line.get("status") == "done":  # agreed on in the chat, handed over in a trade
            self.plan.note("haggled")
            paid = (line.get("take") or {}).get(str(ADENA_ID), 0)
            goods = [int(i) for i in line.get("give") or {} if int(i) != ADENA_ID]
            if paid and goods:
                self._sold({"item_id": goods[0], "price": paid})
        elif kind == "craft" and line.get("runs"):
            self.crafted(line["item_id"], line["runs"])

    def _bought(self, item_id: int | None) -> None:
        if item_id and item_id not in self.plan.bought:
            self.plan.bought = [*self.plan.bought, item_id][-KEPT:]

    def _sold(self, deal: dict) -> None:
        plan, item_id = self.plan, deal.get("item_id")
        plan.note("sold")
        plan.note("trade_adena", float(deal.get("price") or 0) * float(deal.get("count") or 1))
        if item_id in plan.made:
            plan.note("work_sold")
        elif item_id in plan.bought:
            plan.note("resold")
