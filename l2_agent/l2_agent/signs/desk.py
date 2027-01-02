"""
The Seven Signs as one character plays them: which side and seal it takes, and what it does in each period.

The character's round (:meth:`character.Character.options`) gets the desk's options, each a step ``("signs", what)``
with a score 0-1, and :meth:`SignsDesk.run` does the step:

* ``look``: ask a priest what period it is (the character has not heard for a while);
* ``join``: join its side at a priest of that side (recruiting or competition period, first class needed);
* ``hunt``: dive down to a necropolis or catacomb of its level, get in and hunt there (Seal Stones, Ancient Scrolls of
  quest 385 Yoke of the Past, whose Blank Scrolls the Merchant of Mammon wants);
* ``contribute``: give the Seal Stones to its side (competition period);
* ``exchange`` / ``reward``: the winners change their stones for Ancient Adena and take the reward for those given
  (validation period);
* ``mammon``: look for the Merchant of Mammon and buy an armor enchant of its grade;
* ``aa``: change Ancient Adena it does not keep for the Merchant into adena at the Black Marketeer.

The side follows the persona and the purse, about half and half over many players: status and care lean to the Dawn
(the lords and the rich), fights and risk to the Dusk. It is drawn once per account, so a character stays with its side
from cycle to cycle unless it cannot pay the Dawn's fee.
"""

from __future__ import annotations

import logging
import random
import time

from l2_client import packets

from ..dialog import Talker, html_text
from ..hunting import Hunter
from ..rift.fragments import FragmentStock
from ..store import Record
from ..trade import Trader
from ..travel import Traveller
from .catalog import (
    ANCIENT_ADENA,
    ANCIENT_SCROLL,
    AVARICE,
    BLANK_SCROLL,
    CERTIFICATE,
    COMPETITION,
    DAWN,
    DAWN_FEE,
    DUSK,
    GNOSIS,
    MAMMON_MERCHANT,
    RECRUITING,
    STONE_VALUE,
    STRIFE,
    VALIDATION,
    SignsCatalog,
    cabal_name,
)
from .cycle import SignsCycle
from .dungeon import Dungeons
from .journal import SignsLog
from .mammon import MammonSeeker, MammonShop
from .priest import SignsPriest

log = logging.getLogger(__name__)

#: below this level there is no dungeon for the character (the Necropolis of Sacrifice starts at 20)
MIN_LEVEL = 20
#: the base classes (``profession.PROFESSIONS``' bases): a priest wants the first class
BASE_CLASSES = frozenset({0, 10, 18, 25, 31, 38, 44, 49, 53})
#: the quest of the Gatekeepers Ziggurat: Ancient Scrolls for Blank Scrolls
YOKE_OF_THE_PAST = 385
#: Ancient Adena kept back for the Merchant of Mammon by a character that buys from it
MAMMON_KEEP = 6000
#: the adena the Dawn's fee must leave in the purse
FEE_RESERVE = 10000
#: deaths that end a hunt in a dungeon: the first one, since it takes the character to a town above
HUNT_DEATHS = 1


def _clamp(x: float) -> float:
    return min(max(x, 0.0), 1.0)


class SignsDesk:
    """What one character does about the Seven Signs and how."""

    def __init__(self, session, agent: str, traits: dict, motives: dict, traveller: Traveller, talker: Talker,
                 trader: Trader, hunter: Hunter, record: Record, rng: random.Random | None = None):
        self.session = session
        self.agent = agent
        self.traits = traits
        self.motives = motives
        self.traveller = traveller
        self.talker = talker
        self.hunter = hunter
        self.rng = rng or random.Random()
        self.catalog = SignsCatalog(session.knowledge)
        self.journal = SignsLog(agent)
        self.cycle = SignsCycle(session, record)
        self.priest = SignsPriest(session, traveller, talker, self.catalog, self.cycle, self.journal)
        self.dungeons = Dungeons(session, traveller, talker, self.catalog, self.cycle, self.journal)
        self.seeker = MammonSeeker(session, traveller, self.dungeons, self.catalog, self.journal)
        self.shop = MammonShop(session, trader, talker, self.journal)
        #: why the last step failed, for the log and the mind
        self.refusal = ""
        #: who would go to the Rift gathers its fragments in the same dungeons
        self.fragments: FragmentStock | None = None

    # -- the side --------------------------------------------------------------------------------------------------

    def side(self) -> tuple[int, int]:
        """The side and seal the player wants: drawn from the persona, the same for an account every time."""
        t, m = self.traits, self.motives
        rng = random.Random(f"signs/{self.session.cfg.account}")
        dawn = 0.5 + 0.3 * (m.get("status", 0.5) - 0.5) + 0.2 * (t.get("conscientiousness", 0.5) - 0.5) \
            - 0.3 * (m.get("pvp", 0.5) - 0.5) - 0.2 * (t.get("risk", 0.5) - 0.5)
        cabal = DAWN if rng.random() < min(max(dawn, 0.15), 0.85) else DUSK
        weights = {AVARICE: 0.2 + m.get("economy", 0.5),
                   GNOSIS: 0.2 + (m.get("progress", 0.5) + m.get("exploration", 0.5)) / 2,
                   STRIFE: 0.2 + (m.get("pvp", 0.5) + m.get("status", 0.5)) / 2}
        seal = rng.choices(list(weights), weights=list(weights.values()))[0]
        return cabal, seal

    def can_pay_dawn(self) -> bool:
        s = self.session
        return s.item_count(CERTIFICATE) > 0 or s.adena >= DAWN_FEE + FEE_RESERVE

    # -- what it could do ------------------------------------------------------------------------------------------

    @property
    def stone_points(self) -> int:
        s = self.session
        return sum(v * s.item_count(i) for i, v in STONE_VALUE.items())

    def first_class(self) -> bool:
        return self.session.char.class_id not in BASE_CLASSES

    def underground(self) -> bool:
        return self.dungeons.inside() is not None or self.dungeons.in_hall() is not None

    def options(self) -> list[tuple[tuple, float]]:
        """The steps of the Seven Signs open to the character now and how much the player wants each."""
        s, c, t, m = self.session, self.cycle, self.traits, self.motives
        level = s.char.level
        if level < MIN_LEVEL:
            return []
        out: list[tuple[tuple, float]] = []
        points, aa = self.stone_points, s.item_count(ANCIENT_ADENA)
        if c.stale:
            out.append((("signs", "look"), _clamp(0.3 + 0.2 * t.get("openness", 0.5) + (0.2 if points else 0.0))))
        if c.period in (RECRUITING, COMPETITION) and not c.joined and self.first_class():
            out.append((("signs", "join"), _clamp(0.5 + 0.2 * m.get("status", 0.5) + 0.1 * m.get("social", 0.5))))
        if c.period == COMPETITION and c.joined and points:
            out.append((("signs", "contribute"), _clamp(0.25 + 0.45 * min(points / 1500.0, 1.0)
                                                      + 0.1 * t.get("conscientiousness", 0.5))))
        if c.period == VALIDATION and c.won:
            if points:
                out.append((("signs", "exchange"), _clamp(0.5 + 0.3 * min(points / 1500.0, 1.0))))
            if c.contributed and not c.rewarded:
                out.append((("signs", "reward"), 0.75))
            holds = c.seals.get(AVARICE)
            if holds in (None, c.cabal) and self.shop.wanted() and aa >= MAMMON_KEEP:
                heard = self.seeker.fresh(MAMMON_MERCHANT)  # someone said where it stands: worth going now
                out.append((("signs", "mammon"), _clamp(0.3 + 0.35 * m.get("economy", 0.5)
                                                      + 0.1 * m.get("exploration", 0.5) + (0.15 if heard else 0.0))))
        if aa - self._aa_kept() >= 1000:
            poor = 0.2 if s.adena < 20000 else 0.0
            out.append((("signs", "aa"), _clamp(0.2 + 0.3 * m.get("economy", 0.5) + poor)))
        if c.joined and c.period in (COMPETITION, VALIDATION) and self.dungeons.choose(level) is not None:
            out.append((("signs", "hunt"), _clamp(0.34 + 0.18 * m.get("exploration", 0.5) + 0.14 * m.get("economy", 0.5)
                                                  + (0.08 if self.dungeons.inside() else 0.0)
                                                  + (self.fragments.pull() if self.fragments is not None else 0.0))))
        return out

    def _aa_kept(self) -> int:
        """The Ancient Adena the character keeps for the Merchant of Mammon."""
        s = self.session
        if self.shop.wish is not None:
            return self.shop.wish.saves()
        wants = s.item_count(BLANK_SCROLL) > 0 or self.motives.get("economy", 0.5) > 0.55
        return MAMMON_KEEP if wants else 0

    # -- doing it --------------------------------------------------------------------------------------------------

    def run(self, what: str, until=lambda: False, timeout: float = 600.0) -> bool:
        """Do the step ``("signs", what)``; ``until`` / ``timeout`` end a hunt."""
        self.refusal = ""
        if what != "hunt" and what != "mammon" and (self.session.world.dead or self.underground()):
            if not self.surface():
                self.refusal = "cannot get out of the dungeon"
                return False
        ok = getattr(self, "do_" + what)(*(() if what != "hunt" else (until, timeout)))
        if not ok:
            self.refusal = self.refusal or self.priest.refusal or self.dungeons.refusal
            log.info("Seven Signs %s failed: %s (%s)", what, self.refusal, self.cycle.describe())
        return bool(ok)

    def surface(self) -> bool:
        """Out of the dungeon before a step that is not one of the Seven Signs (the ways of the towns are above)."""
        if self.session.world.dead:
            self.hunter.fighter.revive()  # the respawn is in a town
        if not self.underground() or self.dungeons.leave():
            return True
        if self.session.world.dead:  # died on the way out
            self.hunter.fighter.revive()
        return not self.underground()

    def do_look(self) -> bool:
        return self.priest.look() is not None

    def do_join(self) -> bool:
        cabal, seal = self.side()
        if cabal == DAWN and not self.can_pay_dawn():
            log.info("Dawn wanted, but no certificate and not %d adena: the Dusk", DAWN_FEE)
            cabal = DUSK
        ok = self.priest.join(cabal, seal)
        self.journal.write("join" if ok else "join_failed", cabal=cabal_name(cabal), seal=seal,
                           period=self.cycle.period, refusal=self.priest.refusal)
        return ok

    def do_contribute(self) -> bool:
        # most give everything at once; a careful one counts out the colours
        if self.rng.random() < 0.3 * self.traits.get("conscientiousness", 0.5):
            s = self.session
            stones = {i: s.item_count(i) for i in STONE_VALUE if s.item_count(i)}
        else:
            stones = None
        return bool(self.priest.contribute(stones))

    def do_exchange(self) -> bool:
        return self.priest.exchange_stones() > 0

    def do_reward(self) -> bool:
        return self.priest.claim_reward() > 0 or self.cycle.rewarded

    def do_aa(self) -> bool:
        amount = self.session.item_count(ANCIENT_ADENA) - self._aa_kept()
        return amount > 0 and self.priest.aa_to_adena(amount) > 0

    def do_mammon(self) -> bool:
        npc = self.seeker.find(MAMMON_MERCHANT)
        if npc is None:
            self.refusal = "no Merchant of Mammon found"
            return False
        # a sociable player tells the others where it stands
        if self.rng.random() < 0.1 + 0.35 * self.traits.get("extraversion", 0.5) + 0.25 * self.motives.get("social", 0.5):
            self.seeker.tell(MAMMON_MERCHANT, self.rng)
        return self.shop.buy_all() > 0

    def do_hunt(self, until, timeout: float) -> bool:
        s = self.session
        d = self.dungeons.inside()
        if d is None:
            d = self.dungeons.choose(s.char.level)
            if d is None:
                self.refusal = "no dungeon open for the level"
                return False
            if not self.dungeons.enter(d, until):
                # 2027-01-02 members of a new party went on to their dungeon for eleven minutes before they came
                return bool(until()) and not s.world.dead
        if YOKE_OF_THE_PAST not in s.quests:
            self.yoke(d.exit_keeper)
        if self.fragments is not None:
            self.fragments.take_quest(self.traveller, self.talker, d.inside)
        stones, scrolls = self.stone_points, s.item_count(ANCIENT_SCROLL)
        result = self.hunter.hunt(d.inside, until=lambda: until() or (not s.world.dead and self.dungeons.inside() is not d),
                                  timeout=timeout, max_deaths=HUNT_DEATHS)
        self.journal.write("hunted", dungeon=d.name, kills=result.kills, deaths=result.deaths,
                           stones=self.stone_points - stones, scrolls=s.item_count(ANCIENT_SCROLL) - scrolls)
        if s.item_count(ANCIENT_SCROLL) and not s.world.dead and self.dungeons.inside() is d:
            self.yoke(d.exit_keeper)
        return result.kills > 0 and result.deaths < HUNT_DEATHS

    # -- quest 385 -------------------------------------------------------------------------------------------------

    def yoke(self, keeper: int) -> int:
        """
        Quest 385 at a Gatekeeper Ziggurat: take it if not yet, else hand in the Ancient Scrolls (talking is enough);
        the Blank Scrolls got.
        """
        s, t = self.session, self.talker
        before = s.item_count(BLANK_SCROLL)
        dialog = self.traveller.visit(keeper, by_foot=True)
        menu = t.choose(dialog, r"^Script$")
        page = t.follow(menu) if menu else None
        pick = t.choose(page, r"Q00385_YokeOfThePast$")
        if pick is not None:  # more than one quest of the keeper: the list first
            page = t.follow(pick)
        for event in ("03.htm", "04.htm", "05.htm"):
            link = t.choose(page, rf"Q00385_YokeOfThePast {event}$")
            if link is None:
                break
            page = t.follow(link) or page
        asked = time.time()
        s.send(packets.build_request_quest_list())
        s.wait_until(lambda: s.quests_at >= asked and (s.item_count(BLANK_SCROLL) > before or YOKE_OF_THE_PAST in s.quests), 3.0)
        got = s.item_count(BLANK_SCROLL) - before
        self.journal.write("yoke", started=YOKE_OF_THE_PAST in s.quests, blank_scrolls=got,
                           text=html_text(page.html)[:80] if page else None)
        return got
