"""
The small errands of a new character: the tutorial's windows and letters, the newbie buffs, the spellbooks the trainer
will ask for.

The newbie tutorial (quest 255) talks to the client with its own packets. The character goes through it as briefly as a
player who knows the game: it leaves each window by its "Exit" link, clicks the question marks it is shown and reports
the client events it is asked for at once (the tutorial waits for them, e.g. "the player moved").
"""

from __future__ import annotations

import logging
import time

from l2_client import packets
from l2_client.packets import GameServerPacket as G

from .config import CharacterConfig, State
from .dialog import Talker
from .equipment import BLUE_GEM, SOULSHOT_BEGINNER, SPIRITSHOT_BEGINNER
from .hunting import Hunter
from .regions import RECOMMENDATIONS, is_mage
from .session import Session, parse_links
from .trade import Trader
from .travel import Traveller

log = logging.getLogger(__name__)

#: a tutorial window is answered at most this often (one that comes back at once would loop)
ANSWER_INTERVAL_S = 1.0
#: the monster of the training halls that drops the blue gemstone, and the level from which on it is not worth it
GREMLIN, GEMSTONE_LEVEL = 18342, 6
#: the Newbie Guide's buffs (handlers/bypass/npc/SupportMagic.java)
NEWBIE_BUFF_LEVELS = (8, 24)
NEWBIE_BUFF_SKILLS = {4322, 4323, 4324, 4325, 4326, 4327, 4328, 4329, 4330, 4331}


class Errands:
    """Runs the errands of a new character."""

    def __init__(self, session: Session, traveller: Traveller, talker: Talker, trader: Trader, hunter: Hunter,
                 cfg: CharacterConfig, state: State):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.trader = trader
        self.hunter = hunter
        self.cfg = cfg
        self.state = state
        self._answered_at = 0.0
        session.listeners.append(self._on_packet)

    # ------------------------------------------------------------------
    # The tutorial
    # ------------------------------------------------------------------

    def _on_packet(self, body: bytes, now: float) -> None:
        """Answer the tutorial's windows, question marks and client events."""
        s, pid = self.session, body[0]
        if pid == G.TUTORIAL_SHOW_HTML:
            if now - self._answered_at < ANSWER_INTERVAL_S:
                return
            self._answered_at = now
            links = parse_links(packets.parse_tutorial_show_html(body)["html"])
            if not links:
                s.send(packets.build_tutorial_pass_cmd("close"))
                return
            link = next((lk for lk in links if "exit" in lk.text.lower()), links[0])
            log.info("Tutorial window: %s (%s)", link.text, link.command)
            build = packets.build_tutorial_link_html if link.kind == "link" else packets.build_tutorial_pass_cmd
            s.send(build(link.command))
        elif pid == G.TUTORIAL_SHOW_QUESTION_MARK:
            mark = packets.parse_tutorial_int(body).get("id", 0)
            log.info("Tutorial question mark %d", mark)
            s.send(packets.build_tutorial_question_mark(mark))
        elif pid == G.TUTORIAL_ENABLE_CLIENT_EVENT:
            event = packets.parse_tutorial_int(body).get("id", 0)
            if event:
                s.send(packets.build_tutorial_client_event(event))

    def settle(self, seconds: float = 3.0) -> None:
        """Let the first windows of a fresh character come and go."""
        end = time.time() + seconds
        while time.time() < end:
            self.session.pump(0.2)

    def pending(self) -> str | None:
        """What is in the bag for a tutorial NPC: ``"helper"`` (the blue gemstone), ``"master"`` (the letter)."""
        if self.traveller.here != self.traveller.region.area:
            return None
        if self.session.item_count(BLUE_GEM):
            return "helper"
        return "master" if self._recommendation() else None

    def run(self, who: str) -> bool:
        """
        Talk to the Newbie Helper (``"helper"``) or the guild master (``"master"``) of the character's hall and follow
        the quest link: they take the item and give the reward. ``True`` when the bag changed.
        """
        s = self.session
        gem = bool(s.item_count(BLUE_GEM))
        before = self._bag()
        dialog = self.traveller.visit(self._hall_npc(who))
        for _ in range(3):
            # A reply that is an event of a quest script ("I brought the recommendation") before the quest menu.
            link = self.talker.choose(dialog, r"^Script Q\d+\w* \S", r"_Quest Q\d+", r"_Quest$|^Script$|^Quest")
            if link is None:
                break
            dialog = self.talker.follow(link)
        # the reward comes a moment after the reply: wait for the bag to change (1 s was too short, a second talk
        # found the letter gone and the tutorial never counted as done)
        changed = s.wait_until(lambda: self._bag() != before, 3.0)
        if who == "master" and (changed or not self._recommendation()):
            self.state.tutorial_done = True
        if gem and changed and not s.item_count(BLUE_GEM):
            self.state.gem_done = True
        return changed

    def wants_gemstone(self) -> bool:
        """The tutorial's first task is still to be done: no gemstone, letter or beginner's shots yet."""
        s, st = self.session, self.state
        return s.char.level < GEMSTONE_LEVEL and self.traveller.here == self.traveller.region.area \
            and not (st.tutorial_done or st.gem_done or self.pending()) \
            and not (s.item_count(SOULSHOT_BEGINNER) or s.item_count(SPIRITSHOT_BEGINNER))

    def gemstone(self) -> bool:
        """The tutorial's first task: gremlins in the training hall drop the blue gemstone for the Newbie Helper."""
        s, here = self.session, self.traveller.here
        if not self.state.helper_met:
            # The gremlins drop it only once the Newbie Helper has given the task (the tutorial quest starts).
            self.run("helper")
            self.state.helper_met = True
        helper = s.knowledge.nearest_spawn(self._hall_npc("helper"), *s.position[:2], here)
        home = s.knowledge.nearest_spawn(GREMLIN, helper.x, helper.y, here) if helper else None
        if home is None:
            return False
        self.traveller.walk(home, arrive=400, timeout=300)
        result = self.hunter.hunt(home, until=lambda: s.item_count(BLUE_GEM) > 0, monsters={GREMLIN}, timeout=420,
                                  max_deaths=3)
        log.info("Gemstone hunt: %s", result)
        return s.item_count(BLUE_GEM) > 0

    def _hall_npc(self, who: str) -> int:
        """The Newbie Helper or guild master of the character's hall: the other hall's send it away."""
        region = self.traveller.region
        return (region.master if who == "master" else region.helper)["mystic" if is_mage(self.session.char.class_id) else "fighter"]

    def _bag(self) -> list[int]:
        return sorted(i["item_id"] for i in self.session.char.items)

    def _recommendation(self) -> bool:
        """The Newbie Helper's letter for the guild master is in the bag."""
        return any(self.session.item_count(i) for i in RECOMMENDATIONS)

    # ------------------------------------------------------------------
    # The newbie buffs
    # ------------------------------------------------------------------

    def buff_guide(self) -> int | None:
        """The Newbie Guide to visit for the buffs; ``None``: they are on, not for this level, or none is here."""
        low, high = NEWBIE_BUFF_LEVELS
        if not low <= self.session.char.level <= high or self._has_buffs():
            return None
        folk = self.session.knowledge.npcs_in(self.traveller.here, ("Folk",))
        guides = sorted({int(n) for n, name in zip(folk["npc_id"], folk["name"]) if name == "Newbie Guide"})
        return self.traveller.nearest(guides) if guides else None

    def _has_buffs(self) -> bool:
        return any(b["skill_id"] in NEWBIE_BUFF_SKILLS for b in self.session.char.buffs)

    def buffs(self) -> bool:
        """Get the newbie buffs from the nearest Newbie Guide."""
        s, guide = self.session, self.buff_guide()
        if guide is None:
            return False
        dialog = self.traveller.visit(guide)
        for _ in range(3):
            # The page link first leads to the page with the actual "_SupportMagic" bypass.
            link = self.talker.choose(dialog, r"_SupportMagic$", r"SupportMagic")
            if link is None:
                break
            asked = time.time()
            dialog = self.talker.follow(link, expect=lambda: self._has_buffs()
                                        or (s.dialog is not None and s.dialog.received >= asked)) or dialog
            if self._has_buffs():
                break
        s.wait_until(self._has_buffs, 3.0)
        log.info("Buffs: %s", sorted(b["skill_id"] for b in s.char.buffs))
        return self._has_buffs()

    # ------------------------------------------------------------------
    # Spellbooks
    # ------------------------------------------------------------------

    def books(self, wanted: list[int]) -> dict[int, int]:
        """Those of the ``wanted`` spellbooks that are sold here and the adena lasts for: book -> its merchant."""
        s, k = self.session, self.session.knowledge
        out, adena = {}, s.adena - self.cfg.reserve
        for book in wanted:
            merchant = self.traveller.merchant(book)
            price = k.item_price(book) * 2  # the shop price with the tax stays below twice the reference
            if merchant is not None and price <= adena:
                out[book] = merchant
                adena -= price
        return out

    def buy_books(self, wanted: list[int]) -> bool:
        """Buy the spellbooks the trainer will ask for, each from the nearest merchant that sells it."""
        by_merchant: dict[int, dict[int, int]] = {}
        for book, merchant in self.books(wanted).items():
            by_merchant.setdefault(merchant, {})[book] = 1
        bought = {}
        lists = self.session.knowledge.buylists
        for merchant, books in by_merchant.items():
            rows = lists[lists["item_id"].isin(list(books)) & lists["npc_ids"].apply(lambda ids, m=merchant: m in set(ids))]
            for list_id in sorted({int(x) for x in rows["list_id"]}):
                bought.update(self.trader.buy(merchant, books, list_id=list_id))
        return any(bought.values())
