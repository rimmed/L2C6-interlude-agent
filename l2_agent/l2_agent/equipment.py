"""
What the character carries: which weapon and armor it wears, what it buys next, the shots and potions for the hunt,
what goes to the merchant and what to the warehouse.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable

from l2_actor.executor import BUFF_POTIONS, HEALING_POTION_IDS
from l2_client import packets

from . import servitors
from .config import CharacterConfig
from .gear import ARROWS, PAIRS, SHIELD_MASTERY, GearRater, _fits, _slot, _strength, better, grade_of, is_shadow, plus_of  # noqa: F401
from .gear_exchange import GearExchange
from .journal import recorded
from .navigation import STANCE_S
from .persona import clamp
from .regions import BOW, RECOMMENDATIONS, is_mage, weapon_kind
from .roles import SUPPORTS
from .session import Session
from .trade import TAX, Trader
from .travel import SCROLL_OF_ESCAPE, Traveller

log = logging.getLogger(__name__)

BLUE_GEM = 6353
LESSER_HEALING_POTION, HEALING_POTION = 1060, 1061
#: from this level on the Healing Potion is worth its price
HEALING_LEVEL = 30
SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER = 5789, 5790
#: shots by the grade of the weapon ("": none); every grocer that has shots sells all grades
SOULSHOTS = {"": 1835, "D": 1463, "C": 1464, "B": 1465, "A": 1466, "S": 1467}
SPIRITSHOTS = {"": 2509, "D": 2510, "C": 2511, "B": 2512, "A": 2513, "S": 2514}
BLESSED_SPIRITSHOTS = {"": 3947, "D": 3948, "C": 3949, "B": 3950, "A": 3951, "S": 3952}
#: scrolls that take one level of the death penalty away: up to which level of the character, the scroll
RECOVERY = ((19, 8594), (39, 8595), (51, 8596), (60, 8597), (75, 8598), (85, 8599))
#: seconds between two of them (their reuse is 10), and how long the effect may take
RECOVERY_WAIT_S = 12.0

#: the coupons for shadow weapons of the first and of the second class change, by the grade of the weapon
SHADOW_COUPONS = {"D": 8869, "C": 8870}
COUPONS = frozenset(SHADOW_COUPONS.values())
#: coupon of the Adventurers' Guild -> the weapons one gets for it (multisell 317606001 of no grade, 317606003 of grade D)
GUILD_ARMS = {7832: tuple(range(7816, 7822)), 7833: tuple(range(7822, 7832))}
#: what no merchant buys and nobody takes as a gift
LENT = COUPONS.union(GUILD_ARMS, *GUILD_ARMS.values())
#: items the character never sells
KEEP = {57, BLUE_GEM, *RECOMMENDATIONS, LESSER_HEALING_POTION, SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER,
        *SOULSHOTS.values(), *SPIRITSHOTS.values(), *BLESSED_SPIRITSHOTS.values(), 5588, SCROLL_OF_ESCAPE,
        *(scroll for _, scroll in RECOVERY),
        # the potions the fight drinks by itself: a merchant got Swift Attack and Alacrity potions for nothing
        *HEALING_POTION_IDS, *BUFF_POTIONS, 726, 728,
        # Scrolls of Resurrection (the plain, the event's, the Blessed one)
        737, 9157, 3936,
        # the Seven Signs (signs.catalog): Ancient Adena, the Seal Stones, the certificate, the Record, Ancient and
        # Blank Scrolls
        5575, 6360, 6361, 6362, 6388, 5707, 5902, 5965}
#: from this level on a few Scrolls of Escape are carried
ESCAPE_LEVEL = 10
#: from this level on a fight without potions is a gamble
POTIONS_LEVEL = 12
BAG_SLOTS = 80
#: Beast Soulshots of a summoner: bought when fewer are left, so many at once
BEAST_SHOTS_MIN, BEAST_SHOTS_BUY = 300, 1000
#: arrows of who shoots: bought when fewer are left, so many at once
ARROWS_MIN, ARROWS_BUY = 500, 1500
#: fewer arrows than this send it to a shop, that much it needs one then
ARROWS_OUT, NEED_ARROWS = 100, 0.9
#: the need for a shop (0-1) above which a hunt is broken off for it
MUST_SHOP = 0.6
#: a better weapon up to this many times the purse is worth saving for; meanwhile a piece of armor may cost this share
SAVE_FOR, SAVING_SHARE = 3.0, 0.1
#: at most this share of the adena goes to one piece of a grade
GRADED_SHARE = 0.6
#: under this share of the adena the price is no matter: the strongest piece. 2026-12-27 one with 67 million bought itself
#: up through six cheap earrings, one after the other
TRIFLE = 0.005


def weapon_of(session):
    """The row of the weapon in hand (``None``: none, or the bag is not known)."""
    items, knowledge = getattr(session.char, "items", None) or [], getattr(session, "knowledge", None)
    return next((row for i in items if i.get("equipped") and knowledge is not None
                 and (row := knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon"), None)


#: with fewer blessed spiritshots than this a mystic takes the plain ones it has
BLESSED_LEAST = 10


def shot_of(session) -> int | None:
    """
    The shot the weapon in hand takes (``None``: no weapon, or the bag is not known). A mystic's is the blessed one while
    it has some: a Spellsinger with 4000 of them in the bag cast without any.
    """
    weapon = weapon_of(session)
    if weapon is None:
        return None
    grade = weapon["crystal_type"] if isinstance(weapon["crystal_type"], str) else ""
    if not is_mage(session.char.class_id):
        return SOULSHOTS.get(grade)
    blessed, plain = BLESSED_SPIRITSHOTS.get(grade), SPIRITSHOTS.get(grade)
    count = {i["item_id"]: int(i.get("count", 1)) for i in session.char.items}
    # the last few, too few for a cast, do not keep it from the plain ones it has
    return blessed if count.get(blessed, 0) >= (BLESSED_LEAST if plain in count else 1) else plain


def arrows_of(session) -> int | None:
    """The arrows the bow in hand shoots, ``None``: no bow."""
    weapon = weapon_of(session)
    return ARROWS[grade_of(weapon)] if weapon is not None and weapon["weapon_type"] == BOW else None


def shot_kinds(shot: int) -> tuple[int, ...]:
    """``shot`` and what does as well for the weapon: the plain and the blessed spiritshots of a grade, ``shot`` first."""
    grade = next((g for kinds in (SPIRITSHOTS, BLESSED_SPIRITSHOTS) for g, i in kinds.items() if i == shot), None)
    other = {SPIRITSHOTS.get(grade), BLESSED_SPIRITSHOTS.get(grade)} - {None, shot}
    return shot, *sorted(other)


def staff_shot(session) -> int | None:
    """
    The soulshot of a support's staff: alone it hits its monsters with it, and spiritshots do nothing for a blow.
    ``None``: no support, or no weapon.
    """
    shot = shot_of(session) if session.char.class_id in SUPPORTS else None
    return next((SOULSHOTS[g] for kinds in (SPIRITSHOTS, BLESSED_SPIRITSHOTS) for g, i in kinds.items() if i == shot), None)


def shots_left(session, shot: int | None) -> int:
    """
    How many of ``shot`` are in the bag, with what does as well: the beginner's in a weapon without a grade, the
    plain and the blessed ones of a grade for each other.
    """
    beginner = {SOULSHOTS[""]: SOULSHOT_BEGINNER, SPIRITSHOTS[""]: SPIRITSHOT_BEGINNER}.get(shot)
    fit = {*shot_kinds(shot), beginner} - {None}
    return sum(session.item_count(i) for i in fit)


def shots_in_bag(session) -> int:
    """How many shots the weapon in hand can use; without a weapon: all of its kind."""
    shot = shot_of(session)
    if shot is not None:
        return shots_left(session, shot)
    mage = is_mage(getattr(session.char, "class_id", 0))
    kinds = (*SPIRITSHOTS.values(), *BLESSED_SPIRITSHOTS.values()) if mage else SOULSHOTS.values()
    return sum(session.item_count(i) for i in kinds)


def healing_potions(session) -> int:
    """The healing potions in the bag, of every strength: who carries greater ones needs no lesser ones."""
    return sum(session.item_count(i) for i in HEALING_POTION_IDS)


class Equipment:
    """Wears, buys and sells the character's things."""

    def __init__(self, session: Session, traveller: Traveller, trader: Trader, cfg: CharacterConfig):
        self.session = session
        self.traveller = traveller
        self.trader = trader
        self.cfg = cfg
        #: what the quests of the class change want: kept, not sold
        self.wanted: set[int] = set()
        #: a weapon a quest wants in hand whatever else is better, 0: none
        self._held = 0
        #: the level the gear was chosen at
        self._geared_at: int | None = None
        #: what a piece of gear is worth to this character
        self.gear = GearRater(session)
        #: ... beside its shadow weapon, which is soon gone: what it buys and wishes for
        self.own = self.gear.lasting()
        #: the weapons for its coupons (``shadow.ShadowArms``)
        self.arms = None
        #: those the Adventurers' Guild lends (``guild_arms.GuildArms``)
        self.guild_arms = None
        #: when it waits for a player's offer instead of paying the merchant (``market.gear_wish.GearWish``)
        self.wish = None
        #: (item id, the merchant's price) -> whether a player sold it one as good for less (``MarketDesk.before_merchant``)
        self.of_players: Callable[[int, int], bool] | None = None
        #: its pets (``pets.keeper.PetKeeper``), ``None``: it keeps none
        self.pets = None
        #: adena the shops must leave: the fare of the next journey
        self.kept = 0
        #: adena the gear must leave, e.g. a leader's for its clan's next level (shots and potions are bought all the same)
        self.saved = lambda: 0
        #: the part of it a much stronger weapon may take: who fights with a stick does not earn what it saves for
        self.for_weapon = lambda: 0
        #: Scrolls of Escape its windows lack (``Escort.scrolls_wanted``), bought with its own
        self.scrolls_for_windows = None
        #: what the market keeps back from the merchant, and what of it goes to the warehouse (``supply``'s ``hold`` and ``stash``)
        self.kept_back = None
        #: its old gear of no grade given for better (:mod:`.gear_exchange`)
        self.exchange = GearExchange(self)
        self._upgrade_key: tuple | None = None
        #: :meth:`far_weapon`: what it was looked up for, what it found, the lists with weapons of the kind
        self._far_key: tuple | None = None
        self._far: dict | None = None
        self._far_offers: tuple[str, list[dict]] | None = None
        self._upgrade: dict | None = None

    # ------------------------------------------------------------------
    # Worn
    # ------------------------------------------------------------------

    def wear_best(self) -> None:
        """Wear the strongest piece of the bag for each slot (quest rewards, drops) when it beats the worn one."""
        if self._held:
            return
        s, k = self.session, self.session.knowledge
        mage = is_mage(s.char.class_id)
        self._geared_at = getattr(s.char, "level", None)
        for item in self.gear.above_level():
            log.info("Item %d is above level %s: off", item["item_id"], self._geared_at)
            self._take_off(item)
        for slot, item in self.gear.best_in_bag().items():
            if slot in PAIRS:  # the server would swap always the same one of the two: make room for it
                worn_here = [i for i in s.char.items if i.get("equipped") and (row := k.item(i["item_id"])) is not None
                             and _slot(row) == slot]
                if len(worn_here) >= 2:
                    rows = {i["object_id"]: k.item(i["item_id"]) for i in worn_here}
                    self._take_off(min(worn_here, key=lambda i: _strength(rows[i["object_id"]], mage, plus_of(i))))
            self.wear(item, slot)

    def follow_level(self) -> None:
        """After a level won, or lost by a death: another grade may be allowed now, or no longer."""
        if self._geared_at != self.session.char.level:
            self.wear_best()

    def _take_off(self, item: dict) -> bool:
        s, oid = self.session, item["object_id"]
        s.idle(0.4)
        s.send(packets.build_use_item(oid))  # on a worn piece it takes it off
        return s.wait_until(lambda: not any(i["object_id"] == oid and i.get("equipped") for i in s.char.items), 2.0)

    def hold(self, item_id: int) -> bool:
        """Keep ``item_id`` in hand whatever else is better (a quest wants it); 0: the best weapon again."""
        s = self.session
        self._held = 0
        if not item_id:
            self.wear_best()
            return True
        item = next(iter(s.items_of(item_id)), None)
        if item is None or not item.get("equipped") and not self.wear(item, "weapon"):
            return False
        self._held = item_id
        return True

    def wear(self, item: dict, slot: str = "") -> bool:
        """Put ``item`` of the bag on; ``True`` once the inventory shows it worn."""
        s, oid = self.session, item["object_id"]
        with s.journal.action("equip", item=item["item_id"], slot=slot) as action:
            def on() -> bool:
                return any(i["object_id"] == oid and i.get("equipped") for i in s.char.items)

            # right after a purchase the server sends the whole bag once more, as it was before this. While the character
            # stands up from its store the server puts nothing on and says nothing: 2026-12-31 the shadow weapon stayed in
            # the bag 726 times of 795, and the next hunt went without it
            s.idle(max(0.4, getattr(s, "stance_at", 0.0) + STANCE_S - time.time()))
            s.send(packets.build_use_item(oid))
            worn = s.wait_until(on, 2.0)
            if not worn:
                s.send(packets.build_request_item_list())
                worn = s.wait_until(on, 2.0)
            log.info("%s %s (%s)", "Wearing" if worn else "Could not wear", s.knowledge.item_name(item["item_id"]), slot)
            if not worn:
                action.end("failed", "not worn")
        s.idle(0.3)
        return worn

    def _suits(self, item, mage: bool | None = None) -> bool:
        return self.gear.suits(item)

    def _worn(self, mage: bool | None = None) -> dict[str, float]:
        return self.own.worn()

    def best_upgrade(self) -> dict | None:
        """
        The piece to be had here that adds most strength per adena over the worn one: bought, or for an old piece and less
        adena (``exchange`` in the answer: the plan). One of a grade is bought of the merchant only when no player has
        offered it for a while (``self.wish``): players sell it cheaper.
        """
        s, k = self.session, self.session.knowledge
        merchants = {int(n["npc_id"]) for n in k.npcs_in(self.traveller.town, ("Merchant",))}
        # from the travelling age on some adena stays for the gatekeepers
        budget = s.adena - self.kept - self.saved() - (self.cfg.reserve if s.char.level < 14 else max(self.cfg.reserve, 10000))
        worn = self._worn()
        offers = self._on_sale(merchants, worn) + self._in_exchange(merchants, worn) if merchants else []
        bare = self.bare()
        if bare:  # a weapon before all else
            offers = [o for o in offers if _slot(k.item(o["item"])) == "weapon"] or offers
        # a player far behind with the weapon saves for one: only cheap pieces of armor until then
        least: dict[int, int] = {}
        for o in offers:
            if self.own.far_better(k.item(o["item"]), worn):
                least[o["item"]] = min(o["likely"], least.get(o["item"], o["likely"]))
        dream = any(budget < pay <= SAVE_FOR * s.adena for pay in least.values())
        best, lent = None, self.for_weapon()
        for o in offers:
            item, gain = k.item(o["item"]), o["gain"]
            # how much more damage it deals or stops; a dearer piece saves buying the next one soon
            weapon = _slot(item) == "weapon"
            purse = budget * SAVING_SHARE if dream and not weapon else budget
            if self.own.far_better(item, worn):
                purse += lent
            if grade_of(item):  # the shots and the potions of the next hunts come out of the same purse
                purse = min(purse, GRADED_SHARE * s.adena)
            stopgap = self.own.stopgap(item, s.adena)
            if stopgap is not None:  # it has better for the level it lost
                purse = min(purse, stopgap)
            # what fills in for the gear of its level: the strongest at once, not one cheap piece after the other
            cost = purse if stopgap is not None or bare else max(o["cost"], TRIFLE * s.adena, 1)
            worth = better(item, gain, worn) / math.sqrt(max(cost, 1)) if gain > 0 else 0.0
            if 0 < o["price"] <= purse and worth > 0 and (best is None or worth > best["worth"]):
                best = {**o, "worth": worth, "worn": worn.get(_slot(item), 0.0), "purse": int(purse)}
        if best is not None:
            best["merchant"] = self.traveller.nearest(best["npcs"])
            if best["merchant"] is None:  # the knowledge service went away in between: 2026-12-31 eight agents crashed
                return None
        return best

    def _on_sale(self, merchants: set[int], worn: dict[str, float]) -> list[dict]:
        """
        What ``merchants`` sell that suits it: the ``price``, what it is worth paying in adena (``cost``: the same), the
        price before a list was seen (``likely``), the ``gain`` in strength, the ``list`` and the ``npcs`` that have it.
        """
        s, k, out, bare = self.session, self.session.knowledge, [], self.bare()
        for row in k.buylist_rows(npc_ids=sorted(merchants)):
            item = k.item(row["item_id"])
            if item is None or item["type"] not in ("Weapon", "Armor") or not self.own.suits(item):
                continue
            if grade_of(item) and self.wish is not None and not self.wish.from_merchant(item) \
                    and not bare and self.own.stopgap(item, s.adena) is None:  # half dressed it does not wait for a player's
                continue
            sellers = [int(n) for n in row["npc_ids"] if int(n) in merchants]
            listed = row["price"] if not math.isnan(row["price"]) else item["price"]
            price = max(self.trader.price(n, listed) for n in sellers)
            out.append({"item": int(row["item_id"]), "price": price, "cost": price, "likely": TAX * float(item["price"]),
                        "gain": self.own.gain(item, worn), "list": int(row["list_id"]), "npcs": sellers, "exchange": None})
        return out

    def _in_exchange(self, merchants: set[int], worn: dict[str, float]) -> list[dict]:
        """What ``merchants`` give for a piece it has, as :meth:`_on_sale`; ``cost`` counts what the old one would bring."""
        npcs, k = sorted(merchants & self.exchange.npcs()), self.session.knowledge
        return [{"item": p.item, "price": p.adena, "cost": p.cost, "likely": p.adena, "gain": self.exchange.gain(p, worn),
                 "list": 0, "npcs": npcs, "exchange": p} for p in (self.exchange.plans() if npcs else [])
                if (item := k.item(p.item)) is not None and self.own.suits(item)]

    def far_weapon(self) -> dict | None:
        """
        The strongest weapon of the favourite kind that some merchant of the world sells for the purse, better than the one in
        hand; ``None``: none, or the bag has one that would do. :meth:`best_upgrade` sees only the shops of the town it stands in.
        """
        s, k, kind = self.session, self.session.knowledge, self.own.favourite
        key = (kind, s.char.level, s.adena // 1000, len(s.char.items), self.kept)
        if self._far_key == key:
            return self._far
        self._far_key, self._far = key, None
        worn, budget = self._worn(), s.adena - self.kept - self.saved() - max(self.cfg.reserve, 10000)
        if not kind or any(weapon_kind(row) == kind and self.own.suits(row) and self.own.strength(row, plus_of(i)) >= worn.get("weapon", 0.0)
                           for i in self.own.bag() if (row := k.item(i["item_id"])) is not None and row["type"] == "Weapon"):
            return None
        if self._far_offers is None or self._far_offers[0] != kind:
            sold = [row for row in k.buylist_rows() if len(row["npc_ids"])
                    and (item := k.item(row["item_id"])) is not None and item["type"] == "Weapon" and weapon_kind(item) == kind]
            if not sold:
                return None  # no reference now: asked again when something changes
            self._far_offers = (kind, sold)
        best: tuple[float, int, int] | None = None
        for row in self._far_offers[1]:
            item, listed = k.item(row["item_id"]), row["price"]
            price = math.ceil(TAX * (listed if not math.isnan(listed) else item["price"]))
            if 0 < price <= budget and self.own.suits(item) and self.own.gain(item, worn) > 0:
                best = max(best or (0.0, 0, 0), (self.own.strength(item), -price, int(row["item_id"])))
        if best is not None:
            rows = [row for row in self._far_offers[1] if int(row["item_id"]) == best[2]]
            merchant = self.traveller.nearest_anywhere(sorted({int(n) for row in rows for n in row["npc_ids"]}))
            if merchant is not None:
                self._far = {"item": best[2], "price": -best[1], "merchant": merchant,
                             "list": next(int(row["list_id"]) for row in rows if merchant in {int(n) for n in row["npc_ids"]})}
        return self._far

    def buy_far_weapon(self) -> bool:
        """To that merchant, wherever it stands, for the weapon; whether it is worn now."""
        want = self.far_weapon()
        if want is None or not self.traveller.go_to_npc(want["merchant"]):
            return False
        if not self.trader.buy(want["merchant"], {want["item"]: 1}, want["list"]).get(want["item"]):
            return False
        self.wear_best()
        return any(i["item_id"] == want["item"] and i.get("equipped") for i in self.own.bag())

    def upgrade(self) -> dict | None:
        """:meth:`best_upgrade`, looked up once for the same purse: its gain, the worn piece's strength, the merchant."""
        s = self.session
        key = (s.char.level, s.adena // 200, len(s.char.items), self.kept, self.saved() // 200, self.bare())
        if self._upgrade_key != key:
            self._upgrade_key, self._upgrade = key, self.best_upgrade()
        return self._upgrade

    def buy_upgrades(self) -> bool:
        """Buy and put on what is worth it, piece after piece while in the shops; whether something new is worn."""
        self.wear_best()  # what is in the bag already needs no buying
        before = self._equipped_ids()
        for _ in range(8):
            worn = self._equipped_ids()
            best = self.best_upgrade()
            if best is None or not self._buy_piece(best):
                break
            self.wear_best()
            if self._equipped_ids() == worn:
                break
        return self._equipped_ids() != before

    def _buy_piece(self, best: dict) -> bool:
        """The piece :meth:`best_upgrade` chose, of a player when one near by has it cheaper, else of the merchant or in exchange."""
        if self.of_players is not None and self.of_players(best["item"], min(best["cost"], max(best["price"], best["purse"]))):
            return True
        if best["exchange"] is not None:
            return self.exchange.do(best["exchange"], best["merchant"])
        return bool(self.trader.buy(best["merchant"], {best["item"]: 1}, best["list"]).get(best["item"]))

    def _equipped_ids(self) -> set[int]:
        return {i["object_id"] for i in self.session.char.items if i.get("equipped")}

    # ------------------------------------------------------------------
    # Shots
    # ------------------------------------------------------------------

    def _shot_item(self) -> int | None:
        return shot_of(self.session)

    def _arrow_item(self) -> int | None:
        """
        The arrows of the bow in hand; an archer's are those of its best bow, which it puts away without arrows and
        while a quest wants another one in hand.
        """
        bow = self._bow()
        return ARROWS[grade_of(bow)] if bow is not None else None

    def _bow(self) -> dict | None:
        """The bow in hand, an archer's best one."""
        mine = self.gear.favourite == "BOW"
        rows = [row for i in self.session.char.items if (i.get("equipped") or mine)
                and (row := self.session.knowledge.item(i["item_id"])) is not None and row["weapon_type"] == "BOW"
                and (i.get("equipped") or row["for_npc"] is not True and self.gear.allowed(row))]
        return max(rows, key=lambda r: _strength(r, False), default=None)

    def not_for_sale(self) -> set[int]:
        """What no merchant gets now, beside :data:`KEEP`."""
        shadows = {int(i["item_id"]) for i in self.session.char.items if is_shadow(i)}  # nobody buys one, it is no reason for a shop
        return self._skill_items() | self._own_weapons() | shadows | LENT | self._of_pets()

    def fetch_arms(self) -> None:
        """In a town anyway: the weapons it gets there for nothing, those that last first."""
        for desk in (self.guild_arms, self.arms):
            if desk is not None:
                desk.drop_by()

    def _own_weapons(self) -> set[int]:
        """
        What it takes in hand again later: the best weapon while a quest wants another one in hand, and an archer's bow
        that waits for arrows; beside a shadow weapon the one it had before.
        """
        bow = self._bow()
        return self.gear.to_wear() | self.own.to_wear() | ({int(bow["item_id"])} if bow is not None else set())

    def out_of_arrows(self) -> bool:
        """The bow has next to none left: the character would stand there, or shoot with a much worse one."""
        arrow = self._arrow_item()
        return arrow is not None and self.session.item_count(arrow) < ARROWS_OUT

    def has_merchant(self, item_id: int) -> bool:
        """Whether a merchant of the area sells it; what none has is no reason to go to a shop."""
        return self.traveller is None or self.traveller.sold_here(item_id)

    def _buy_beast_shots(self) -> None:
        """Soulshots for the servitor or pet of who fights with one: for a tenth of the spare adena."""
        s, item = self.session, servitors.BEAST_SOULSHOT
        if s.char.class_id not in servitors.CLASSES and item not in self.wanted and item not in self._of_pets() or s.item_count(item) >= BEAST_SHOTS_MIN:
            return
        price = max(int(self.session.knowledge.item_price(item) * 1.2), 1)
        count = min(BEAST_SHOTS_BUY, max(s.adena - self.cfg.reserve - self.kept, 0) // 10 // price)
        merchant = self.traveller.merchant(item) if count >= 50 else None
        if merchant is not None:
            self.trader.buy(merchant, {item: count})

    def _of_pets(self) -> set[int]:
        """What belongs to its pets (:class:`.pets.keeper.PetKeeper`)."""
        return self.pets.kept() if self.pets is not None else set()

    def _buy_for_pet(self) -> None:
        """Food, a scroll to raise it and now and then a better weapon or armour for the pet."""
        if self.pets is None:
            return
        k = self.session.knowledge
        spare = max(self.session.adena - self.cfg.reserve - self.kept, 0)
        wanted = self.pets.order(spare, lambda i: int(k.item_price(i) * TAX), lambda i: self.traveller.merchant(i) is not None)
        if wanted:
            self.stock(wanted)

    def auto_shots(self) -> None:
        """Let the server load the shots of the weapon by itself."""
        s = self.session
        for shot in {SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER, self._shot_item(), staff_shot(s)} - {None}:
            if s.item_count(shot):
                s.send(packets.build_auto_soulshot(shot, True))

    # ------------------------------------------------------------------
    # The shops
    # ------------------------------------------------------------------

    def parts_with(self) -> bool:
        """
        Whether a visit to the shops would empty the bag of anything. 2026-12-28: 49 of 111 visits changed nothing, most
        of them for a bag full of its own gear, scrolls and goods for a store.
        """
        k, plan = self.session.knowledge, self.kept_back() if self.kept_back is not None else {}
        stash = set(plan.get("stash") or ()) - self.wanted
        keep = KEEP | self.not_for_sale() | set(plan.get("hold") or ()) - stash
        for i in self.session.char.items:
            row = k.item(i["item_id"]) if not i.get("equipped") and i["item_id"] not in keep else None
            if row is not None and (i["item_id"] in stash or row.get("is_sellable") is not False and k.item_price(i["item_id"]) > 0):
                return True
        return False

    def bare(self) -> bool:
        """
        Nothing in hand and no weapon in the bag: it broke while enchanting. 2027-01-02: two sat in their stores for 17 and 22
        minutes so, with 2.7 and 5.2 million adena and the merchant round the corner.
        """
        s = self.session
        return bool(s.char.items) and weapon_of(s) is None and "weapon" not in self.own.waiting() and not any(
            (row := s.knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon" and self.own.suits(row) for i in s.char.items)

    def unarmed(self) -> bool:
        """
        The weapon of its level lies in the bag since a death took the level, and what it has in hand is a beginner's.
        2026-12-28: an adventurer of level 75 with 119 million hunted half an hour with a Dagger.
        """
        s = self.session
        if "weapon" not in self.own.waiting():
            return False
        weapon = weapon_of(s)
        return (weapon is None or not grade_of(weapon)) and self.upgrade() is not None

    def need_of_shop(self, care: float) -> float:
        """
        How much the character needs a shop, 0-1: a filling bag (when there is something in it to part with), no potions
        left, no weapon of its age, the death penalty (a tenth of the attack and more per level). ``care``: how much the
        player minds the missing potions (its conscientiousness).
        """
        s = self.session
        char = s.char
        slots = sum(1 for i in char.items if not i.get("equipped")) / (s.storage.get("inventory") or BAG_SLOTS)
        load = float(getattr(char, "cur_load", 0) or 0) / max(float(getattr(char, "max_load", 0) or 0), 1.0)
        bag = clamp((slots - 0.25) / 0.45) ** 1.5
        weight = clamp((load - 0.35) / 0.25)  # from half of the limit on a character regenerates and moves worse
        if max(bag, weight) > 0.0 and not self.parts_with():
            bag = weight = 0.0
        potions = 0.0
        if s.adena >= 500 and healing_potions(s) < self.cfg.potions_min:
            potions = 0.4 + 0.5 * care + (0.1 if char.level >= POTIONS_LEVEL else 0.0)
        shot = self._shot_item()
        shots = 0.0
        if shot and s.adena >= 5000 and shots_left(s, shot) < 100 and self.has_merchant(shot):  # without shots it hits much softer
            shots = 0.4 + 0.4 * care
        if self.pets is not None and s.adena >= 5000 and self.pets.short():
            shots = max(shots, 0.2 + 0.5 * care)
        if s.adena >= 5000 and self.out_of_arrows() and self.has_merchant(self._arrow_item()):
            shots = NEED_ARROWS
        if self.unarmed():
            shots = NEED_ARROWS
        penalty = s.char.death_penalty_buff_level
        if penalty and s.adena - self.cfg.reserve >= self._recovery_price():
            penalty = 0.45 + 0.1 * penalty
        else:
            penalty = 0.0
        return clamp(max(bag, weight, potions, shots, penalty))

    # ------------------------------------------------------------------
    # The death penalty
    # ------------------------------------------------------------------

    def _recovery(self) -> int:
        """The Scroll: Recovery for the character's level."""
        return next(scroll for level, scroll in RECOVERY if self.session.char.level <= level)

    def _recovery_price(self) -> float:
        return 0.0 if self.session.item_count(self._recovery()) else self.session.knowledge.item_price(self._recovery()) * 1.2

    @recorded("recover", lambda self: {"penalty": self.session.char.death_penalty_buff_level})
    def recover(self) -> bool:
        """Read Scrolls: Recovery until the death penalty is gone or the scrolls are."""
        s, char = self.session, self.session.char
        while char.death_penalty_buff_level and not s.world.dead:
            scroll = next(iter(s.items_of(self._recovery())), None)
            if scroll is None:
                break
            before = char.death_penalty_buff_level
            s.send(packets.build_use_item(scroll["object_id"]))
            if not s.wait_until(lambda: char.death_penalty_buff_level < before, RECOVERY_WAIT_S):
                break
            log.info("Death penalty %d -> %d", before, char.death_penalty_buff_level)
            if char.death_penalty_buff_level:
                s.idle(RECOVERY_WAIT_S - 1.0)
        return not char.death_penalty_buff_level

    def _skill_items(self) -> set[int]:
        """What the class's skills consume when learned (spellbooks) and what its quests want: kept, not sold."""
        rows = [r["items"] for r in self.session.knowledge.skill_tree(self.session.char.class_id)]
        books = {int(i["item_id"]) for items in rows if items is not None for i in items}
        books |= self.wanted | (set(ARROWS.values()) if self.gear.favourite == "BOW" else set())
        return books | servitors.SUPPLIES if self.session.char.class_id in servitors.CLASSES else books

    def stock(self, wanted: dict[int, int]) -> dict[int, int]:
        """Buy ``wanted`` (item id -> count), each from the nearest merchant that has it; what was bought."""
        at: dict[int, dict[int, int]] = {}
        for item_id, count in wanted.items():
            merchant = self.traveller.merchant(item_id)
            if merchant is None:
                log.warning("Nobody sells %s in %s", self.session.knowledge.item_name(item_id), self.traveller.here.name)
                continue
            at.setdefault(merchant, {})[item_id] = count
        bought: dict[int, int] = {}
        for merchant, order in at.items():
            bought.update(self.trader.buy(merchant, order))
        if bought:
            self.auto_shots()
        return bought

    def _potion(self, grocer: int) -> int:
        """The healing potion to buy at ``grocer``: the better one from its level on, when the purse is no matter."""
        s = self.session
        price = s.knowledge.item_price(HEALING_POTION) * TAX * self.cfg.potions_buy
        good = s.char.level >= HEALING_LEVEL and s.adena - self.cfg.reserve - self.kept >= 3 * price
        return HEALING_POTION if good and self.traveller.merchant(HEALING_POTION) == grocer else LESSER_HEALING_POTION

    def supply(self, care: float, gear: bool = True, hold: set[int] | None = None, stash: set[int] | None = None) -> bool:
        """
        Sell the loot, stow the materials, buy potions, shots, scrolls and (``gear``) a better piece of gear.
        ``hold``: items not sold to the merchant (going to a store); ``stash``: what goes to the warehouse instead of
        the materials and recipes (the market's decisions).
        """
        s, cfg, k = self.session, self.cfg, self.session.knowledge
        self.wear_best()  # rewards and drops first, so the better pieces are not sold
        grocer = self.traveller.merchant(LESSER_HEALING_POTION)
        if grocer is None:
            log.warning("No grocer in %s", self.traveller.here.name)
            return False
        if stash is None:
            stash = {i["item_id"] for i in s.char.items if (row := k.item(i["item_id"])) is not None
                     and row["etcitem_type"] in ("MATERIAL", "RECIPE")} if gear else set()
        stash = stash - self.wanted
        if stash:  # crafting materials and recipes are kept, as a player would, not sold (but when short of adena)
            for _ in range(2):  # the nearest may be a freightman: then the next one
                warehouse = self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse)
                if warehouse is None or self.trader.deposit(warehouse, stash) or warehouse not in self.trader.no_warehouse:
                    break
        self.trader.sell(grocer, KEEP | stash | (hold or set()) | self.not_for_sale())
        wanted = {}
        if healing_potions(s) < cfg.potions_min:
            wanted[self._potion(grocer)] = cfg.potions_buy
        penalty = s.char.death_penalty_buff_level - s.item_count(self._recovery())
        if penalty > 0:
            wanted[self._recovery()] = penalty
        # who goes for its second class goes alone
        for shot in {self._shot_item(), staff_shot(s) if cfg.second_class else None} - {None}:
            if shots_left(s, shot) >= 100 or not self.has_merchant(shot):
                continue
            # at most a third of the spare adena: books, gear and the teleport need the rest
            price = max(int(k.item_price(shot) * 1.2), 1)  # with the tax
            count = min(cfg.shots_buy, max(s.adena - cfg.reserve - self.kept, 0) // 3 // price)
            if count >= 50:
                wanted[shot] = count
        arrow = self._arrow_item()
        if arrow and s.item_count(arrow) < ARROWS_MIN:
            count = min(ARROWS_BUY, max(s.adena - cfg.reserve - self.kept, 0) // 3 // max(int(k.item_price(arrow) * 1.2), 1))
            seller = self.traveller.merchant(arrow) if count >= 50 else None
            if seller is not None:
                self.trader.buy(seller, {arrow: count})
                self.wear_best()  # the bow comes back into the hand
        self.fetch_arms()
        # and the scrolls its windows lack: it hands them over (``l2_agent.escort``)
        extra = self.scrolls_for_windows() if self.scrolls_for_windows is not None else 0
        if s.char.level >= ESCAPE_LEVEL and s.adena > 5000 + 500 * extra and s.item_count(SCROLL_OF_ESCAPE) < 2 + extra:
            wanted[SCROLL_OF_ESCAPE] = 3 + extra
        if wanted:
            self.trader.buy(grocer, wanted)
        if s.char.death_penalty_buff_level and s.item_count(self._recovery()):
            self.recover()
        self._buy_beast_shots()
        self._buy_for_pet()
        best = self.best_upgrade() if gear else None
        if best is not None and self._buy_piece(best):
            self.wear_best()
        self.auto_shots()
        no_potions = healing_potions(s) < cfg.potions_min and s.adena >= 500
        return not no_potions and self.need_of_shop(care) <= MUST_SHOP
