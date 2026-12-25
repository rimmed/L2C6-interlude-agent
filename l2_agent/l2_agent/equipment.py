"""
What the character carries: which weapon and armor it wears, what it buys next, the shots and potions for the hunt,
what goes to the merchant and what to the warehouse.
"""

from __future__ import annotations

import logging
import math

from l2_actor.executor import BUFF_POTIONS, HEALING_POTION_IDS
from l2_client import packets

from . import buffsets
from .config import CharacterConfig
from .journal import recorded
from .persona import clamp
from .regions import RECOMMENDATIONS, is_mage
from .session import Session
from .trade import TAX, Trader
from .travel import SCROLL_OF_ESCAPE, Traveller

log = logging.getLogger(__name__)

BLUE_GEM = 6353
LESSER_HEALING_POTION = 1060
SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER = 5789, 5790
#: shots by the grade of the weapon ("": none); every grocer that has shots sells all grades
SOULSHOTS = {"": 1835, "D": 1463, "C": 1464, "B": 1465, "A": 1466, "S": 1467}
SPIRITSHOTS = {"": 2509, "D": 2510, "C": 2511, "B": 2512, "A": 2513, "S": 2514}
BLESSED_SPIRITSHOTS = {"": 3947, "D": 3948, "C": 3949, "B": 3950, "A": 3951, "S": 3952}
#: scrolls that take one level of the death penalty away: up to which level of the character, the scroll
RECOVERY = ((19, 8594), (39, 8595), (51, 8596), (60, 8597), (75, 8598), (85, 8599))
#: seconds between two of them (their reuse is 10), and how long the effect may take
RECOVERY_WAIT_S = 12.0

#: items the character never sells
KEEP = {57, BLUE_GEM, *RECOMMENDATIONS, LESSER_HEALING_POTION, SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER,
        *SOULSHOTS.values(), *SPIRITSHOTS.values(), *BLESSED_SPIRITSHOTS.values(), 5588, SCROLL_OF_ESCAPE, *(scroll for _, scroll in RECOVERY),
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
#: the need for a shop (0-1) above which a hunt is broken off for it
MUST_SHOP = 0.6
#: a better weapon up to this many times the purse is worth saving for; meanwhile a piece of armor may cost this share
SAVE_FOR, SAVING_SHARE = 3.0, 0.1
#: one-handed weapon types a fighter of the starting classes uses (no bow without arrows, no two-handed)
FIGHTER_WEAPONS = {"SWORD", "BLUNT"}
#: who learnt it fights with a dagger when it has one
DAGGER_MASTERY = 209
#: who learnt a mastery fights with its weapon when it has one
OWN_WEAPON = {DAGGER_MASTERY: "DAGGER", 210: "DUALFIST"}
#: who learnt a light armor mastery and no heavy one takes heavy armor for none (its evasion and speed go)
LIGHT_MASTERY, HEAVY_MASTERY = {227, 233}, {231, 232}
#: who learnt it buys a shield; one in the bag any fighter wears beside a one-handed weapon
SHIELD_MASTERY = 153
_SLOTS = {"rhand": "weapon", "lrhand": "weapon", "rear;lear": "ear", "rfinger;lfinger": "finger", "onepiece": "chest"}
#: slots with a place for two pieces
PAIRS = ("ear", "finger")


def shot_of(session) -> int | None:
    """The shot the weapon in hand takes (``None``: no weapon, or the bag is not known)."""
    items, knowledge = getattr(session.char, "items", None) or [], getattr(session, "knowledge", None)
    weapon = next((row for i in items if i.get("equipped") and knowledge is not None
                   and (row := knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon"), None)
    if weapon is None:
        return None
    grade = weapon["crystal_type"]
    return (SPIRITSHOTS if is_mage(session.char.class_id) else SOULSHOTS).get(grade if isinstance(grade, str) else "")


def shots_left(session, shot: int | None) -> int:
    """
    How many of ``shot`` are in the bag, with what does as well: the beginner's in a weapon without a grade, the
    blessed ones of the same grade for spiritshots.
    """
    grade = next((g for g, i in SPIRITSHOTS.items() if i == shot), None)
    beginner = {SOULSHOTS[""]: SOULSHOT_BEGINNER, SPIRITSHOTS[""]: SPIRITSHOT_BEGINNER}.get(shot)
    return sum(session.item_count(i) for i in (shot, beginner, BLESSED_SPIRITSHOTS.get(grade)) if i is not None)


def shots_in_bag(session) -> int:
    """How many shots the weapon in hand can use; without a weapon: all of its kind."""
    shot = shot_of(session)
    if shot is not None:
        return shots_left(session, shot)
    mage = is_mage(getattr(session.char, "class_id", 0))
    kinds = (*SPIRITSHOTS.values(), *BLESSED_SPIRITSHOTS.values()) if mage else SOULSHOTS.values()
    return sum(session.item_count(i) for i in kinds)


class Equipment:
    """Wears, buys and sells the character's things."""

    def __init__(self, session: Session, traveller: Traveller, trader: Trader, cfg: CharacterConfig):
        self.session = session
        self.traveller = traveller
        self.trader = trader
        self.cfg = cfg
        #: a weapon a quest wants in hand whatever else is better, 0: none
        self._held = 0
        #: adena the shops must leave: the fare of the next journey
        self.kept = 0
        #: Scrolls of Escape its windows lack (``Escort.scrolls_wanted``), bought with its own
        self.scrolls_for_windows = None
        self._upgrade_key: tuple | None = None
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
        worn = self._worn(mage)
        best: dict[str, tuple[float, dict]] = {}
        for item in s.char.items:
            row = k.item(item["item_id"]) if not item.get("equipped") else None
            if row is None or not self._suits(row, mage):
                continue
            slot, strength = _slot(row), _strength(row, mage)
            if strength > worn.get(slot, 0.0) and strength > best.get(slot, (0.0, None))[0]:
                best[slot] = (strength, item)
        for slot, (_, item) in best.items():
            if slot in PAIRS:  # the server would swap always the same one of the two: make room for it
                worn_here = [i for i in s.char.items if i.get("equipped") and (row := k.item(i["item_id"])) is not None
                             and _slot(row) == slot]
                if len(worn_here) >= 2:
                    self._take_off(min(worn_here, key=lambda i: _strength(k.item(i["item_id"]), mage)))
            self.wear(item, slot)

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

            s.idle(0.4)  # right after a purchase the server sends the whole bag once more, as it was before this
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

    def _suits(self, item, mage: bool) -> bool:
        """:func:`_fits`, and the weapon of who knows dances is a pair of dual swords only."""
        dances = any(sk.get("id") in buffsets.DANCES for sk in self.session.char.skills)  # none without dual swords
        if dances and item["type"] == "Weapon":
            return item["weapon_type"] == "DUAL" and item["for_npc"] is not True
        learnt, bag = {sk.get("id") for sk in self.session.char.skills}, self.session.char.items
        if item["type"] == "Weapon":
            # a rogue put its dagger away for a Squire's Sword, a monk its fists (and offered them for sale); without
            # such a weapon in the bag any other is better than none
            own = [kind for skill, kind in OWN_WEAPON.items() if skill in learnt]
            if own and any((row := self.session.knowledge.item(i["item_id"])) is not None and row["weapon_type"] in own
                           for i in bag):
                return item["weapon_type"] in own and item["for_npc"] is not True
        if item["armor_type"] == "HEAVY" and learnt & LIGHT_MASTERY and not learnt & HEAVY_MASTERY:
            return False  # a rogue put a Bronze Breastplate on and its Puma Skin Shirt up for sale
        if item["bodypart"] == "lhand":  # it would take a weapon of two hands off
            hands = [row["bodypart"] for i in bag if i.get("equipped")
                     and (row := self.session.knowledge.item(i["item_id"])) is not None and row["type"] == "Weapon"]
            if mage or dances or "lrhand" in hands or SHIELD_MASTERY not in learnt \
                    and not any(i["item_id"] == item["item_id"] for i in bag):
                return False
        return _fits(item, mage)

    def _worn(self, mage: bool) -> dict[str, float]:
        """The strength worn in each slot; of two earrings or rings the weaker one, 0 while a place is free."""
        k = self.session.knowledge
        worn: dict[str, list[float]] = {}
        for i in self.session.char.items:
            # A worn piece the agent would not choose (a bow without arrows) counts as an empty slot.
            row = k.item(i["item_id"]) if i.get("equipped") else None
            if row is not None and self._suits(row, mage):
                worn.setdefault(_slot(row), []).append(_strength(row, mage))
                if row["bodypart"] == "onepiece":  # covers the legs too: gaiters would take it off
                    worn.setdefault("legs", []).append(_strength(row, mage))
        return {slot: 0.0 if slot in PAIRS and len(all_) < 2 else min(all_) for slot, all_ in worn.items()}

    def best_upgrade(self) -> dict | None:
        """The no-grade piece on sale here that adds most strength per adena over the worn one."""
        s, k = self.session, self.session.knowledge
        mage = is_mage(s.char.class_id)
        merchants = {int(n["npc_id"]) for n in k.npcs_in(self.traveller.town, ("Merchant",))}
        offer = [row for row in (k.buylist_rows(npc_ids=sorted(merchants)) if merchants else [])
                 if (item := k.item(row["item_id"])) is not None and item["crystal_type"] is None
                 and item["type"] in ("Weapon", "Armor") and self._suits(item, mage)]
        # from the travelling age on some adena stays for the gatekeepers
        budget = s.adena - self.kept - (self.cfg.reserve if s.char.level < 14 else max(self.cfg.reserve, 10000))
        worn = self._worn(mage)
        armor = sum(v for slot, v in worn.items() if slot != "weapon")
        best = None
        # a player far behind with the weapon saves for one: only cheap pieces of armor until then
        dream = 0.0
        for row in offer:
            item = k.item(row["item_id"])
            if _slot(item) == "weapon" and _fits(item, mage) and _strength(item, mage) > 1.5 * worn.get("weapon", 0.0) \
                    and budget < TAX * float(item["price"]) <= SAVE_FOR * s.adena:
                dream = max(dream, float(item["price"]))
        for row in offer:
            item = k.item(row["item_id"])
            if not _fits(item, mage):
                continue
            sellers = [int(n) for n in row["npc_ids"] if int(n) in merchants]
            listed = row["price"] if not math.isnan(row["price"]) else item["price"]
            price = max(self.trader.price(n, listed) for n in sellers)
            strength = worn.get(_slot(item), 0.0)
            gain = _strength(item, mage) - strength
            # how much more damage it deals or stops; a dearer piece saves buying the next one soon
            better = 1.5 * math.log(1.0 + gain / max(strength, 6.0)) if _slot(item) == "weapon" \
                else math.log(1.0 + gain / (60.0 + armor))
            worth = better / math.sqrt(max(price, 1))
            if 0 < price <= (budget * SAVING_SHARE if dream and _slot(item) != "weapon" else budget) and gain > 0 and (best is None or worth > best["worth"]):
                best = {"worth": worth, "item": int(row["item_id"]), "price": price, "gain": gain, "worn": strength,
                        "list": int(row["list_id"]), "npcs": sellers}
        if best is not None:
            best["merchant"] = self.traveller.nearest(best["npcs"])
        return best

    def upgrade(self) -> dict | None:
        """:meth:`best_upgrade`, looked up once for the same purse: its gain, the worn piece's strength, the merchant."""
        s = self.session
        key = (s.char.level, s.adena // 200, len(s.char.items), self.kept)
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
            if best is None or not self.trader.buy(best["merchant"], {best["item"]: 1}, best["list"]).get(best["item"]):
                break
            self.wear_best()
            if self._equipped_ids() == worn:
                break
        return self._equipped_ids() != before

    def _equipped_ids(self) -> set[int]:
        return {i["object_id"] for i in self.session.char.items if i.get("equipped")}

    # ------------------------------------------------------------------
    # Shots
    # ------------------------------------------------------------------

    def _shot_item(self) -> int | None:
        return shot_of(self.session)

    def auto_shots(self) -> None:
        """Let the server load the shots of the weapon by itself."""
        s = self.session
        for shot in {SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER, self._shot_item()} - {None}:
            if s.item_count(shot):
                s.send(packets.build_auto_soulshot(shot, True))

    # ------------------------------------------------------------------
    # The shops
    # ------------------------------------------------------------------

    def need_of_shop(self, care: float) -> float:
        """
        How much the character needs a shop, 0-1: a filling bag, no potions left, the death penalty (a tenth of the
        attack and more per level). ``care``: how much the player minds the missing potions (its conscientiousness).
        """
        s = self.session
        char = s.char
        slots = sum(1 for i in char.items if not i.get("equipped")) / (s.storage.get("inventory") or BAG_SLOTS)
        load = float(getattr(char, "cur_load", 0) or 0) / max(float(getattr(char, "max_load", 0) or 0), 1.0)
        bag = clamp((slots - 0.25) / 0.45) ** 1.5
        weight = clamp((load - 0.35) / 0.25)  # from half of the limit on a character regenerates and moves worse
        potions = 0.0
        if s.adena >= 500 and s.item_count(LESSER_HEALING_POTION) < self.cfg.potions_min:
            potions = 0.4 + 0.5 * care + (0.1 if char.level >= POTIONS_LEVEL else 0.0)
        shot = self._shot_item()
        shots = 0.0
        if shot and s.adena >= 5000 and shots_left(s, shot) < 100:  # a fighter without shots hits much softer
            shots = 0.4 + 0.4 * care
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
        """What the class's skills consume when learned (spellbooks): kept, not sold."""
        rows = [r["items"] for r in self.session.knowledge.skill_tree(self.session.char.class_id)]
        return {int(i["item_id"]) for items in rows if items is not None for i in items}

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
        if stash:  # crafting materials and recipes are kept, as a player would, not sold (but when short of adena)
            for _ in range(2):  # the nearest may be a freightman: then the next one
                warehouse = self.traveller.nearest_type("Warehouse", exclude=self.trader.no_warehouse)
                if warehouse is None or self.trader.deposit(warehouse, stash) or warehouse not in self.trader.no_warehouse:
                    break
        self.trader.sell(grocer, KEEP | stash | (hold or set()) | self._skill_items())
        wanted = {}
        if s.item_count(LESSER_HEALING_POTION) < cfg.potions_min:
            wanted[LESSER_HEALING_POTION] = cfg.potions_buy
        penalty = s.char.death_penalty_buff_level - s.item_count(self._recovery())
        if penalty > 0:
            wanted[self._recovery()] = penalty
        shot = self._shot_item()
        if shot and shots_left(s, shot) < 100:
            # at most a third of the spare adena: books, gear and the teleport need the rest
            price = max(int(k.item_price(shot) * 1.2), 1)  # with the tax
            count = min(cfg.shots_buy, max(s.adena - cfg.reserve - self.kept, 0) // 3 // price)
            if count >= 50:
                wanted[shot] = count
        # and the scrolls its windows lack: it hands them over (``l2_agent.escort``)
        extra = self.scrolls_for_windows() if self.scrolls_for_windows is not None else 0
        if s.char.level >= ESCAPE_LEVEL and s.adena > 5000 + 500 * extra and s.item_count(SCROLL_OF_ESCAPE) < 2 + extra:
            wanted[SCROLL_OF_ESCAPE] = 3 + extra
        if wanted:
            self.trader.buy(grocer, wanted)
        if s.char.death_penalty_buff_level and s.item_count(self._recovery()):
            self.recover()
        best = self.best_upgrade() if gear else None
        if best is not None and self.trader.buy(best["merchant"], {best["item"]: 1}, best["list"]).get(best["item"]):
            self.wear_best()
        self.auto_shots()
        no_potions = s.item_count(LESSER_HEALING_POTION) < cfg.potions_min and s.adena >= 500
        return not no_potions and self.need_of_shop(care) <= MUST_SHOP


def _slot(item) -> str:
    return _SLOTS.get(item["bodypart"], item["bodypart"])


def _fits(item, mage: bool) -> bool:
    """Whether the agent would wear ``item``: armor of the body slots, its archetype's weapons."""
    if item["for_npc"] is True:
        return False  # a pet's
    if item["type"] == "Weapon":
        if mage:
            return bool(item["is_magic_weapon"])
        return item["weapon_type"] in FIGHTER_WEAPONS and item["bodypart"] == "rhand"
    if mage and item["armor_type"] in ("LIGHT", "HEAVY"):
        return False  # only a robe goes with the mystics' armor mastery
    return item["type"] == "Armor" and item["bodypart"] not in ("hair", "hairall", "underwear", "back", "alldress")


def _strength(item, mage: bool) -> float:
    stats = item["stats"] if isinstance(item["stats"], dict) else {}
    if item["type"] == "Weapon":
        return float(stats.get("mAtk" if mage else "pAtk", 0.0) or 0.0)
    if item["bodypart"] == "lhand" and item["price"] == item["price"]:
        return float(item["price"] or 0.0) / 2000.0  # the knowledge has no shield defence: the dearer the better
    return float((stats.get("pDef", 0.0) or 0.0) + (stats.get("mDef", 0.0) or 0.0))
