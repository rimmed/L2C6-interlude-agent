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
#: Scroll: Enchant Armor of the grades D, C, B, A (the Merchant of Mammon's list) and the levels of the grades
ENCHANT_ARMOR = {"D": 956, "C": 952, "B": 948, "A": 730}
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
        #: place -> when it was found empty
        self.empty: dict[Point, float] = {}
        session.listeners.append(self._on_packet)

    def _on_packet(self, body: bytes, now: float) -> None:
        if body[0] != G.CREATURE_SAY:
            return
        said = packets.parse_chat(body)
        m = re.search(r"The (Merchant|Blacksmith) of Mammon has spawned near (.+?)!", said.get("text", "")) if said else None
        if not m:
            return
        npc_id = MAMMON_MERCHANT if m.group(1) == "Merchant" else MAMMON_BLACKSMITH
        town = m.group(2).lower()
        where = next((xy for name, xy in TOWNS.items() if name in town), None)
        if where is None:
            return
        spot = min(MAMMON_SPOTS[npc_id], key=lambda p: math.hypot(p.x - where[0], p.y - where[1]))
        self.seen[npc_id] = (spot, now)
        self.journal.write("mammon_heard", npc=npc_id, town=m.group(2), spot=[spot.x, spot.y, spot.z])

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
        if known and now - known[1] < FRESH_S:
            spots = [known[0], *[p for p in spots if p != known[0]]]
        return spots

    def visible(self, npc_id: int) -> Npc | None:
        return self.session.find_npc(npc_id)

    def find(self, npc_id: int, places: int = 3) -> Npc | None:
        """Go and look for ``npc_id`` at up to ``places`` of its places; the NPC once it is in sight."""
        s = self.session
        for spot in self.places(npc_id)[:places]:
            npc = self.visible(npc_id)
            if npc is not None:
                break
            d = self.dungeon_of(spot)
            if self.dungeons.inside() is not d:
                if self.dungeons.inside() is not None or self.dungeons.in_hall() not in (None, d):
                    self.dungeons.leave()
                if not self.dungeons.enter(d):
                    continue
            self.traveller.walk(spot, arrive=LOOK_RANGE / 2, timeout=240,
                                interrupt=lambda: self.visible(npc_id) is not None)
            s.wait_until(lambda: self.visible(npc_id) is not None, 3.0)
            if self.visible(npc_id) is None:
                self.empty[spot] = time.time()
                self.journal.write("mammon_not_there", npc=npc_id, dungeon=d.name)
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

    def wanted(self) -> list[int]:
        """What the Merchant has that the character wants and can pay: an armor enchant of its grade."""
        s = self.session
        g = grade(s.char.level)
        item = ENCHANT_ARMOR.get(g) if g else None
        if item is None:
            return []
        return [item] if s.item_count(ANCIENT_ADENA) > 0 and s.item_count(BLANK_SCROLL) > 0 else []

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
