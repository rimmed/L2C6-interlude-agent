"""
The Merchant and the Blacksmith of Mammon: where they are and what to buy from them.

They stand in a necropolis (the Merchant) or a catacomb (the Blacksmith) in the seal validation period, if the side
that won holds Avarice / Gnosis, and move to another of their places every hour (``random_spawn``,
``AutoSpawnHandler``). A player knows the places, hears where they turned up (the server's announcement "The ... has
spawned near <town>!", when it is switched on) and otherwise looks one place after the other.
"""

from __future__ import annotations

import logging
import math
import re
import time

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from ..enchant.mammon import MammonWish
from ..knowledge import Point
from ..session import Npc
from ..trade import Trader
from ..travel import Traveller
from .catalog import (
    ANCIENT_ADENA,
    BLANK_SCROLL,
    MAMMON_BLACKSMITH,
    MAMMON_MERCHANT,
    MAMMON_SPOTS,
    Dungeon,
    SignsCatalog,
)
from .dungeon import Dungeons
from .journal import SignsLog

log = logging.getLogger(__name__)

#: they move every hour: what was seen or heard is good for this long
FRESH_S = 3600.0
#: a place looked at and found empty is not looked at again for this long
EMPTY_S = 1800.0
#: within this of a place the NPC is in sight if it stands there
LOOK_RANGE = 600.0
#: the towns the announcement names, roughly where they are
TOWNS = {"gludin": (-80800, 150000), "gludio": (-12700, 122800), "dion": (15600, 143000), "giran": (83000, 148000),
         "heine": (111300, 219000), "oren": (82700, 53000), "aden": (147400, 25800), "goddard": (147700, -55500),
         "rune": (43800, -48000), "schuttgart": (87000, -143000), "hunters": (117000, 76800),
         "floran": (17000, 170000), "talking island": (-84000, 243000)}
#: the chats a player hears others tell where Mammon is
HEARD_CHATS = (packets.CHAT_ALL, packets.CHAT_SHOUT, packets.CHAT_WHISPER, packets.CHAT_PARTY, packets.CHAT_CLAN,
               packets.CHAT_TRADE, packets.CHAT_ALLIANCE)
#: a line about the Mammon NPCs (English, Ukrainian, Russian, the usual short forms), about the Blacksmith, about one gone
MAMMON_TALK = re.compile(r"mammon|mamon|мамм?он|\bmerch|blacksmith|\bsmith|\bbs\b|торговц?[аея]? мам|коваль|кузн")
BLACKSMITH_TALK = re.compile(r"blacksmith|\bsmith|\bbs\b|коваль|кузн")
GONE_TALK = re.compile(r"\bgone\b|\bnot there\b|\bno more\b|нема|нет его|уже не|пусто|ушел|пішов|зник")
#: the necropolises and catacombs as players name them -> the dungeon (``SignsCatalog.dungeons``' names)
DUNGEON_TALK = (
    (r"sacrific|жертв", "NecropolisOfSacrifice"), (r"pilgrim|паломн", "NecropolisOfThePilgrims"),
    (r"worship|поклон", "NecropolisOfWorship"), (r"patriot|патріот|патриот", "NecropolisOfThePatriots"),
    (r"devotion|відданн|преданн", "NecropolisOfDevotion"), (r"martyr|мучен", "NecropolisOfMartyrdom"),
    (r"saints|святих|святых", "NecropolisOfTheSaints"), (r"disciple|учн|учени", "NecropolisOfTheDisciples"),
    (r"heretic|єретик|еретик", "CatacombOfTheHeretic"), (r"branded|клейм|таврован", "CatacombOfTheBranded"),
    (r"apostate|відступ|отступ|апостат", "CatacombOfTheApostate"), (r"witch|відь?о?м|ведьм", "CatacombOfTheWitch"),
    (r"dark omen|omens|темн.{0,6} знам|прикмет", "CatacombOfDarkOmens"),
    (r"forbidden|заборон|запрет", "CatacombOfTheForbiddenPath"),
)
#: Scroll: Enchant Armor of the grades D, C, B, A (the Merchant of Mammon's list) and the levels of the grades
ENCHANT_ARMOR = {"D": 956, "C": 952, "B": 948, "A": 730}
#: what the Merchant asks for an armor enchant (multisell 311132501): Ancient Adena, Blank Scrolls
ENCHANT_PRICE = {956: (6000, 12), 952: (15000, 30), 948: (80000, 160), 730: (240000, 480)}
GRADE_FROM = (("A", 61), ("B", 52), ("C", 40), ("D", 20))
MERCHANT_LINK = r"multisell 311132501"
#: the Blacksmith's lists of weapon upgrades: A-grade (its first page links them)
BLACKSMITH_PAGE = r"mammblack_2a"


def grade(level: int) -> str | None:
    return next((g for g, lv in GRADE_FROM if level >= lv), None)


class MammonSeeker:
    """Finds the Mammon NPCs for one character."""

    def __init__(self, session, traveller: Traveller, dungeons: Dungeons, catalog: SignsCatalog, journal: SignsLog):
        self.session = session
        self.traveller = traveller
        self.dungeons = dungeons
        self.catalog = catalog
        self.journal = journal
        #: npc id -> (place, when) it was seen or heard of
        self.seen: dict[int, tuple[Point, float]] = {}
        #: place -> when it was found empty (the journal keeps it over a new login)
        self.empty: dict[Point, float] = {}
        for e in journal.read(time.time() - EMPTY_S):
            if e.get("kind") == "mammon_not_there" and e.get("spot") and time.time() - e["time"] < EMPTY_S:
                self.empty[Point(*e["spot"])] = e["time"]
        session.listeners.append(self._on_packet)

    def _on_packet(self, body: bytes, now: float) -> None:
        if body[0] != G.CREATURE_SAY:
            return
        said = packets.parse_chat(body)
        if not said or said.get("object_id") == getattr(self.session.char, "object_id", None):
            return
        text = said.get("text", "")
        m = re.search(r"The (Merchant|Blacksmith) of Mammon has spawned near (.+?)!", text)
        if m:  # the server's announcement (AnnounceMammonSpawn)
            npc_id = MAMMON_MERCHANT if m.group(1) == "Merchant" else MAMMON_BLACKSMITH
            self._heard(npc_id, self._town_spot(npc_id, m.group(2)), now, "server", m.group(2), gone=False)
        elif said.get("chat_type") in HEARD_CHATS:
            self.hear(text, said.get("name", ""), now)

    def hear(self, text: str, who: str = "", now: float | None = None) -> tuple[int, Point, bool] | None:
        """
        A player's line in the chat about a Mammon NPC: which one, at which of its places, and whether it says the
        NPC is gone from there; ``None`` when the line names no NPC or no place.
        """
        low = text.lower()
        if not MAMMON_TALK.search(low):
            return None
        npc_id = MAMMON_BLACKSMITH if BLACKSMITH_TALK.search(low) else MAMMON_MERCHANT
        spot = self._dungeon_spot(npc_id, low) or self._town_spot(npc_id, low)
        if spot is None:
            return None
        gone = bool(GONE_TALK.search(low))
        self._heard(npc_id, spot, now or time.time(), who or "chat", text[:80], gone)
        return npc_id, spot, gone

    def _heard(self, npc_id: int, spot: Point | None, now: float, who: str, text: str, gone: bool) -> None:
        if spot is None:
            return
        if gone:
            self.empty[spot] = now
            if npc_id in self.seen and self.seen[npc_id][0] == spot:
                del self.seen[npc_id]
        else:
            self.seen[npc_id] = (spot, now)
            self.empty.pop(spot, None)
        self.journal.write("mammon_heard", npc=npc_id, who=who, text=text, gone=gone, spot=[spot.x, spot.y, spot.z])

    def _dungeon_spot(self, npc_id: int, low: str) -> Point | None:
        name = next((n for pattern, n in DUNGEON_TALK if re.search(pattern, low)), None)
        d = next((d for d in self.catalog.dungeons if d.name == name), None)
        if d is None:
            return None
        return min(MAMMON_SPOTS[npc_id], key=lambda p: math.hypot(p.x - d.inside.x, p.y - d.inside.y))

    def _town_spot(self, npc_id: int, low: str) -> Point | None:
        where = next((xy for name, xy in TOWNS.items() if re.search(rf"\b{name}", low.lower())), None)
        if where is None:
            return None
        return min(MAMMON_SPOTS[npc_id], key=lambda p: math.hypot(p.x - where[0], p.y - where[1]))

    def tell(self, npc_id: int, rng) -> str:
        """Say in the trade chat where the NPC stands, as players do; the line said."""
        d = self.dungeons.inside()
        if d is None:
            return ""
        who = rng.choice(("merch", "mammon merchant", "мамон", "merchant of mammon")) if npc_id == MAMMON_MERCHANT \
            else rng.choice(("blacksmith", "bs mammon", "коваль мамона", "smith of mammon"))
        line = rng.choice(("{who} in {place}", "{who} - {place}", "{place} {who}", "{who} at {place} now")).format(
            who=who, place=d.title.replace("Of The ", "of ").replace("Of ", "of "))
        line = line.lower() if rng.random() < 0.5 else line
        self.session.send(packets.build_say2(line, packets.CHAT_TRADE))
        self.journal.write("mammon_told", npc=npc_id, dungeon=d.name, text=line)
        return line

    def dungeon_of(self, spot: Point) -> Dungeon:
        return min(self.catalog.dungeons, key=lambda d: math.hypot(d.inside.x - spot.x, d.inside.y - spot.y))

    def places(self, npc_id: int) -> list[Point]:
        """Where to look, in order: where it was seen or heard of lately, then the open places nearest first."""
        now = time.time()
        x, y, _ = self.session.position
        here = self.dungeons.inside()
        spots = [p for p in MAMMON_SPOTS[npc_id] if now - self.empty.get(p, 0.0) > EMPTY_S]
        spots = [p for p in spots if self.dungeons.cycle.opens(self.dungeon_of(p).kind) is not False]
        # the dungeon the character is in first (no dive), then by the way to the pool
        spots.sort(key=lambda p: (self.dungeon_of(p) is not here,
                                  math.hypot(self.dungeon_of(p).pool.x - x, self.dungeon_of(p).pool.y - y)))
        known = self.seen.get(npc_id)
        if known and now - known[1] < FRESH_S and now - self.empty.get(known[0], 0.0) > EMPTY_S:
            spots = [known[0], *[p for p in spots if p != known[0]]]
        return spots

    def fresh(self, npc_id: int) -> bool:
        """It was seen or heard of within the hour."""
        known = self.seen.get(npc_id)
        return known is not None and time.time() - known[1] < FRESH_S

    def visible(self, npc_id: int) -> Npc | None:
        return self.session.find_npc(npc_id)

    def find(self, npc_id: int, places: int = 3) -> Npc | None:
        """Go and look for ``npc_id`` at up to ``places`` of its places; the NPC once it is in sight."""
        s = self.session
        for _ in range(places):
            npc = self.visible(npc_id)
            if npc is not None or s.world.dead:
                break
            left = self.places(npc_id)  # from where the character is now: the nearest place not looked at
            if not left:
                break
            spot = left[0]
            d = self.dungeon_of(spot)
            if self.dungeons.inside() is not d:
                if self.dungeons.inside() is not None or self.dungeons.in_hall() not in (None, d):
                    self.dungeons.leave()
                if not self.dungeons.enter(d):
                    log.info("Looking for %s in %s: %s", s.knowledge.npc_name(npc_id), d.title, self.dungeons.refusal)
                    self.empty[spot] = time.time()  # no way in now: the other places first
                    continue
            self.traveller.walk(spot, arrive=LOOK_RANGE / 2, timeout=240,
                                interrupt=lambda: self.visible(npc_id) is not None)
            s.wait_until(lambda: self.visible(npc_id) is not None, 3.0)
            if self.visible(npc_id) is None:
                self.empty[spot] = time.time()
                self.journal.write("mammon_not_there", npc=npc_id, dungeon=d.name, spot=[spot.x, spot.y, spot.z])
        npc = self.visible(npc_id)
        if npc is not None:
            here = Point(npc.x, npc.y, npc.z)
            self.seen[npc_id] = (here, time.time())
            self.journal.write("mammon_found", npc=npc_id, at=[npc.x, npc.y, npc.z],
                               dungeon=getattr(self.dungeons.inside(), "name", None))
        return npc


class MammonShop:
    """What a character buys from the Mammon NPCs, paid in Ancient Adena."""

    def __init__(self, session, trader: Trader, talker, journal: SignsLog):
        self.session = session
        self.trader = trader
        self.talker = talker
        self.journal = journal
        #: which enchant scrolls are worth their price to a character that enchants (``None``: the armor scroll of its grade)
        self.wish: MammonWish | None = None

    def wanted(self) -> list[int]:
        """What the Merchant has that the character wants and can pay: an enchant scroll."""
        s = self.session
        if self.wish is not None:
            return self.wish.buys()
        g = grade(s.char.level)
        item = ENCHANT_ARMOR.get(g) if g else None
        if item is None:
            return []
        aa, blank = ENCHANT_PRICE[item]
        return [item] if s.item_count(ANCIENT_ADENA) >= aa and s.item_count(BLANK_SCROLL) >= blank else []

    def buy_all(self, most: int = 12) -> int:
        """Buy what is wanted, the best first, until the purse or the wish is empty; how many scrolls."""
        bought = 0
        while bought < most and (wanted := self.wanted()) and self.buy(wanted[0]):
            bought += 1
            if self.wish is None:
                break
        return bought

    def buy(self, item_id: int) -> bool:
        """Buy ``item_id`` from the Merchant of Mammon (who must be in sight)."""
        s = self.session
        aa = s.item_count(ANCIENT_ADENA)
        ok = self.trader.exchange(MAMMON_MERCHANT, item_id, link=MERCHANT_LINK)
        self.journal.write("mammon_bought" if ok else "mammon_not_bought", item=item_id,
                           ancient_adena=aa - s.item_count(ANCIENT_ADENA))
        return ok

    def browse_blacksmith(self) -> int:
        """Open the Blacksmith's list of A-grade weapon upgrades; how many offers it shows."""
        s, t = self.session, self.talker
        dialog = self.trader.traveller.visit(MAMMON_BLACKSMITH)
        page = t.follow(t.choose(dialog, BLACKSMITH_PAGE)) if t.choose(dialog, BLACKSMITH_PAGE) else None
        link = t.choose(page, r"_multisell \d+")
        if link is None:
            return 0
        asked = time.time()
        t.follow(link, expect=lambda: (s.multisell or {}).get("received", 0) >= asked)
        offers = len((s.multisell or {}).get("entries", [])) if (s.multisell or {}).get("received", 0) >= asked else 0
        self.journal.write("blacksmith_browsed", offers=offers)
        return offers
