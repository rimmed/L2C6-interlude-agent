"""
One character of an agent: its account, what it goes for and what it has done, and what it does next.

Each round the character looks at what it could do (:meth:`Character.options`) and scores each option 0-1 from the
situation (a full bag, a skill to learn, a quest giver next to it) and from the persona and mood of the player behind
it. One of the best is drawn, so two characters in the same spot go different ways and one character is not the same
every day. How a thing is done is in the classes of the tasks; the fighting is the combat model's.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass

from l2_client import packets

from . import likes
from .breath import Breath, Drowning, DrownsAshore
from .clan.ambition import ClanAmbition
from .clan.desk import ClanDesk
from .clan.proof import AllianceProof
from .combat import Fighter
from .config import CharacterConfig, State
from .craft import RecipeBook, Workshop
from .craft.patience import WorkPatience
from .craft.planner import GRADES
from .craft.saving import WorkSaving
from .craft.workday import WorkDay
from .craft.workshop import STALL_MP
from .density import HIGH, TOP
from .dialog import Talker
from .enchant.chests import ChestVisit
from .enchant.choice import EnchantChoice
from .enchant.desk import EnchantDesk
from .enchant.enchanter import Enchanter
from .enchant.keys import THIEF_KEY, KeyRing
from .enchant.mammon import MammonWish
from .enchant.sources import ScrollSources
from .enchant.taste import RiskTaste
from .enchant.wish import ScrollWish, Wishes
from .equipment import KEEP, MUST_SHOP, Equipment, healing_potions, shot_kinds, shots_left
from .errands import Errands
from .geomap import GeoMap
from .groundmap import GroundMap
from .guild_arms import GuildArms
from .heap import HeapKeeper
from .huntcheck import SHOTS, HuntCheck
from .hunting import Hunter
from .income import Income
from .market.desk import ROUND, MarketDesk
from .navigation import Navigator
from .persona import Mood, Persona, clamp
from .pets.choice import PetChoice
from .pets.desk import PetDesk
from .pets.goods import PetGoods
from .pets.keeper import PetKeeper
from .pets.life import PetLife
from .pets.memory import PetMemory
from .pets.quests import PET_QUESTS, PetQuests
from .pets.taste import PetTaste
from .pets.trade import PetTrade
from .pets.trees import FairyTrees
from .pets.wish import PetWish
from .profession import PROFESSIONS, Career, choices
from .quest_advisor import QuestAdvisor
from .questneeds import PUT_OFF_S, SLOW_LEVELS, LoneDeaths
from .quests import PLANS, QuestRunner, run_generic, run_plan
from .raid.desk import RaidDesk
from .raid.memory import RaidMemory
from .regions import FISTS
from .rift.fragments import QUEST as FRAGMENTS_QUEST
from .rift.gate import RiftGate
from .rift.wish import RiftWish
from .roles import hunts_alone
from .rooms.comfort import Comfort
from .rooms.table import dungeon_at
from .savings import Savings
from .second_career import SECOND_PROFESSIONS, SecondCareer
from .second_quests import MARK_QUESTS
from .session import Session, SessionConfig
from .shadow import GONE_MIN, ShadowArms
from .sight.writer import SightWriter
from .signs.desk import SignsDesk
from .skills import SkillTrainer
from .soulcrystal import rules as soul_rules
from .soulcrystal.bag import CrystalBag
from .soulcrystal.catcher import SoulCatcher
from .soulcrystal.choice import SaChoice
from .soulcrystal.desk import SoulDesk
from .soulcrystal.growth import CrystalGrowth
from .soulcrystal.price import CrystalPrice
from .soulcrystal.smith import SaSmith
from .soulcrystal.worth import SaWorth
from .steps import HUNTS
from .store import AgentStore, open_store
from .trade import TAX, Trader
from .travel import Traveller
from .trial_report import TrialReport
from .waytaste import WayTaste
from .windowtrip import SCROLL_OF_ESCAPE

log = logging.getLogger(__name__)

GOAL_LEVEL = 20
#: failures of the second class's quests weigh no more than this many: else one lost way sent it off for an hour
SECOND_CAREER_FAILURES = 0.3
#: from this level on the starting region is left over its gatekeeper
TRAVEL_LEVEL = 15
#: quests left alone: the tutorial (the errands), those needing what the character cannot do yet (426 Quest for
#: Fishing Shot: fishing) and those of the Seven Signs, which the signs desk plays (385 Yoke of the Past, 505 Blood
#: Offering: the festival), and that of the soul crystals (:class:`~.soulcrystal.growth.CrystalGrowth`)
SKIPPED_QUESTS = {255, 999, 426, 385, 505, soul_rules.QUEST}
#: the test quests of the first and second classes: the career's
CLASS_QUESTS = {*range(401, 419), *MARK_QUESTS}
QUESTS_WEIGHED = 8
#: so many levels lie between what the most careful persona trusts itself with and the boldest, at a hunt and on the way
RISK_LEVELS = 3.0
#: what a quest's NPC asks for from outside may cost this part of the purse
QUEST_SHARE = 0.05
#: a player with a wish in a town looks into the stores not seen yet, and buys what suits it there, before the usual
#: errands of a town (skills, buffs, the loot); the supplies for the hunt come first
WISHED_STORES = 0.98
#: a step that failed is this much less attractive per failure ...
FAILURE_FACTOR = 0.45
#: ... and half forgiven after this long
FORGIVE_S = 2400.0
#: a failed step shorter than this counts as a quick failure; the pause after quick failures in a row grows to this
QUICK_FAIL_S, PACE_MAX_S = 5.0, 30.0
#: between quick steps it fights back at most this long
DEFEND_S = 60.0
#: a step that worked counts as quick below this (it did nothing)
QUICK_STEP_S = 1.5
#: how much each death on the test quest takes from the wish to go on with it at once
CAREER_FEAR = 0.12
#: the way to a merchant with fists, without which the monk's quest does not begin
FISTS_LIKED = 0.85
#: the shadow weapons for its coupons: with a guild master near, and a trip to a town for them
SHADOW_NEAR, SHADOW_TRIP = 0.9, 0.8
#: after so many deaths and vain tries of late the class quest lets it look for a party again; looked at this often
QUEST_TROUBLE, QUEST_CALLS_S = 1.5, 60.0
#: who went hunting this often in a row with that quest open has other things in mind: it calls again after a while
QUEST_PASSED, QUEST_RESTS_S = 2, 3600.0
#: so many deaths at one step of the first class' quest without getting on: only so many levels later again. 2026-12-30: 25 went into
#: the Elven Ruins for the wizard's relic at levels 19-27, 20 died on that trip; only the one of level 27 brought it
CAREER_DEATHS, CAREER_LEVELS = 2, 2
#: a character that saves for a fare hunts monsters this many levels lower
SAVING_BELOW = 2.5
#: minutes left in the session from which on the character thinks of an offline store, and the chance of one at the
#: end of a session for a player not keen on trading at all (a keen one always)
OFFLINE_WHEN_MIN, OFFLINE_FLOOR = 15.0, 0.4
#: how many of its own shots a crafter keeps ready
OWN_SHOTS = 1000
#: how much a crafter likes to sit in a buy store for the goods it lacks, and how long after one it does something else
BUY_LIKED, BUY_AGAIN_S = 0.45, 1200.0
#: without shots it takes monsters so many levels lower. Four characters of level 28-31 (2026-12-26) killed 7-46 %
#: slower without shots on the same ground and died no more often; two levels lower brought them nothing
UNSHOT_BELOW = 1.0
#: a trip to a market for shots no merchant has: with this much adena, at most this often
SHOTS_TRIP_ADENA, SHOTS_TRIP_S = 10_000, 600.0
#: with the shots in no store it stays on the market so long for the answer of whom it asks for them
ANSWERED_S = 60.0
#: how much it wants to go where they are sold: before the store with its own goods
SHOTS_KNOWN = 0.97
#: with little sold here and a better market in reach the store here is liked this much of the way there
SOLD_LITTLE = 0.8
#: a crafter in a town looks once what its warehouse holds: the materials and recipes there decide what it makes
STOCKROOM_LIKED = 0.75
#: ... and to break the gear a merchant would get for half its price, before the visit to one
CRYSTALLIZE_LIKED = 0.9
#: ... and to go on with a batch that was broken off, for so long (seconds): its goods are in the bag
RESUME_LIKED, RESUME_S = 0.85, 3600.0
#: a crafter to its buyer while the batch is not done; no number, that would be a price
ALMOST_DONE = ("зараз доварю партію і віддам, зачекай трохи", "секунду, докрафчу і трейдну", "я крафчу, пару хвилин і підійду")
#: what it made for the player's other dwarf is brought there before the next order
HANDOVER_LIKED = 0.8
#: a player that means to ask for buffs asks in a town, so seldom, when somebody is so near, and waits so long for them
ASK_BUFFS_LIKED, ASK_BUFFS_S, ASK_BUFFS_FROM, ASK_WAITS_S = 0.75, 1800.0, 1200.0, (20.0, 40.0)
ASK_BUFFS = ("бафніть, будь ласка", "хтось бафне?", "можна баф, будь ласка?", "бафніть плз")
#: what it hopes for: Might, Shield, Wind Walk, Acumen, Empower, Haste
ASKED_FOR = (1068, 1040, 1204, 1085, 1059, 1086)
#: a player that is careful with its life takes monsters so many levels lower
CAREFUL_BELOW = 1.5
#: under this need of a shop nobody goes to one for its own sake
SHOP_NEEDED = 0.15
#: who opens chests and has no Thief Keys left gets some before it leaves the town; more for the keen
KEYS_LIKED, KEYS_KEEN = 0.5, 0.35
#: a ground is left for another one from this boredom on
BORED = 0.7
#: from level HIGH on a support without a party waits this part of ``support_alone_after_min``
HIGH_LONE = 0.4
#: a support that needs others to fight waits in a town for a party when nothing there is liked better, so long at a time
COMPANY_LIKED, COMPANY_S = 0.35, (90.0, 240.0)
#: ... each such wait nobody came in makes the next one so much less wanted (forgotten as failures are); after so many it
#: waits no more once it may hunt alone
IN_VAIN, VAIN_WAITS = 0.5, 3


@dataclass
class Option:
    """One thing the character could do and how much the player wants to."""

    step: tuple
    score: float


class Character:
    """A character on its account, played by the persona and the mood of its agent."""

    #: it has come into the game a moment ago
    _just_in = False
    #: a support that needs a party has had none since then, 0: it has one or needs none
    _lone_since = 0.0
    #: how often it waited for a party and nobody came, and when the last such wait ended
    _in_vain = (0.0, 0.0)
    #: the recipe of the batch that was broken off last, and when
    _broken_off = (0, 0.0)
    #: a crafter's time for its work (:class:`~.craft.workday.WorkDay`), ``None``: it is none
    workday: WorkDay | None = None
    #: what it does about enchanting (``cfg.enchant``)
    enchant: EnchantDesk | None = None
    #: what it does about soul crystals and special abilities (``cfg.soul``)
    soul: SoulDesk | None = None
    #: what it thinks of the raid bosses (``cfg.raids``)
    raids: RaidDesk | None = None
    #: ... and of the Dimensional Rift (``cfg.rifts``)
    rift_wish: RiftWish | None = None
    #: ... and of a pet of its own (``cfg.pets``)
    pet_desk: PetDesk | None = None
    #: ... and about treasure chests
    keys: KeyRing | None = None

    def __init__(self, login: SessionConfig, persona: Persona, mood: Mood, geomap: GeoMap | None,
                 cfg: CharacterConfig | None = None, agent: str = "", plan=None,
                 needs=None, home: str = ""):
        self.login_cfg = login
        self.persona = persona
        self.mood = mood
        #: what the player wants of the game (``l2_agent.aims.PlayerPlan``), the same for all its characters
        self.plan = plan
        #: what the player lacks with this character (``l2_agent.roster.NeedBook``), ``None``: it is not the main one
        self.needs = needs
        #: the account the player's mind and its supervisor know it by, whichever of its characters it plays
        self.home = home or login.account
        self.geomap = geomap
        self.cfg = cfg or CharacterConfig()
        self.agent = agent or login.account
        self.rng = random.Random(f"{login.account}/{time.time()}")
        #: what the player keeps, and what is this character's alone
        self.agent_store = AgentStore(open_store(self.cfg.state_dir, self.agent), self.agent)
        self.store = self.agent_store.character(login.account, self.home)
        self.state = State.load(self.store.state)
        self.done = False
        #: watches the breath; when it logged in again because it drowned on dry land
        self.breath: Breath | None = None
        self._breath_logins: list[float] = []
        #: the level its gear was put on for
        self._dressed_at = 0
        #: the character left the game with an offline store: the session is over, the store stays
        self.left_offline = False
        #: step -> (failures, when the last was)
        self.failures: dict[str, tuple[float, float]] = {}
        self._quick_fails = 0
        #: (when, at which level) it died on the test quest without getting on
        self._career_deaths: list[tuple[float, int]] = []
        #: until when :meth:`class_quest_calls` holds, and its answer
        self._quest_calls: tuple[float, bool] = (0.0, False)
        #: how often in a row it chose the hunt over that quest, and until when the quest does not call for it
        self._quest_passed: tuple[int, float] = (0, 0.0)
        self._shots_trip_at = -1e9
        self._asked_at = -1e9
        #: a crafter sat in its store since it worked last
        self._sat = False
        #: what the partner of a deal it waits for is to get: not for the store beside the bench
        self._promised: dict[int, int] = {}
        #: when a crafter last sat in a buy store
        self._bought_at = -1e9
        #: the step under way and when the status file was written last: a long step (a hunt, a walk) rewrites it
        #: every minute, so the monitor sees where the character really is
        self._step: tuple = ()
        self._lay_dead = False
        self._status_at = 0.0
        self.session: Session | None = None
        self.mind = None
        self.market: MarketDesk | None = None
        self.arms: ShadowArms | None = None
        self.guild_arms: GuildArms | None = None
        self.signs: SignsDesk | None = None
        self.rift: RiftGate | None = None
        self.clan_desk: ClanDesk | None = None
        self.watch = None
        self.need_watch = None
        #: brings another character of the player what it lacks (``l2_agent.roster.supply``)
        self.handover = None

    @property
    def account(self) -> str:
        return self.login_cfg.account

    # ------------------------------------------------------------------
    # Entering and leaving the game
    # ------------------------------------------------------------------

    def log_in(self) -> None:
        """Enter the game (a new account gets its character first) and get ready to play."""
        self._just_in = True
        s = self.session = Session(self.login_cfg)
        s.connect()
        s.journal.keep_in(self.store)
        if self.cfg.gm_speed:
            s.send(packets.build_bypass_build_cmd(f"gmspeed {self.cfg.gm_speed}"))
            s.idle(1.0)
        nav = Navigator(s, geomap=self.geomap)
        self.talker = Talker(s)
        self.fighter = Fighter(s, nav)
        self.fighter.cfg.decision_interval = self.persona.reaction_s
        rng = random.Random()
        busy = lambda: not s.world.dead and bool(self.fighter.attackers(time.time()))
        s.answers_in = lambda: self.persona.answers_in(rng, busy=busy())
        s.notices_in = lambda behind, fights: self.persona.notices_in(rng, not fights and (behind or busy()), fights)
        self.fighter.rooms.comfort = Comfort(self.persona.risk)
        known = getattr(self, "traveller", None)  # of the last login
        self.traveller = Traveller(s, nav, self.talker, self.fighter)
        if self.cfg.roads and self.geomap is not None:
            if self.geomap.ground is None:
                self.geomap.ground = GroundMap()
            self.traveller.taste = WayTaste.of(self.persona, self.agent)
        self.traveller._dead_ends.update(known._dead_ends if known is not None else {})
        self.hunter = Hunter(s, self.traveller, self.fighter, self.cfg)
        self.trader = Trader(s, self.traveller, self.talker)
        self.trader.no_warehouse = set(self.state.no_warehouse)
        self.trainer = SkillTrainer(s, self.traveller, self.talker)
        self.equipment = Equipment(s, self.traveller, self.trader, self.cfg)
        if self.cfg.pets:
            self.equipment.pets = s.pet_keeper = PetKeeper(s, self.persona.conscientiousness, self.persona.risk,
                                                                  PetTaste(self.persona).rides(), self.persona.teamplay)
        self.savings = Savings()
        self.equipment.saved = self.savings.total
        self.arms = ShadowArms(s, self.equipment, self.trader, self.traveller)
        self.guild_arms = GuildArms(s, self.equipment, self.trader, self.traveller, self.talker, self.state.guild_coupons)
        self.hunt_check = HuntCheck(s, self.equipment, self.persona.conscientiousness)
        self.quests = QuestRunner(s, self.traveller, self.talker, self.hunter)
        self.quests.fruitless, self.quests.pace = self.state.fruitless, self.state.quest_pace
        self.errands = Errands(s, self.traveller, self.talker, self.trader, self.hunter, self.cfg, self.state)
        self.trainer.sold = self.errands.books
        self.career = self._choose_career()
        if self.cfg.market:
            self.market = MarketDesk(s, self.agent, self.persona.traits, self.persona.motives, self.trader,
                                     self.traveller, KEEP | self.equipment._skill_items(), self.cfg.state_dir / "market",
                                     rng=self.rng, files=(self.agent_store, self.store))
            if s.pet_keeper is not None:
                self.market.stock.keep |= s.pet_keeper.things()
            self.equipment.wish = self.market.dress(self.equipment.own, self.equipment.wear_best)
            self.equipment.of_players = self.market.before_merchant
            self.equipment.kept_back = self._kept_back
            self.hunter.gather = self.market.gather
            self.hunt_check.players = self._shots_of_players
            self.recipes = RecipeBook(s.knowledge, s)
            self.workshop = Workshop(self.recipes, s)
            self.income = Income(s, self.market.prices.npc_buys, self._hunts, self.state.income)
            s.tickers.append(self.income.tick)
            if self.recipes.skill():
                planner = self.market.take_up(self.recipes, self._own_shots,
                                              lambda: self.career.profession.class_id if self.career else 0)
                work = self.market.saving = WorkSaving(planner, self.income, self.market.disposition.patience,
                                                       lambda: self.savings.besides("work"))
                self.savings.put("work", work.saved)
                self.workday = WorkDay(planner, self.persona.economy)
                self.market.bench = self._work_beside
                self.workshop.stall_over = self.market.owes_of_store
                self.market.owed = lambda: self.mind.owed() if self.mind is not None else {}
                self.workshop.stall = lambda open_: self.market.stall(open_, self._promised)
                self.equipment.for_weapon = self.market.gear.for_weapon = work.saved
            self.market.gear.saved = self.savings.total
            if self.cfg.craft_service:
                self.market.offline.crafts = True
                self.market.order_out(self._own_shots)
            self.market.minutes_left = lambda: max(1.0 - self.mood.fatigue, 0.0) * self.persona.stamina_h * 60.0
        if self.cfg.raids and self.market is not None:
            self.raids = RaidDesk(s, self.persona, self.mood, RaidMemory(self.agent_store.raids), self.market.prices, self.equipment.own,
                                  self.geomap, lambda: self.plan.lift("raid") if self.plan is not None else 0.0,
                                  lambda event: self.plan.note(event) if self.plan is not None else None)
            s.tickers.append(self.raids.tick)
        self.pet_desk = self._pet_desk() if s.pet_keeper is not None else None
        self.enchant = self._enchanting() if self.cfg.enchant and self.market is not None else None
        self.soul = self._soul_crystals() if self.cfg.soul and self.market is not None else None
        if self.cfg.signs:
            self.signs = SignsDesk(s, self.agent, self.persona.traits, self.persona.motives, self.traveller,
                                   self.talker, self.trader, self.hunter, self.store.signs, rng=self.rng)
            self.signs.journal.events.store = self.store
            self.rift = self.traveller.island = RiftGate(s, self.traveller, self.talker, self.signs.priest)
            if self.cfg.rifts:
                market = self.market
                self.rift_wish = RiftWish(s, self.persona, self.mood, self.rift, market.prices if market is not None else None,
                                          self.equipment.own, lambda: self.plan.lift("party") if self.plan is not None else 0.0)
                self.signs.fragments = self.rift_wish.fragments
                if market is not None:
                    market.take_tokens(self.rift_wish.fragments)
            if self.enchant is not None:  # the scrolls of the Merchant of Mammon
                self.signs.shop.wish = MammonWish(s, self.enchant.sources.item_worth)
                self.market.scrolls.parts += (self.signs.shop.wish,)
        if self.cfg.clans:
            self.clan_desk = ClanDesk(s, self.agent, self.persona, self.traveller, self.talker, self.trader,
                                      self.store.clan, reserve=self.cfg.reserve, rng=self.rng, plan=self.plan)
            self.clan_desk.proof = AllianceProof(s, self.quests, self.hunter, self.traveller, self.trader)
            self.clan_desk.ambition = ClanAmbition(s, self.quests, self.hunter, self.traveller)
            if self.market is not None:
                self.market.clan_wants = self.clan_desk.wanted  # e.g. a Blood Mark for the clan's third level
            # a leader keeps the price of its clan's next level out of its own shops and trainers
            self.savings.put("clan", lambda: self.clan_desk.saving()[0])
            self.clan_desk.kept = lambda: self.savings.besides("clan")
            self.trainer.kept_sp = lambda: self.clan_desk.saving()[1]
        s.listeners.append(self._refresh_status)
        s.tickers.append(SightWriter(self).tick)
        s.tickers.append(self.arms.tick)
        s.tickers.append(HeapKeeper().tick)
        self.breath = Breath(s, self.geomap, lambda: self.in_fight or self.fighter.mates_hit(),
                             self._breath_logins)
        log.info("%s plays %s; wants %s", self.agent, self.account,
                 self.career.profession.name if self.career else f"level {GOAL_LEVEL}")
        self.errands.settle(3.0)
        if self.plan is not None:
            from .aims.watch import PlanWatch  # noqa: PLC0415

            self.watch = PlanWatch(self.plan, self)  # before the market tells what the offline store sold
        if self.needs is not None:
            from .roster.sense import NeedWatch  # noqa: PLC0415

            self.need_watch = NeedWatch(self.needs, self)
        self.left_offline = False
        if self.market is not None:
            self.market.offline.back()  # an offline store left last time: what it sold
            if self.market.craft is not None:
                self.recipes.open()
                self._tell_circle()
        self.equipment.wear_best()
        self._dressed_at = s.char.level
        self.equipment.auto_shots()
        if self.cfg.mind:
            from .mind.mind import Mind  # noqa: PLC0415

            self.mind = Mind(self)

    def _pet_desk(self) -> PetDesk:
        s, market, sells = self.session, self.market, lambda item: self.traveller.merchant(item) is not None
        bold = self._boldness()
        choice = PetChoice(s, PetTaste(self.persona), s.pet_keeper.control.book, lambda i: s.knowledge.item_price(i) * TAX,
                           lambda npc: self.quests.hard_npc(npc, bold))
        wish = PetWish(s, choice.taste, self.mood, choice, lambda: self.plan.lift("pet") if self.plan is not None else 0.0)
        memory = PetMemory(self.state.pets)
        quests = PetQuests(self.quests, choice.egg, self.equipment.stock,
                           FairyTrees(self.hunter, s.pet_keeper, self.equipment.stock, memory), memory)
        s.pet_keeper.life = PetLife(s.pet_keeper.control, self.persona, self.mood, memory, self._party_voice, self.rng)
        goods = PetGoods(quests, lambda: desk.after_hatchling(), market.prices.value if market is not None else s.knowledge.item_price, sells)
        desk = PetDesk(wish, quests, goods, sells, s.pet_keeper.keeps, bold,
                       lambda quest: not LoneDeaths(self.state.quest_deaths).put_off(quest, time.time()),
                       lambda: self.plan.note("pet_got") if self.plan is not None else None)
        if market is not None:
            market.take_goods(goods)
            market.take_pets(PetTrade(s.pet_keeper.control, choice, wish))
        return desk

    def _party_voice(self) -> Callable[[str], None] | None:
        """How it says a word to its party, ``None``: there is nobody, or no mind to say it with."""
        party = self.session.party
        if self.mind is None or party is None or not party.members:
            return None
        return lambda text: self.mind.chatter.say("party", text)

    def pet_brief(self) -> dict | None:
        """Its pet for who asks about it."""
        keeper = self.session.pet_keeper if self.session is not None else None
        return keeper.life.brief() if keeper is not None and keeper.life is not None else None

    def _enchanting(self) -> EnchantDesk:
        s, market = self.session, self.market
        choice = EnchantChoice(s, self.equipment.own, RiskTaste(self.persona, self.mood, self.store.enchant, seed=self.agent), market.prices.value)
        wish, sources = ScrollWish(choice), ScrollSources(s, self.quests, choice)
        self.keys = KeyRing(s, self.persona, sources.item_worth, lambda i: 0.7 * market.prices.value(i))
        market.take_scrolls(Wishes(wish, self.keys))
        market.prices.reckons = self.keys.key_worth
        self.hunter.chests = ChestVisit(s, self.traveller, self.fighter, self.keys, self.rng)
        return EnchantDesk(s, choice, Enchanter(s, self.rng), wish, self.equipment.wear_best,
                           lambda text: self.mind.chatter.say("all", text) if self.mind is not None else None, self.rng,
                           sources)

    def _soul_crystals(self) -> SoulDesk:
        s, market, rater = self.session, self.market, self.equipment.own

        def rules() -> soul_rules.SoulRules | None:
            return s.knowledge.soul_book(soul_rules.SoulRules)

        def warehouse(act: Callable[[int, set[int]], list[int]], ids: set[int]) -> list[int]:
            for _ in range(2):  # the nearest may be a freightman: then the next one
                npc = self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse)
                done = act(npc, ids) if npc is not None else []
                if done or npc not in self.trader.no_warehouse:
                    return done
            return []

        price = CrystalPrice(rules, market.prices.value)
        worth = SaWorth(s, rater, self.persona, market.prices.value, self.agent, lambda: s.clan is not None and s.clan.at_war)
        choice = SaChoice(s, rater, worth, price, rules, lambda: [w["item_id"] for w in market.gear.wishes() if w["slot"] == "weapon"])
        bag = CrystalBag(s, rules, self.state.soul, lambda ids: warehouse(self.trader.deposit, ids), lambda ids: warehouse(self.trader.withdraw, ids))
        growth = CrystalGrowth(s, rules, bag, choice, price, self.persona, self.traveller, self.talker)
        desk = SoulDesk(s, self.persona, rules, bag, choice, growth, price, SaSmith(self.equipment, self.traveller, rules),
                        lambda text: self.mind.chatter.say("all", text) if self.mind is not None else None, self.rng)
        market.take_crystals(desk.wish, desk.reckons)
        price.known = market.prices.value
        self.equipment.gear.ability, market.gather.besides = choice.strengthens, growth.brings
        self.fighter.catcher = SoulCatcher(s, growth, lambda oid: s.send(packets.build_use_item(oid)))
        return desk

    def stow_crystals(self) -> None:
        """Before it leaves the town: with two soul crystals in the bag none grows."""
        if self.soul is not None and self.in_town:
            self.soul.before_hunt()

    def wants_offline(self) -> bool:
        """
        At the end of the session: leave an offline store instead of just leaving? In a town with a market in reach,
        out of a fight, with goods worth it, and as keen on trading as the persona is.
        """
        m, s = self.market, self.session
        if self.cfg.mind:
            return False  # the mind says so with its offline_shop command
        if m is None or s is None or self.left_offline or self.in_fight or s.world.dead:
            return False
        if not self.traveller.town.contains(*s.position[:2]):
            return False
        keen = OFFLINE_FLOOR + (1.0 - OFFLINE_FLOOR) * self.persona.economy
        if self.plan is not None:
            keen += self.plan.lift("offline_shop")
        return self.rng.random() < keen and m.offline.wanted()

    def leave_offline(self, kind: str = "sell", items: list[tuple[int, int, int]] | None = None,
                      title: str | None = None) -> bool:
        """Put up a store and leave the game with it: the session is over."""
        if self.market is None or self.session is None or not self.market.offline.leave(kind, items, title):
            return False
        self.left_offline = True
        self._status(("offline_shop",), "ok")
        return True

    def log_out(self, offline: bool = False) -> None:
        """Leave the game; ``offline``: with an offline store when the character wants one."""
        if self.session is not None and self.session.world is not None and self.market is not None:
            if self.market.craft is not None:
                self._tell_circle()
            elif self.handover is not None:
                self.handover.tell()
        if offline and not self.left_offline and self.wants_offline():
            self.leave_offline()
        if self.left_offline:
            self.session = None  # the server closed the connection; the character stays in the world as a store
        if self.market is not None and self.session is not None:
            self.market.close_stores()  # left open it would stay as an offline store: that is leave_offline's call
        if self.watch is not None:
            self.watch.close()
            self.watch = None
        if self.need_watch is not None:
            self.need_watch.close()
            self.need_watch = None
        if self.mind is not None:
            self.mind.close()
            self.mind = None
        if self.session is not None:
            self.session.close()
            self.session = None

    def _choose_career(self) -> Career | None:
        """The first class the character goes for, chosen once, or the second one it was told to."""
        s = self.session
        second = SECOND_PROFESSIONS.get(self.cfg.second_class)
        if second is not None and s.char.class_id in (second.base, second.class_id):
            report = TrialReport(self.cfg.state_dir / "second_class" / f"{self.account}.json",
                                 account=self.account, profession=second.name, class_id=second.class_id)
            return SecondCareer(s, second, self.quests, self.hunter, self.traveller, self.talker, self.equipment, report,
                                QuestAdvisor(s) if self.cfg.quest_llm else None)
        if not self.state.profession and self.login_cfg.newcomer is not None:
            self.state.profession = self.login_cfg.newcomer.profession  # what it made the character for
            self._save()
        if not self.state.profession:
            open_to = [p.class_id for p in choices(s.char.class_id)]
            if not open_to:
                return None
            self.state.profession = random.Random(f"profession/{self.account}").choice(open_to)
            self._save()
        profession = PROFESSIONS.get(self.state.profession)
        return Career(s, profession, self.quests, self.hunter, self.traveller, self.talker) if profession else None

    # ------------------------------------------------------------------
    # What is kept and reported
    # ------------------------------------------------------------------

    def _save(self) -> None:
        self.state.no_warehouse = sorted(self.trader.no_warehouse)
        self.state.save(self.store.state)

    def _refresh_status(self, _body: bytes, now: float) -> None:
        self._died_in_company()
        if self._step and now - self._status_at >= 60.0:
            self._status(self._step)

    def _status(self, step: tuple, result: str = "") -> None:
        s = self.session
        self._status_at = time.time()
        status = {"account": self.account, "agent": self.agent, "name": s.conn.character_name,
                  "class_id": s.char.class_id, "level": s.char.level, "exp": getattr(s.char, "exp", 0),
                  "sp": getattr(s.char, "sp", 0), "adena": s.adena, "area": self.traveller.here.name,
                  "position": list(s.position), "step": list(step), "result": result,
                  "deaths": self.state.deaths + self.fighter.deaths, "done_quests": self.state.done_quests,
                  "skills": len(s.char.skills), "sought": self.workday is not None and self.workday.planner.sought(), "time": time.time(), "started": self.state.started}
        self.store.status.save(status)

    def leanings(self) -> dict:
        """What the player's aims and needs add to the wishes the society looks after (a party, a clan, a talk)."""
        out = self.watch.status() if self.watch is not None else {}
        if self.need_watch is not None and (party := self.need_watch.lift("party")):
            out["party"] = round(out.get("party", 0.0) + party, 3)
        return out

    # ------------------------------------------------------------------
    # Playing
    # ------------------------------------------------------------------

    @property
    def in_fight(self) -> bool:
        return self.session.world.dead or bool(self.fighter.attackers())

    def play_round(self) -> bool:
        """Choose one thing to do and do it; ``False`` when the character has reached its goal."""
        breath = self.breath
        if breath is None:
            return self._play_round()
        breath.watching = True
        try:
            return self._play_round()
        except Drowning as why:
            breath.watching = False
            shore = breath.shore()
            log.warning("%s: %s", why, f"to the shore at {shore}" if shore else "no shore in reach, a scroll")
            if shore is not None:
                self.traveller.nav.move_to(shore, arrive=10.0, timeout=60.0)
            else:
                self.traveller.escape()
            return True
        except DrownsAshore:
            self._breath_logins.append(time.time())
            raise
        finally:
            breath.watching = False

    def _play_round(self) -> bool:
        if self.left_offline:
            self.done = True
            return False
        s = self.session
        if s.world.dead:
            self.fighter.revive()
        if not s.world.dead and not self.fighter.attackers():
            if self.career is not None and self.equipment.gear.favourite != self.career.favourite():
                self.equipment.gear.favourite = self.career.favourite()
                self.equipment.wear_best()
            self.equipment.follow_level()
        if self.mind is not None:
            self.mind.run_actions()
            if self.mind.logout:
                self.done = True
                return False
        self.traveller.scope = self.quests.area = self.traveller.here
        self.quests.refresh()
        self.mood.update(self._activity())
        if self._finished():
            self.done = True
            log.info("Level %d reached: done", s.char.level)
            if self.cfg.goal_level:
                self.state.raised = s.char.level
                self._save()
            s.journal.write({"kind": "finished", "status": "ok"})
            self._status(("finished",))
            return False
        step = ("leave_camp",) if self._just_in and self._woke_in_a_camp() else self._choose()
        self._just_in = False
        log.info("=== %s (level %d, %d adena, %d potions, %s, at %s)", step, s.char.level, s.adena,
                 healing_potions(s), self.traveller.here.name, s.position)
        self._step = step
        if s.char.level != self._dressed_at:  # a level lost or won back: other gear may be worn
            self._dressed_at = s.char.level
            self.equipment.wear_best()
        self._status(step)
        if self.mind is not None and step[0] != "mind":
            self.mind.feed.emit("step_started", step=list(step))
        started = time.time()
        with s.journal.action("step", step=list(step), adena=s.adena, exp=getattr(s.char, "exp", 0)) as action:
            if self.rift is not None and step[0] != "mind" and self.rift.inside() and not self.rift.home():
                log.warning("Still in the Dimensional Rift: %s", self.rift.refusal)
            if self.signs is not None and step[0] not in ("signs", "mind") and not self.signs.surface():
                log.warning("Stuck underground: %s", self.signs.dungeons.refusal)
            ok = getattr(self, "_do_" + step[0])(*step[1:])
            if not ok:
                action.end(*(("interrupted", "dead") if s.world.dead else ("failed", "step not done")))
        self._status(step, "ok" if ok else "failed")
        if self.mind is not None and step[0] != "mind":
            self.mind.feed.emit("step_finished", step=list(step), ok=bool(ok))
        if self.watch is not None:
            self.watch.step_done(step, bool(ok))
        if self.workday is not None:
            self.workday.done(step[0], started)
        self._note_result(step, ok)
        self._pace(ok, time.time() - started)
        self.state.deaths += self.fighter.deaths
        self.fighter.deaths = 0
        self._save()
        return True

    def _pace(self, ok: bool, took: float) -> None:
        """
        Steps that end at once one after another (a failed one, or one that did nothing: no way, no NPC, the ground
        taken by others): a pause that grows with each, as a player stops to think; the pump goes on meanwhile (the
        windows are served). A monster at it ends the pause and is fought: 2026-12-26 a character without a way anywhere
        chose the shop 900 times in two minutes while one hit it.
        """
        if self.left_offline:  # out of the game: 2027-01-01 one waited here on the closed connection and crashed
            return
        if took >= (QUICK_FAIL_S if not ok else QUICK_STEP_S):
            self._quick_fails = 0
            return
        self._quick_fails += 1
        if self._quick_fails < 2:
            return
        pause = min(2.0 ** min(self._quick_fails - 1, 9), PACE_MAX_S) * self.rng.uniform(0.7, 1.3)
        if self._quick_fails in (2, 5) or self._quick_fails % 20 == 0:
            log.info("%d quick steps in a row: a pause of %.0f s", self._quick_fails, pause)
        self.session.wait_until(lambda: self.in_fight, pause)
        if self.in_fight and not self.session.world.dead:
            self.fighter.defend(timeout=DEFEND_S, or_run=True)
            if self.in_fight and self.fighter.runs_on():
                self.fighter.shake_off()
            self.session.idle(1.0)  # one out of reach is not fought: no spin then either

    def pause(self, seconds: float, until=lambda: False) -> None:
        """The player is away from the keyboard: the character sits until the time is over, ``until`` or a monster attacks."""
        s = self.session
        self._step = ("pause",)
        self._status(self._step)
        with s.journal.action("step", step=["pause"], seconds=round(seconds)):
            if not s.world.sitting:
                s.wait_until(lambda: self.in_fight or s.executor.drains_off(time.time()), 7.0)  # its three tries
                s.send(packets.build_request_action_use(0))
            s.wait_until(lambda: self.in_fight or until(), seconds)
            if s.world.sitting:
                s.send(packets.build_request_action_use(0))
                s.wait_until(lambda: not s.world.sitting, 3.0)

    def _finished(self) -> bool:
        s = self.session
        if self.mind is not None:
            return False  # the mind decides when it is over
        grown = s.char.level >= (self.cfg.goal_level or GOAL_LEVEL)
        if self.career is not None:
            changed = s.char.class_id == self.career.profession.class_id
            return changed and (grown and self._knows_goal() or not self.cfg.goal_level)
        return grown

    def _knows_goal(self) -> bool:
        return not self.cfg.goal_skill or any(int(k["id"]) == self.cfg.goal_skill for k in self.session.char.skills)

    # ------------------------------------------------------------------
    # Choosing
    # ------------------------------------------------------------------

    def _choose(self) -> tuple:
        s, mood = self.session, self.mood
        options = self._weighed() if self.mind is None else self.mind.choose_options(self._weighed)
        if any(o.step[0] in ("craft", "work_trip") for o in options) and self.workday is not None and self.workday.calls():
            options = [Option(o.step, self.workday.weigh(o.step[0], o.score)) for o in options]
        options = sorted(options, key=lambda o: -o.score)
        if self.mind is not None:
            self.mind.options = options
        # out of shots it goes for them at once: a seller may be gone when it comes back
        chosen = options[0] if options[0].step == ("shots",) else likes.pick(options, mood.noise, self.rng)
        self._note_passed(options, chosen.step)
        log.info("Options: %s | tilt %.2f bored %.2f tired %.2f",
                 ", ".join(f"{'/'.join(map(str, o.step))} {o.score:.2f}" for o in options[:6]),
                 mood.tilt, mood.boredom, mood.fatigue)
        s.journal.write({"kind": "choice", "status": "note", "step": list(chosen.step),
                         "options": [[list(o.step), round(o.score, 2)] for o in options[:6]]})
        return chosen.step

    def _note_passed(self, options: list[Option], step: tuple) -> None:
        """Remember that it hunts although it could go on with the quest of its class, or that it does go on with it."""
        if step[0] in ("career", "change"):
            self._quest_passed = 0, 0.0
        elif step[0] in ("hunt", "quest") and any(o.step == ("career",) for o in options):
            count, until = self._quest_passed[0] + 1, self._quest_passed[1]
            self._quest_passed = (0, time.time() + QUEST_RESTS_S) if count >= QUEST_PASSED else (count, until)

    def _weighed(self) -> list[Option]:
        now, out = time.time(), []
        for option in self.options():
            count, at = self.failures.get(_key(option.step), (0.0, now))
            count *= 0.5 ** ((now - at) / FORGIVE_S)
            if option.step == ("career",) and self.cfg.second_class:
                count = min(count, SECOND_CAREER_FAILURES)  # it has a patience of its own and changes the quest then
            score = option.score * FAILURE_FACTOR ** count
            if option.step == self._step:
                score += likes.INERTIA
            if self.plan is not None:
                score += self.plan.lift(option.step[0])
            if self.need_watch is not None:
                score += self.need_watch.lift(option.step[0])
            out.append(Option(option.step, clamp(score)))
        return out

    def _note_result(self, step: tuple, ok: bool) -> None:
        """Remember how a step went: a failed one is left alone for a while."""
        now, key = time.time(), _key(step)
        if ok:
            self.failures.pop(key, None)
            return
        count, at = self.failures.get(key, (0.0, now))
        self.failures[key] = (count * 0.5 ** ((now - at) / FORGIVE_S) + 1.0, now)
        failed = "/".join(str(x) for x in step)
        self.state.failed[failed] = self.state.failed.get(failed, 0) + 1

    def options(self) -> list[Option]:
        """Everything the character could do now."""
        s, p = self.session, self.persona
        waits = self._clan_waits()
        if waits:  # its clan stands there and waits: only a purse of potions comes first
            shop = self.equipment.need_of_shop(p.conscientiousness)
            return [Option(("shop", s.char.level), 1.0) if self.in_town and shop > MUST_SHOP and "shop" not in self.failures
                    else Option(("clan", waits), 1.0)]
        level = s.char.level
        needs, out = self._needs_party(), []
        self.hunter.lightly = self._lightly() if needs else 0
        if not needs or self.hunter.lightly:
            out.append(Option(("hunt",), likes.hunt(p, self.mood.boredom)))
        if needs and (self.in_town or not self.hunter.lightly):
            vain = self._waits_in_vain()
            if not self.hunter.lightly or vain < VAIN_WAITS - 0.5:
                out.append(Option(("company",), COMPANY_LIKED * IN_VAIN ** vain))
        errand = self.errands.pending()
        if errand:
            out.append(Option(("errand", errand), 0.95))
        elif self.errands.wants_gemstone():
            out.append(Option(("gemstone",), 0.9))
        career, saving = self._career_due(), self._saving()
        if self._wants_fists():
            out.append(Option(("weapon",), FISTS_LIKED))
        arms = self._wants_shadow(saving)
        if arms:
            out.append(Option(("shadow",), arms))
        lent = self._wants_guild_arms()
        if lent:
            out.append(Option(("guild_arms",), lent))
        if career:
            # the test quest leads through dangerous places: skills, gear and potions first (they score higher)
            if self.career.has_proof():
                out.append(Option(("change",), 0.97))
            elif not saving:
                out.append(Option(("career",), (0.88 if self.cfg.second_class else 0.74) - CAREER_FEAR * self._fear()))
        due = self.trainer.due()
        trip = bool(due) and self.trainer.calls()
        trainer = (self.trainer.trainer() or (self.trainer.trainer(anywhere=True) if trip else None)) if due else None
        if trainer is not None:
            score = min(0.45 + 0.12 * len(due), 0.95)
            near = self._near(trainer, 0.0) >= 0.5  # within 4000: a player drops in when he is in town anyway
            score = max(score, 0.95 if trip else 0.9) if career or trip or near else score * self._near(trainer, 0.6)
            out.append(Option(("skills", level), score))
        books = self.errands.books(self.trainer.books_wanted())
        if books:
            score = 0.92 if self.trainer.book_to_fight() else 0.75
            out.append(Option(("books", level), score * self._near(next(iter(books.values())), 0.6)))
        guide = self.errands.buff_guide()
        if guide is not None:
            if self._near(guide, 0.0) >= 0.5:  # within 4000: in the village anyway, so nearly everybody drops by
                score = 0.55 + 0.35 * p.conscientiousness  # a careless one forgets it now and then
            else:
                score = (0.35 + 0.4 * p.conscientiousness) * self._near(guide, 0.35)
            out.append(Option(("buffs", level), max(score, 0.82) if career else score))
        shop = self.equipment.need_of_shop(p.conscientiousness)
        if not self.hunt_check.ready(in_town=False) and not self.in_town:
            shop = max(shop, MUST_SHOP + 0.15)  # out of something out there: home for more
        if not saving and self._out_of_keys():
            shop = max(shop, KEYS_LIKED + KEYS_KEEN * self.keys.keen())
        if self._may_look_for_shots() and (town := self._shots_town()):
            shot = self.equipment._shot_item()
            sold = town in self.market.where.known(shot, time.time())
            out.append(Option(("shots",), SHOTS_KNOWN if sold else 0.5 + 0.2 * p.conscientiousness))
        if shop > SHOP_NEEDED:
            low = career and healing_potions(s) < self.cfg.potions_min and s.adena >= 3000
            out.append(Option(("shop", level), max(shop, 0.86) if low else shop))
        # no new gear while the fare to the next one of the test quest is missing
        bare = self.equipment.bare()
        upgrade = None if saving and not bare else self.equipment.upgrade()
        if bare and upgrade is not None and "gear" not in self.failures:  # no store, no hunt and no road before that
            return [Option(("gear", level), 1.0)]
        if upgrade is not None:
            gain = min(upgrade["gain"] / max(upgrade["worn"], 5.0), 1.0)
            score = (0.3 + 0.2 * p.progress + 0.5 * gain) * self._near(upgrade["merchant"], 0.5 + 0.35 * gain)
            out.append(Option(("gear", level), max(score, 0.85) if career and gain > 0.3 else score))
        if career and any(o.step[0] in ("skills", "gear", "shop", "buffs") and o.score >= 0.8 for o in out):
            # prepared first: the softmax would send one in three off as it stands
            out = [Option(o.step, 0.6 * o.score) if o.step == ("career",) else o for o in out]
        out += self._quest_options()
        out += self._market_options()
        if self._work_waits():
            out.append(Option(("work_trip",), likes.TRIP_LIKED))
        if self.signs is not None:
            out += [Option(step, score) for step, score in self.signs.options()
                    if step != ("signs", "hunt") or not self._needs_party()]
        if self.clan_desk is not None:
            out += [Option(step, score) for step, score in self.clan_desk.options()]
        if self.pet_desk is not None and not career and not self._needs_party():
            out += [Option(step, score) for step, score in self.pet_desk.options()]
        if self.enchant is not None:
            out += [Option(step, score) for step, score in self.enchant.options(self.in_town and not self.in_fight)]
        if self.soul is not None and not career and not saving:
            out += [Option(step, score) for step, score in self.soul.options(self.in_town and not self.in_fight, self.market.on_market)]
        region = self.traveller.region
        if self.traveller.here == region.area and region.travel_to and level >= TRAVEL_LEVEL and not career:
            fee = self.traveller.fee(region.gatekeeper, region.travel_to) or 0
            if s.adena >= fee + self.cfg.reserve:
                out.append(Option(("travel", level), likes.travel(p, level - TRAVEL_LEVEL)))
        return out

    def _quest_options(self) -> list[Option]:
        s, p, here = self.session, self.persona, self.traveller.here
        out, saving, needs_party = [], self._saving(), self._needs_party()
        if self.cfg.second_class and self.career is not None and self.career.due():
            return out  # the three quests first
        for quest_id in s.knowledge.quests_starting_in(here, s.char.level):
            if quest_id in SKIPPED_QUESTS or quest_id in PET_QUESTS or quest_id == FRAGMENTS_QUEST and self.rift_wish is not None or quest_id in CLASS_QUESTS or quest_id in self.state.done_quests \
                    or self.state.failed.get(f"quest/{quest_id}", 0) >= 99 or self._quest_waits(quest_id) \
                    or LoneDeaths(self.state.quest_deaths).put_off(quest_id, time.time()):
                continue
            try:
                facts = self.quests.book.facts(quest_id)
            except LookupError:
                continue  # the knowledge service is late: this quest at another look
            if self.quests.too_hard(quest_id) \
                    or s.char.level < self.state.quest_slow.get(str(quest_id), -SLOW_LEVELS) + SLOW_LEVELS \
                    or self._hard_way(quest_id):
                continue
            started = quest_id in s.quests
            if needs_party and facts.kill_npcs:
                continue
            giver = self.traveller.nearest(facts.start_npcs)
            if giver is None or not started and any(s.knowledge.nearest_spawn(n, 0, 0, here) is None
                                                    for n in facts.talk_npcs):
                continue  # leads out of the area
            # a quest made for a much lower level pays little
            stale = clamp((s.char.level - facts.min_level - 4) / 12.0)
            want = likes.quest(p, started)
            # short of the fare it does not go for it at all: monsters that much weaker drop nothing either
            worth = 1.0 - (1.0 if saving else 0.5) * stale
            if self._trades_tokens(quest_id):  # it never ends: to have it taken is no reason to go on
                want = likes.quest(p, False) + self.enchant.sources.liked(quest_id, self.market.view().minute_value)
            out.append(Option(("quest", quest_id), want * worth * self._near(giver, 0.6)))
        return sorted(out, key=lambda o: -o.score)[:QUESTS_WEIGHED]

    def _trades_tokens(self, quest_id: int) -> bool:
        """A quest done again and again for what its tokens bring (:mod:`.enchant.sources`)."""
        return self.enchant is not None and self.enchant.sources is not None and quest_id in self.enchant.sources.table

    def _market_options(self) -> list[Option]:
        """In a town: what to do with the loot (own store, a buy store, the warehouse, the merchant) and the stores."""
        m, s, p = self.market, self.session, self.persona
        if m is None or self.in_fight or not self.traveller.town.contains(*s.position[:2]):
            return []
        out, order = [], m.craft.order() if m.craft is not None else None
        # who has work to do does it first, the shots for itself as well: what it sells pays for the gear. 2026-12-30 a dwarf
        # with 245 000 adena and work at 41 looks went from store to store instead and worked 8 times
        wishes = bool(m.wanting) and not self._must_shop() and order is None
        if m.unseen():
            seen = m.looked_for_nothing()
            out.append(Option(("browse_shops",), WISHED_STORES if wishes and seen < ROUND and m.unseen("sell")
                              else likes.browse(p) * 0.5 ** (seen / ROUND)))
        if m.bargains():
            out.append(Option(("shop_buy",), WISHED_STORES if wishes else likes.bargain(p)))
        minute = m.view().minute_value
        if self.handover is not None and m.market_spot() is not None and self.handover.load() is not None:
            out.append(Option(("handover",), HANDOVER_LIKED))
        if self._asks_buffs():
            out.append(Option(("ask_buffs",), ASK_BUFFS_LIKED))

        if m.craft is not None:
            if m.craft.to_learn():
                # before the work: 2026-12-31 one with a new shot recipe in the bag went on with what it knew
                out.append(Option(("recipe",), 1.0))
            if not m.stockroom.known:
                out.append(Option(("stockroom",), STOCKROOM_LIKED))
            if self._to_break():
                out.append(Option(("crystallize",), CRYSTALLIZE_LIKED))
            piece = m.craft.crystals.piece() if order is None and not self._kept_for_work() else None
            if piece is not None:  # a merchant's piece, broken for who looks for crystals
                out.append(Option(("crystals",), likes.craft(p, piece[2], minute, False)))
            if order is not None:  # its own shots before the hunt; for sale it is work like any other
                liked = 0.7 if order.own else likes.craft(p, order.gain, minute, self._sat)
                recipe_id, since = self._broken_off
                if order.recipe.id == recipe_id and time.time() - since < RESUME_S:
                    liked = max(liked, RESUME_LIKED)
                out.append(Option(("craft",), liked))
            if m.market_spot() is not None and time.time() - self._bought_at > BUY_AGAIN_S:
                goods = m.buy_items()
                if goods:  # what it lacks for its next piece of gear: it waits for the sellers in a store
                    out.append(Option(("market_buy",), clamp(BUY_LIKED + 0.25 * p.economy)))
            if self.cfg.craft_service and m.market_spot() is not None and (offers := m.service.offers()):
                out.append(Option(("craft_service",), likes.serve(p, m.service.hoped(offers), minute, m.craft.wares(),
                                                                  m.service.vain())))
        if m.orders is not None and (plan := m.orders.ready()) is not None:
            out.append(Option(("craft_order",), likes.order(p, plan.use, plan.worth - plan.cost, minute, plan.crafter.town == m.town)))
        decisions = m.plan()
        if not decisions:
            if m.minutes_left() < OFFLINE_WHEN_MIN and m.market_spot() is not None and m.offline.serves():
                out.append(Option(("offline_shop",), likes.offline_shop(p)))
            return out
        if m.minutes_left() < OFFLINE_WHEN_MIN and m.market_spot() is not None:
            goods = m.plan(offline=True)
            if any(d.path == "market_sell" for d in goods):
                out.append(Option(("offline_shop",), likes.offline_shop(p)))
            decisions = m.plan()
        trip = m.trip_gain() if m.minutes_left() >= OFFLINE_WHEN_MIN else 0.0
        away = likes.trip(p, trip, minute) if trip > 0 else 0.0  # no market here, or the one here buys nothing
        if m.chosen("market_sell") and m.market_spot() is not None:
            wares = m.craft.wares() if m.craft is not None else 0.0
            sell = likes.sell(p, m.gain("market_sell"), minute, wares, m.vain(), order is not None and self._sat)
            # with a full shelf it is at 1 here: 2026-12-28 the way to a better town stood at 0.85 and was never taken
            out.append(Option(("market_sell",), min(sell, away * SOLD_LITTLE) if away else sell))
        if away:
            out.append(Option(("market_trip",), away))
        if m.chosen("sell_to_buyshop"):
            out.append(Option(("sell_to_buyshop",), clamp(0.35 + 0.5 * likes.squash(m.gain("sell_to_buyshop"), minute))))
        if stow := m.to_stow():
            out.append(Option(("warehouse_deposit",), clamp(0.3 + 0.08 * len(stow) + 0.1 * p.conscientiousness)))
        if m.chosen("npc_sell"):
            adena = sum(d.adena.get("npc_sell", 0.0) for d in m.chosen("npc_sell"))
            out.append(Option(("npc_sell",), likes.npc_sell(adena, minute)))
        return out

    def _market_stop(self) -> bool:
        return self.in_fight or (self.mind is not None and self.mind.interrupt()) or bool(self._clan_waits())

    def _work_stop(self, patience: WorkPatience) -> bool:
        """:meth:`_market_stop` for the bench: a batch is done before most of what comes up meanwhile."""
        if self.in_fight:
            return True
        mind = self.mind
        if mind is not None and mind.book.mode.kind != "free":  # a party waits
            return True
        return patience.breaks(mind.book.actions if mind is not None else (), self._clan_waits())

    def _almost_done(self, player: str) -> None:
        self.mind.chatter.say("whisper", self.rng.choice(ALMOST_DONE), to=player)

    def _clan_waits(self) -> str:
        """The step of the clan's quest others wait for, ``""``: none."""
        return self.clan_desk.pressing() if self.clan_desk is not None else ""

    def _near(self, npc_id: int, floor: float) -> float:
        """1 for an NPC right here, falling to ``floor`` for one far away."""
        s = self.session
        spawn = s.knowledge.nearest_spawn(npc_id, *s.position[:2], self.traveller.here)
        if spawn is None:
            return floor
        return floor + (1.0 - floor) / (1.0 + (spawn.distance(*s.position[:2]) / 4000.0) ** 2)

    def _saving(self) -> bool:
        """The fare to the next one of the test quest is missing: hunt for it and buy no gear until then."""
        career = self.career
        fare = career.fare() if career is not None and self._career_due() and not career.has_proof() else 0
        self.equipment.kept = fare or 0  # what it has is not spent in the shop either
        return fare is None

    def _hunts(self) -> bool:
        """It is out for the monsters: alone, with a party or for a quest."""
        return bool(self._step) and self._step[0] in HUNTS and not self.in_town and not self.session.world.dead

    def _career_due(self) -> bool:
        """The career has something to do, and is not put off until some levels later for the deaths there."""
        if self.career is None or not self.career.due():
            return False
        slow = self.state.quest_slow.get(str(self.career.profession.quest_id)) if not self.cfg.second_class else None
        return slow is None or self.session.char.level >= slow + CAREER_LEVELS or self.career.has_proof()

    def _wants_fists(self) -> bool:
        """
        The quest of its class counts only what falls to fists, it has none worth wearing, and a merchant elsewhere has some it
        can pay. 2026-12-30: two stood with 60 000 adena and a Gladius all night, only the Orc Village sells the cheap ones.
        """
        career = self.career
        return career is not None and self.equipment.gear.favourite == FISTS and not career.has_proof() \
            and self.equipment.far_weapon() is not None

    def _wants_shadow(self, saving: bool) -> float:
        """How much it wants the weapons for its coupons (:class:`~.shadow.ShadowArms`), 0: not now."""
        if not self.arms.due():
            return 0.0
        if self.arms.near() is not None:
            return SHADOW_NEAR
        return SHADOW_TRIP if not saving and self.arms.due(GONE_MIN) and self.arms.master() is not None else 0.0

    def _wants_guild_arms(self) -> float:
        """How much it wants a weapon of the Adventurers' Guild (:class:`~.guild_arms.GuildArms`), 0: not now."""
        near = self.guild_arms.near()
        return SHADOW_NEAR if near and self.guild_arms.due() else 0.0 if near else self.guild_arms.trip()

    def _fear(self) -> float:
        """Deaths on the way of the test quest without progress, at this level or (a death may cost one) above; old ones count less."""
        now, level = time.time(), self.session.char.level
        return min(sum(0.5 ** ((now - at) / FORGIVE_S) for at, lv in self._career_deaths if lv >= level), 5.0)

    # ------------------------------------------------------------------
    # The steps
    # ------------------------------------------------------------------

    def _do_hunt(self) -> bool:
        s, p, mood = self.session, self.persona, self.mood
        if self.in_town:
            ready = self.hunt_check.prepare(time.time(), dungeon=self._to_dungeon(), **self.supply_market())
            if not ready:
                return False  # nobody leaves town without the least for the hunt
            self.stow_crystals()
        level, deaths, called = s.char.level, self.fighter.deaths, self._called_away()
        # short of adena it takes easy monsters: they cost fewer potions than they bring
        easy = SAVING_BELOW if self._saving() else 0.0
        if self.hunt_check.unshot:  # its blows do half: a softer monster, rather than waiting in town for shots
            easy = max(easy, UNSHOT_BELOW)
        if self.need_watch is not None and self.need_watch.does("careful"):
            easy = max(easy, CAREFUL_BELOW)
        result = self.hunter.hunt_ground(
            wanted=level - 1.0 - easy + RISK_LEVELS * (p.risk - 0.5) - 2.0 * mood.tilt * p.stability, keep=mood.boredom < BORED,
            until=lambda: s.char.level > level or self._must_shop() or called()
            or (self.mind is not None and self.mind.interrupt())
            or bool(self._clan_waits()),
            timeout=self.rng.uniform(0.5, 1.5) * self.cfg.hunt_round_s)
        for _ in range(self.fighter.deaths - deaths):
            mood.died()
        # "done" without a kill: the way there took the potions, or brought the next level
        return result is not None and result.deaths < 2 and (result.kills > 0 or result.reason == "done")

    def _activity(self) -> str | None:
        """What it does, for its boredom: in company another place or another leader is something new."""
        if not self._step:
            return None
        return self._step[0] if self._step[0] != "mind" or self.mind is None else f"mind {self.mind.activity()}"

    def _died_in_company(self) -> None:
        """A death while the mind leads it: the hunt and the Seven Signs count theirs themselves."""
        dead = bool(self.session.world.dead)
        if dead and not self._lay_dead and self._step[:1] == ("mind",):
            self.mood.died()
        self._lay_dead = dead

    def class_quest_calls(self) -> bool:
        """
        The quest or the change of the first class is open and nothing keeps the character from it: neither the fare nor
        deaths and vain tries of late, nor its own mind. In a party it stands still, so the player looks for none and says
        goodbye to its own. 2026-12-29: of 109 agents who joined no party for the quest 15 were at it and 58 hunted alone.
        """
        now = time.time()
        if now >= self._quest_calls[0]:
            count, at = self.failures.get("career", (0.0, now))
            self._quest_calls = now + QUEST_CALLS_S, (
                not self.cfg.second_class and (self._wants_fists() or self._career_due() and not self._saving())
                and now >= self._quest_passed[1]
                and self._fear() + count * 0.5 ** ((now - at) / FORGIVE_S) < QUEST_TROUBLE)
        return self._quest_calls[1]

    def _career_calls(self) -> bool:
        """A quest of the second class that was set aside may be tried again."""
        return bool(self.cfg.second_class) and self.career is not None and self.career.due()

    def _called_away(self) -> Callable[[], bool]:
        """
        Whether the career calls the character from the work it begins now. One that was due already does not: the
        character chose the work over it (deaths there, short of the fare).
        """
        return (lambda: False) if self._career_calls() else self._career_calls

    def _needs_party(self) -> bool:
        """
        A support without a party, too high to fight alone: it looks for one (the society's part, :class:`PartyWish`),
        trades and sees to its things in town meanwhile. Without a mind nobody could take it along.
        """
        char = self.session.char
        needs = self.mind is not None and self.hunter.alone and not hunts_alone(char.class_id, char.level)
        if needs:
            self._lone_since = self._lone_since or time.time()
        else:
            self._company_came()
        return needs

    def _company_came(self) -> None:
        """It has a party: the wait for the next one begins anew."""
        self._lone_since, self._in_vain = 0.0, (0.0, 0.0)

    def _waits_in_vain(self) -> float:
        count, at = self._in_vain
        return count * 0.5 ** ((time.time() - at) / FORGIVE_S)

    def _lightly(self) -> int:
        """
        For a support that needs a party: so many levels weaker its monsters have to be at least when it hunts alone all
        the same, 0: it waits. 2026-12-27: five clerics of level 31-33 stood in Dion for up to 50 minutes of an hour, there
        was nobody to go with. After two deaths alone within an hour it waits again, as long as the first time (from
        level TOP on for the rest of the hour). From level HIGH on, where fewer play, it waits a part of that time.
        """
        now, after = time.time(), self.mind.tuning["support_alone_after_min"] * 60.0
        level, deadly = self.session.char.level, self.fighter.deadly
        after *= HIGH_LONE if level >= HIGH else 1.0
        if not after or now - self._lone_since < after:
            return 0
        if deadly.often_alone(now) and (level >= TOP or now - deadly.last_alone < after):
            return 0
        return max(round(self.mind.tuning["support_alone_below"]), 1)

    def _do_company(self) -> bool:
        """In a town, where the others are and nothing bites: a while there until a party calls."""
        s = self.session
        if not self.in_town and not self.traveller.go_home():
            return False
        s.wait_until(lambda: self.in_fight or self._market_stop(), self.rng.uniform(*COMPANY_S))
        if not self._market_stop():
            self._in_vain = (self._waits_in_vain() + 1.0, time.time())
        return True

    def _woke_in_a_camp(self) -> bool:
        """
        It left the game with its party among monsters too many for one, and is there again by itself. 2026-12-27: a
        warlock went on with the hunt where the run before had ended and died at once.
        """
        return self.hunter.alone and self._in_a_camp()

    def _in_a_camp(self) -> bool:
        s = self.session
        return not s.world.dead and not self.in_town and self.fighter.density.closed_to_one(s.position)

    def leave_for_the_night(self) -> None:
        """
        Before it leaves the game: with a scroll out of a place where one alone does not last. 2026-12-27 two died
        eight and nineteen seconds after they had come back into the game, before they could do anything.
        """
        if self._in_a_camp() and self.session.items_of(SCROLL_OF_ESCAPE):
            self.traveller.escape()

    def _do_leave_camp(self) -> bool:
        return self.traveller.go_home(unstuck=False)

    def _must_shop(self) -> bool:
        """The hunt cannot go on without a shop, and the last visit to one was no failure."""
        count, at = self.failures.get("shop", (0.0, 0.0))
        failed = count * 0.5 ** ((time.time() - at) / FORGIVE_S) > 0.5
        return not failed and (self.equipment.need_of_shop(self.persona.conscientiousness) > MUST_SHOP
                               or not self.hunt_check.ready(in_town=False) and not self.in_town)

    @property
    def in_town(self) -> bool:
        return self.traveller.town.contains(*self.session.position[:2])

    def _to_dungeon(self) -> bool:
        """Whether the ground it keeps to lies in a dungeon (nothing is sold on the way there or back)."""
        g = self.hunter.ground
        return g is not None and g["cz"] == g["cz"] and dungeon_at(g["cx"], g["cy"], g["cz"]) is not None

    def _do_mind(self, mode: str) -> bool:
        together = not self.hunter.alone
        done = self.mind.run_mode(mode)
        if together or not self.hunter.alone:
            self._company_came()
        return done

    def _do_errand(self, who: str) -> bool:
        return self.errands.run(who)

    def _do_gemstone(self) -> bool:
        return self.errands.gemstone()

    def _do_career(self) -> bool:
        deaths, level = self.fighter.deaths, self.session.char.level
        weapon = self.career.weapon()
        if weapon and not self.equipment.hold(weapon):
            return False
        try:
            moved_on = self.career.advance()
        finally:
            if weapon:
                self.equipment.hold(0)
        died = self.fighter.deaths - deaths
        if moved_on:
            self._career_deaths.clear()
        self._career_deaths += [(time.time(), level)] * died
        if died and len(self._career_deaths) >= CAREER_DEATHS and not self.cfg.second_class:
            quest_id, self._career_deaths = self.career.profession.quest_id, []
            self.state.quest_slow[str(quest_id)] = level
            log.info("Quest %d: died there %d times without getting on, put off to level %d", quest_id, CAREER_DEATHS, level + CAREER_LEVELS)
        # a death is no dead end: gear, buffs and another level first, then again
        return moved_on or died > 0

    def _do_change(self) -> bool:
        return self.career.change()

    def _do_skills(self, _level: int) -> bool:
        return bool(self.trainer.learn()) or not self.trainer.due()

    def _do_books(self, _level: int) -> bool:
        return self.errands.buy_books(self.trainer.books_wanted())

    def _do_buffs(self, _level: int) -> bool:
        return self.errands.buffs()

    def _do_shop(self, _level: int) -> bool:
        if self.in_town:
            self.hunt_check.shots_of_players(time.time())
        before, need = self._belongings(), self.equipment.need_of_shop(self.persona.conscientiousness)
        done = self.equipment.supply(self.persona.conscientiousness, gear=not self._saving(), **self.supply_market())
        self.equipment.stock(self.hunt_check.order(dungeon=self._to_dungeon()))
        if self.keys is not None and (order := self.keys.order()) and self.equipment.has_merchant(THIEF_KEY):
            self.equipment.stock(order)
        # nothing changed hands: something else then, not the same shop again (2026-12-27: ptlr401 reached no merchant 18
        # times; a bag half full of what is not for the merchant sent ptyllm18 to the same grocer 69 times in an hour)
        return done and (self._belongings() != before or self.in_town and need <= SHOP_NEEDED)

    def _out_of_keys(self) -> bool:
        """In town, where a merchant has the Thief Keys it is short of."""
        return self.keys is not None and self.in_town and bool(self.keys.calls()) and self.equipment.has_merchant(THIEF_KEY)

    def has_shopping(self, **place) -> bool:
        """Whether a visit to the shops would change anything: something to sell, to stow or to buy."""
        return (self.equipment.need_of_shop(self.persona.conscientiousness) > SHOP_NEEDED or self.equipment.parts_with()
                or self._out_of_keys() or any(lack.stops for lack in self.hunt_check.lacks(**place)))

    def _belongings(self) -> tuple[int, dict[int, int]]:
        """The adena and what is in the bag."""
        bag: dict[int, int] = {}
        for i in self.session.char.items:
            bag[i["item_id"]] = bag.get(i["item_id"], 0) + int(i.get("count") or 1)
        return self.session.adena, bag

    def supply_market(self) -> dict:
        """The market's say in a shop visit: what the merchant must not get and what goes to the warehouse."""
        if self.market is None:
            return {}
        self.market.plan(write=True)
        return self._kept_back()

    def _kept_back(self) -> dict:
        """``supply_market`` by the market's last plan."""
        return {} if self.market is None else {"hold": self.market.held(),
                                               "stash": self.market.to_stow()}

    def _do_signs(self, what: str) -> bool:
        s, level, deaths = self.session, self.session.char.level, self.fighter.deaths
        ok = self.signs.run(what, until=lambda: s.char.level > level or self._must_shop() or (
            self.mind is not None and self.mind.interrupt()), timeout=self.rng.uniform(0.5, 1.5) * self.cfg.hunt_round_s)
        for _ in range(self.fighter.deaths - deaths):
            self.mood.died()
        return ok

    def _do_enchant(self, what: str) -> bool:
        return self.enchant.run(what, lambda: self.in_fight or bool(self._clan_waits()))

    def _do_soul(self, what: str) -> bool:
        return self.soul.run(what)

    def _do_pet(self, what: str) -> bool:
        if self._must_shop():
            self._do_shop(self.session.char.level)
        quest = self.pet_desk.quest() or 0
        called, deadly, lesson = self._called_away(), self._deadly_quest(quest), self.trainer.called()
        ok = self.pet_desk.run(what, lambda: self.mind is not None and self.mind.interrupt() or called() or deadly() or lesson())
        deadly()  # a death of its last steps
        return ok

    def _do_clan(self, what: str) -> bool:
        return self.clan_desk.run(what)

    @contextmanager
    def _sparing(self):
        """A stay in a store: a shadow weapon in the hand would run out there."""
        spared = self.arms is not None and self.arms.spare()
        try:
            yield
        finally:
            if spared:
                self.equipment.wear_best()

    def _do_market_sell(self) -> bool:
        self.market.plan(write=True)
        with self._sparing():
            done = self.market.market_sell(stop=self._market_stop)
        self._sat = self._sat or done
        return done

    def _do_market_buy(self) -> bool:
        """A buy store for the goods of the next piece of gear."""
        with self._sparing():
            done = self.market.market_buy(self.market.buy_items(), stop=self._market_stop)
        self._bought_at = time.time()
        return done

    def _do_craft_service(self) -> bool:
        """A craft store: what others bring the goods for."""
        with self._sparing():
            return self.market.serve(stop=self._market_stop)

    def _do_craft_order(self) -> bool:
        """Have a crafter make something out of the goods it gathered."""
        plan = self.market.orders.ready()
        return plan is not None and self.market.order_craft(plan, self.equipment.stock, self._market_stop)

    def _shots_of_players(self, shot: int, count: int) -> int:
        # half a minute at the stores: only a monster ends it. The mind orders it too, and it is at the head of a party
        # or behind its leader then, which :meth:`_market_stop` takes for another command
        # by itself; and a partner who waits with the shots agreed on
        got = 0
        for kind in shot_kinds(shot):  # a mage found no blessed ones in three towns, and somebody had the plain
            if got < count:
                got += self.market.buy_shots(kind, count - got, stop=lambda: self.in_fight or self._deal_waits())
        if got:
            self.equipment.auto_shots()
        return got

    def _do_shots(self) -> bool:
        """
        To a market for the shots no merchant has, one they are known to be sold on if there is any; without a seller
        there it plays on without, until it hears of one.
        """
        shot, town = self.equipment._shot_item(), self._shots_town()
        if not shot or not town or not self.market.go_to(town):
            return False  # no way there from here: from the next place perhaps
        self._shots_trip_at = time.time()
        count = self.hunt_check.norms()[SHOTS].full - shots_left(self.session, shot)
        if count > 0:
            got = self._shots_of_players(shot, count)
            for kind in shot_kinds(shot):
                if got:
                    self.market.where.found(kind)
                elif not self.in_fight and not self._deal_waits():
                    self.market.where.in_vain(kind, town, time.time())
            # a crafter has them at hand without a store: it is asked, and waits for the answer here
            if not got and not self.in_fight and not self._deal_waits() and self.market.missed_shots(shot_kinds(shot)) and self.mind is not None:
                self.mind.look_at_market()
                self.session.wait_until(lambda: self._deal_waits() or self.in_fight, ANSWERED_S)
        self._shots_for_the_party()
        return True

    def _shots_for_the_party(self) -> None:
        """What the others of the party asked for, now that it stands on the market."""
        errand = getattr(self.mind, "errand", None)
        for item, count in errand.wanted(time.time()).items() if errand is not None else ():
            errand.got(item, self.market.buy_shots(item, count, stop=lambda: self.in_fight or self._deal_waits()))

    def _deal_waits(self) -> bool:
        return self.mind is not None and self.mind.deal_waits()

    def _may_look_for_shots(self) -> bool:
        return self.market is not None and self.hunt_check.only_players_have_shots() \
            and self.session.adena >= SHOTS_TRIP_ADENA and time.time() - self._shots_trip_at >= SHOTS_TRIP_S \
            and self.market.may_buy(self.equipment._shot_item(), 1) > 0

    def shots_sold_in(self) -> str:
        """The town it knows players sell the shots in that it is out of, ``""``: not out of them, or it knows none."""
        if not self._may_look_for_shots():
            return ""
        town = self._shots_town()
        now = time.time()
        return town if any(town in self.market.where.known(i, now) for i in shot_kinds(self.equipment._shot_item())) else ""

    def shots_looked_for_in(self) -> str:
        """The town to look for them in without any news of a seller, ``""``: not out of them, or it stands in none it has not looked at."""
        return "" if not self._may_look_for_shots() or self.shots_sold_in() else self._shots_town()

    def shot_of_players(self) -> int:
        """The shot it is out of and no merchant has, 0: none."""
        return (self.equipment._shot_item() or 0) if self.market is not None and self.hunt_check.only_players_have_shots() else 0

    def _shots_town(self) -> str:
        """Where to look for the shots it needs, ``""``: nowhere for now."""
        self.market.hear()
        where, now, at = self.market.where, time.time(), self.session.position[:2]
        kinds = shot_kinds(self.equipment._shot_item() or 0)
        return where.pick(next((i for i in kinds if where.known(i, now)), kinds[0]), *at, now)

    def _own_shots(self) -> dict[int, int]:
        shot = self.equipment._shot_item()
        return {shot: OWN_SHOTS} if shot else {}

    def _do_recipe(self) -> bool:
        """Learn the recipes in the bag that are worth it; the weakest of a full book give way, one for one."""
        choice = self.market.craft.recipe_choice()
        learned = sum(self.recipes.learn(recipe) for recipe in choice.learn)
        for recipe in choice.forget[:learned]:
            self.recipes.forget(recipe)
        self._tell_circle()
        return learned > 0

    def _asks_buffs(self) -> bool:
        """It means to ask strangers for buffs, has none, and somebody is about to ask."""
        s = self.session
        if self.need_watch is None or not self.need_watch.does("ask") or time.time() - self._asked_at < ASK_BUFFS_S:
            return False
        on = {int(b.get("skill_id", 0)) for b in getattr(s.char, "buffs", []) or []}
        return not on & set(ASKED_FOR) and any(s.distance(x, y) <= ASK_BUFFS_FROM for x, y in s.players.values())

    def _do_ask_buffs(self) -> bool:
        """Say it in the open chat and wait a moment for somebody kind."""
        s, self._asked_at = self.session, time.time()
        s.send(packets.build_say2(self.rng.choice(ASK_BUFFS), 0))

        def given() -> bool:
            return bool({int(b.get("skill_id", 0)) for b in getattr(s.char, "buffs", []) or []} & set(ASKED_FOR))

        s.wait_until(lambda: self.in_fight or given(), self.rng.uniform(*ASK_WAITS_S))
        if given():
            s.idle(self.rng.uniform(6.0, 12.0))  # the rest of the set
        return given()

    def _do_handover(self) -> bool:
        return self.handover.go()

    def _tell_circle(self) -> None:
        craft = self.market.craft
        self.state.recipes_passed = max(self.state.recipes_passed, craft.recipe_choice().passed)
        craft.tell()

    def _do_stockroom(self) -> bool:
        """See what the warehouse holds from before it was a crafter, and take the recipes it can learn out of it."""
        room = self.market.stockroom
        if not room.look():
            return False
        room.fetch(self.market.craft.stowed_recipes(room.counts))
        return True

    def _kept_for_work(self) -> bool:
        """It saves for its own work: no adena for other trade."""
        return self.market.saving is not None and self.market.saving.lacks() > 0

    def _do_crystallize(self) -> bool:
        """Break the gear a merchant would get for half its price."""
        return sum(self._break(item) for item in self._to_break()) > 0

    def _to_break(self) -> list[dict]:
        kept = self.equipment.not_for_sale()
        return [item for item in self.market.to_break() if item["item_id"] not in kept]

    def _do_crystals(self) -> bool:
        """Buy a piece of the merchants, break it and have crystals to sell."""
        piece = self.market.craft.crystals.piece()
        if piece is None or not self.equipment.stock({piece[0]: 1}).get(piece[0]):
            return False
        item = next((i for i in self.session.char.items if i["item_id"] == piece[0] and not i.get("equipped")), None)
        return item is not None and self._break(item, piece[1]) > 0

    def _break(self, item: dict, paid: int = 0) -> int:
        got = self.workshop.crystallize(item)
        self.market.log.write("crystals", item_id=item["item_id"], count=got, paid=paid)
        return got

    def _do_craft(self) -> bool:
        """One order: the goods from the merchants, crystals out of the spare gear, then the work."""
        planner, s = self.market.craft, self.session
        order = planner.order()
        if order is None:
            return False
        patience = WorkPatience(self._almost_done)
        stop = lambda: self._work_stop(patience)  # noqa: E731
        self.market.close_stores()  # the server lets nobody work who sits in a store
        if self.market.stockroom.fetch(planner.to_fetch(order)):
            order = planner.order() or order  # the warehouse showed what it really holds
        if order.buy:
            self.equipment.stock(order.buy)
        for item_id, lacks in planner.bill(order.recipe, order.runs).lacks.items():
            if item_id in GRADES:
                # what was bought to be broken is broken, however good it is: 2026-12-30 eight of eleven rings went on the finger
                kept = self.equipment.not_for_sale() - order.buy.keys()
                for item in (i for i in planner.scraps(item_id, lacks, frozenset(order.buy)) if i["item_id"] not in kept):
                    if stop():
                        return False
                    self.workshop.crystallize(item)
        bill = planner.ready(order)
        if bill is None:
            log.info("Not all goods for %s are there", order.recipe.name)
            return False
        if not order.own and bill.mp >= STALL_MP * (s.char.max_mp or 0):
            self.market.to_the_square()
        waited, self._sat = self.workshop.waited, False
        made = self.workshop.work(bill.steps, stop)
        self._broken_off = (order.recipe.id, time.time()) if made.stopped == "interrupted" else (0, 0.0)
        if self.workshop.waited > waited:
            self.state.mana_waited += self.workshop.waited - waited
            self._save()
        if made.runs and planner.is_gear(order.recipe.product_id):
            self.equipment.wear_best()  # better than what it wears: that one goes to the store then
        self.market.log.write("craft", item_id=order.recipe.product_id, runs=made.runs, count=made.pieces,
                              cost=round(order.cost, 1), price=order.price, own=order.own, stopped=made.stopped)
        self._tell_circle()
        return made.runs > 0

    def _work_beside(self, promised: dict[int, int]) -> Callable[[Callable[[], bool]], bool] | None:
        """
        The work with what is in the bag while it waits for the partner of a deal, ``None``: there is none. Nothing that
        takes of what it has ``promised``, and no way to a merchant or the warehouse.
        """
        planner, mind = self.market.craft, self.mind
        order = planner.order()
        bill = planner.ready(order) if order is not None else None
        if bill is None or bill.taken.keys() & promised.keys():
            return None

        def work(stop: Callable[[], bool]) -> bool:
            began, self._promised = time.time(), promised
            try:
                made = self.workshop.work(bill.steps, lambda: stop() or self.in_fight or mind is not None and mind.book.mode.kind != "free")
            finally:
                self._promised = {}
            self.market.log.write("craft", item_id=order.recipe.product_id, runs=made.runs, count=made.pieces,
                                  cost=round(order.cost, 1), price=order.price, own=order.own, stopped=made.stopped, waiting=True)
            self.workday.done("craft", began)
            return made.runs > 0

        return work

    def _work_waits(self) -> bool:
        """
        It is away from the markets, with the adena for a batch of what the players look for; or it has not seen a market
        since it came into the game: it goes and looks.
        """
        return self.workday is not None and not self._at_market() and self.workday.calls() and not self.session.party \
            and (self.market.saving.start() is not None or not self.market.saving.knows()) and not self.market.saving.lacks()

    def _at_market(self) -> bool:
        return self.in_town and self.market is not None and self.market.market_spot() is not None

    def _do_work_trip(self) -> bool:
        """To the nearest market, to work there."""
        if not self.market.go_to():
            self.workday.nothing_to_do()
            return False
        if self.market.craft.order() is None or not self._at_market():
            self.workday.nothing_to_do()
        return True

    def _do_market_trip(self) -> bool:
        return self.market.go_to(self.market.other_market())

    def _do_shop_buy(self) -> bool:
        return self.market.buy_bargains() > 0

    def _do_offline_shop(self) -> bool:
        """The end of the session: an offline store with the loot worth it, then out of the game."""
        return self.leave_offline()

    def _do_sell_to_buyshop(self) -> bool:
        self.market.plan(write=True)
        return self.market.sell_to_buyshops(travel=True) > 0

    def _do_browse_shops(self) -> bool:
        return self.market.go_round(stop=self._market_stop) > 0

    def _do_warehouse_deposit(self) -> bool:
        self.market.plan(write=True)
        return bool(self.market.deposit())

    def _do_npc_sell(self) -> bool:
        self.market.plan(write=True)
        return self.market.npc_sell(KEEP | self.equipment.not_for_sale()) > 0

    def _do_gear(self, _level: int) -> bool:
        return self.equipment.buy_upgrades()

    def _do_shadow(self) -> bool:
        return self.arms.take()

    def _do_guild_arms(self) -> bool:
        return self.guild_arms.take()

    def _do_weapon(self) -> bool:
        return self.equipment.buy_far_weapon()

    def _do_travel(self, _level: int) -> bool:
        region = self.traveller.region
        return self.traveller.teleport(region.gatekeeper, region.travel_to)

    def _quest_lacks(self, quest_id: int) -> dict[int, int]:
        """What the quest's NPC waits for and the character has not got."""
        lacks = self.state.quest_lacks.get(str(quest_id), {})
        return {int(i): n for i, n in lacks.items() if self.session.item_count(int(i)) < n}

    def _affords_for_quest(self, lacks: dict[int, int]) -> bool:
        """Whether merchants near by have all of ``lacks`` for a small part of the purse."""
        s, k = self.session, self.session.knowledge
        price = sum(k.item_price(i) * (n - s.item_count(i)) for i, n in lacks.items())
        return price <= s.adena * QUEST_SHARE and all(self.traveller.merchant(i) is not None for i in lacks)

    def _quest_waits(self, quest_id: int) -> bool:
        lacks = self._quest_lacks(quest_id)
        return bool(lacks) and not self._affords_for_quest(lacks)

    def _hard_way(self, quest_id: int) -> bool:
        """Whether the way to the quest's NPCs is too hard yet; who likes risk goes a level earlier, a careful one later."""
        return self.quests.hard_way(quest_id, bold=self._boldness())

    def _boldness(self) -> int:
        return round(RISK_LEVELS * (self.persona.risk - 0.5))

    def _deadly_quest(self, quest_id: int) -> Callable[[], bool]:
        """Counts the deaths alone at the quest from now on; ``True`` once it is put off for them."""
        seen, deaths = self.fighter.deaths, LoneDeaths(self.state.quest_deaths)

        def deadly() -> bool:
            nonlocal seen
            now, new, seen = time.time(), self.fighter.deaths - seen, self.fighter.deaths
            if new > 0 and self.hunter.alone:
                deaths.note(quest_id, new, now)
                if deaths.put_off(quest_id, now):
                    log.info("Quest %d: died there alone twice within an hour, put off for %.0f min", quest_id, PUT_OFF_S / 60.0)
            return deaths.put_off(quest_id, now)

        return deadly

    def _bring_for_quest(self, quest_id: int) -> bool:
        """Buy what the quest's NPC waits for; ``False``: too dear, or not to be had."""
        lacks = self._quest_lacks(quest_id)
        if lacks and self._affords_for_quest(lacks):
            self.equipment.stock({i: n - self.session.item_count(i) for i, n in lacks.items()})
        return not self._quest_lacks(quest_id)

    def _run_quest(self, quest_id: int) -> str:
        """One go at a quest without a plan; a shop needed already comes first."""
        if self._must_shop():
            self._do_shop(self.session.char.level)
        # what the shop did not mend must not break the hunt off at once: one agent came back to its quest 339 times,
        # for 6 seconds each, with a bag too heavy (2026-12-26)
        pause = (lambda: False) if self._must_shop() else self._must_shop
        called, deadly, lesson = self._called_away(), self._deadly_quest(quest_id), self.trainer.called()

        def stop() -> bool:
            return self.mind is not None and self.mind.interrupt() or called() or deadly() or lesson()

        if self._trades_tokens(quest_id):
            result = self.enchant.sources.run(quest_id, pause, stop, timeout=1.5 * self.cfg.hunt_round_s)
        else:
            result = run_generic(self.quests, quest_id, pause=pause, stop=stop)
        deadly()  # a death of its last steps
        key = str(quest_id)
        if result == "lacks":
            self.state.quest_lacks[key] = {str(i): n for i, n in self.quests.lacks[quest_id].items()}
        else:
            self.state.quest_lacks.pop(key, None)
        return result

    def _do_quest(self, quest_id: int) -> bool:
        if self._hard_way(quest_id):
            log.info("Quest %d is put off: the way to its NPCs is too hard yet", quest_id)
            return True
        if quest_id in PLANS:
            deadly = self._deadly_quest(quest_id)
            result = "done" if run_plan(self.quests, quest_id, stop=deadly) else "paused" if deadly() else "stuck"
        else:
            result = "lacks"
            if self._bring_for_quest(quest_id):
                result = self._run_quest(quest_id)
                if result == "lacks" and self._bring_for_quest(quest_id):
                    result = self._run_quest(quest_id)
        log.info("Quest %d %s: %s", quest_id, (self.session.knowledge.quest(quest_id) or {}).get("name"), result)
        if result == "done":
            self.state.done_quests.append(quest_id)
        elif result in ("refused", "fruitless"):  # not for this character: never again
            self.state.failed[f"quest/{quest_id}"] = 99
        elif result == "slow":  # some levels later its monsters fall faster
            self.state.quest_slow[str(quest_id)] = self.session.char.level
            self.state.quest_pace.pop(str(quest_id), None)
        return result in ("done", "paused", "slow")


def _key(step: tuple) -> str:
    """Failures are remembered per kind of step (and per quest), not per level."""
    return "/".join(str(x) for x in (step if step[0] in ("quest", "errand") else step[:1]))
