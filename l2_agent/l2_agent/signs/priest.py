"""
The talks of the Seven Signs: with a Priest of Dawn or a Dusk Priestess (join a side, give the seal stones, change them
for Ancient Adena, take the reward, the teleport to a necropolis or catacomb) and with the Black Marketeer of Mammon
(Ancient Adena for adena). The links are those of ``data/html/seven_signs`` and ``SignsPriest.java``; a form asks for
a number (:meth:`dialog.Talker.submit`).
"""

from __future__ import annotations

import logging
import re

from ..dialog import Talker, html_text
from ..knowledge import Point
from ..session import Dialog
from ..travel import Traveller
from .catalog import (
    ADENA,
    ANCIENT_ADENA,
    BLACK_MARKETEER,
    CERTIFICATE,
    DAWN,
    DAWN_FEE,
    DUSK,
    STONE_LINK,
    STONE_VALUE,
    SignsCatalog,
)
from .cycle import SignsCycle
from .journal import SignsLog

log = logging.getLogger(__name__)

#: the answer of a priest within this long, items within this long after it
ANSWER_S, ITEMS_S = 5.0, 4.0


class SignsPriest:
    """Talks to the priests and the Black Marketeer for one character."""

    def __init__(self, session, traveller: Traveller, talker: Talker, catalog: SignsCatalog, cycle: SignsCycle,
                 journal: SignsLog):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.catalog = catalog
        self.cycle = cycle
        self.journal = journal
        #: the reason the last talk came to nothing ("first class", "fee", "not a member", ...)
        self.refusal = ""

    # -- getting to a priest ---------------------------------------------------------------------------------------

    def priest(self, cabal: int) -> int | None:
        """The nearest priest of ``cabal`` (the town's first)."""
        ids = self.catalog.priests(cabal)
        return self.traveller.nearest(ids) or self.traveller.nearest_anywhere(ids)

    def visit(self, cabal: int) -> Dialog | None:
        """Go to the nearest priest of ``cabal`` and read the first page: it tells the period."""
        npc_id = self.priest(cabal)
        if npc_id is None:
            self.refusal = "no priest known"
            return None
        dialog = self.traveller.visit(npc_id)
        if dialog is None:
            self.refusal = "the priest does not answer"
            return None
        self.cycle.read_priest(dialog.html, cabal)
        return dialog

    def look(self) -> int | None:
        """Ask the nearest priest of either side what period it is; the period, ``None`` when no priest answered."""
        own = self.cycle.cabal or (DAWN if self.session.char.object_id % 2 else DUSK)
        dialog = self.visit(own)
        if dialog is None:
            return None
        self.journal.write("period_seen", period=self.cycle.period, winner=self.cycle.winner)
        return self.cycle.period

    def _follow(self, dialog: Dialog | None, *patterns: str) -> Dialog | None:
        link = self.talker.choose(dialog, *patterns)
        if link is None:
            log.info("No link %s: %s", patterns, [lk.command for lk in dialog.links] if dialog else None)
            return None
        return self.talker.follow(link, timeout=ANSWER_S)

    def _wait_items(self, item_id: int, before: int) -> int:
        s = self.session
        s.wait_until(lambda: s.item_count(item_id) != before, ITEMS_S)
        return s.item_count(item_id) - before

    # -- joining ---------------------------------------------------------------------------------------------------

    def join(self, cabal: int, seal: int) -> bool:
        """Join ``cabal`` fighting for ``seal``; ``True`` also when the character has joined it already."""
        s, cycle = self.session, self.cycle
        side = "dawn" if cabal == DAWN else "dusk"
        dialog = self.visit(cabal)
        if cycle.cabal not in (0, cabal):
            self.refusal = "joined the other side"
            return False
        page = self._follow(dialog, r"SevenSigns 3 \d")  # "I want to participate in the Seven Signs."
        page = self._follow(page, r"SevenSigns 33 \d")  # "I wish to participate."
        text = html_text(page.html).lower() if page else ""
        if "already participating" in text:
            cycle.joined_as(cabal, cycle.seal)
            return True
        if "first class" in text or "not skilled enough" in text:
            self.refusal = "first class"
            return False
        if "participation fee" in text:  # Dawn without a castle: 50000 adena or the Lord's certificate
            if s.adena < DAWN_FEE and not s.item_count(CERTIFICATE):
                self.refusal = "fee"
                return False
            page = self._follow(page, r"SevenSigns 34 \d")
            text = html_text(page.html).lower() if page else ""
        if "which seal" not in text:
            self.refusal = "no seal choice: " + text[:80]
            return False
        page = self._follow(page, rf"SevenSigns 19 \d {seal}\b")  # what the seal gives
        adena, certificates = s.adena, s.item_count(CERTIFICATE)
        joined = s.system_messages[-1][0] if s.system_messages else 0.0
        self._follow(page, rf"SevenSigns 4 \d {seal}\b")  # "I wish to fight for the Seal of ..."
        s.wait_until(lambda: cycle.cabal == cabal, ANSWER_S)
        if cycle.cabal != cabal:
            self.refusal = "no word of joining"
            return False
        cycle.joined_as(cabal, seal)
        paid = {"adena": adena - s.adena, "certificate": certificates - s.item_count(CERTIFICATE)}
        self.journal.write("joined", cabal=side, seal=seal, paid=paid, since=joined)
        log.info("Joined the %s for seal %d (paid %s)", side, seal, paid)
        return True

    # -- the stones ------------------------------------------------------------------------------------------------

    def contribute(self, stones: dict[int, int] | None = None) -> dict[int, int]:
        """
        Give seal stones to the own side's priest (the competition period): ``stones`` {item: count} one colour after
        the other through the form, ``None`` all at once. What was given.
        """
        s, cycle = self.session, self.cycle
        before = {i: s.item_count(i) for i in STONE_LINK}
        dialog = self.visit(cycle.cabal)
        page = self._follow(dialog, r"SevenSigns 5 \d")  # "I want to contribute Seal Stones."
        if page is None or "only a" in html_text(page.html).lower():
            self.refusal = "not a member" if page else "no contribution here"
            return {}
        if stones is None:
            self._follow(page, r"SevenSigns 6 4")  # "Contribute all of my seal stones."
        else:
            for item_id, count in stones.items():
                count = min(count, before[item_id])
                if count <= 0:
                    continue
                form = self._follow(page, rf"SevenSigns 6 {STONE_LINK[item_id]}\b")
                button = self.talker.button(form, r"SevenSigns 21")
                if button is None:
                    log.warning("No contribution form for %d: %s", item_id, html_text(form.html)[:120] if form else None)
                    continue
                answer = self.talker.submit(button, {"amount": count}, timeout=ANSWER_S)
                page = self._follow(answer, r"_Chat 0|SevenSigns 5 \d") or self._follow(self.visit(cycle.cabal), r"SevenSigns 5 \d")
        s.wait_until(lambda: any(s.item_count(i) != before[i] for i in before), ITEMS_S)
        given = {i: before[i] - s.item_count(i) for i in before if before[i] != s.item_count(i)}
        if given:
            points = sum(STONE_VALUE[i] * n for i, n in given.items())
            cycle.contributed += points
            cycle.save()
            self.journal.write("contributed", stones=given, points=points)
        else:
            self.refusal = "nothing given"
        return given

    def exchange_stones(self, stones: dict[int, int] | None = None) -> int:
        """Change seal stones for Ancient Adena at the own priest (``None``: all of them); the Ancient Adena got."""
        s = self.session
        before = s.item_count(ANCIENT_ADENA)
        dialog = self.visit(self.cycle.cabal)
        page = self._follow(dialog, r"SevenSigns 16\b")  # "I want to exchange Seal Stones for Ancient Adena."
        if page is None:
            self.refusal = "no exchange here now"
            return 0
        if stones is None:
            self._follow(page, r"SevenSigns 17 4")
        else:
            for item_id, count in stones.items():
                count = min(count, s.item_count(item_id))
                if count <= 0:
                    continue
                form = self._follow(page, rf"SevenSigns 17 {STONE_LINK[item_id]}\b")
                button = self.talker.button(form, r"SevenSigns 18")
                if button is None:
                    continue
                self.talker.submit(button, {"Amount": count}, timeout=ANSWER_S)
                page = self._follow(self.visit(self.cycle.cabal), r"SevenSigns 16\b")
        got = self._wait_items(ANCIENT_ADENA, before)
        if got > 0:
            self.journal.write("stones_exchanged", ancient_adena=got)
        else:
            self.refusal = "nothing exchanged"
        return got

    def claim_reward(self) -> int:
        """The winners' reward for the stones given (the validation period); the Ancient Adena got."""
        s = self.session
        before = s.item_count(ANCIENT_ADENA)
        dialog = self.visit(self.cycle.cabal)
        page = self._follow(dialog, r"SevenSigns 9$")
        got = self._wait_items(ANCIENT_ADENA, before)
        if got > 0 or (page is not None and "already" in html_text(page.html).lower()):
            self.cycle.rewarded = True
            self.cycle.save()
        if got > 0:
            self.journal.write("reward", ancient_adena=got)
        else:
            self.refusal = "no reward" + (": " + html_text(page.html)[:60] if page else "")
        return got

    # -- Ancient Adena ---------------------------------------------------------------------------------------------

    def aa_to_adena(self, amount: int) -> int:
        """Change ``amount`` Ancient Adena for adena at the Black Marketeer of Mammon; the adena got."""
        s, t = self.session, self.talker
        amount = min(amount, s.item_count(ANCIENT_ADENA))
        if amount <= 0:
            return 0
        npc_id = self.traveller.nearest((BLACK_MARKETEER,)) or BLACK_MARKETEER
        dialog = self.traveller.visit(npc_id)
        form = self._follow(dialog, r"blkmrkt_2")
        button = t.button(form, r"SevenSigns 7")
        if button is None:
            self.refusal = "the Black Marketeer does not change now"
            return 0
        before = s.adena
        t.submit(button, {"amount": amount}, timeout=ANSWER_S)
        got = self._wait_items(ADENA, before)
        if got > 0:
            self.journal.write("aa_to_adena", ancient_adena=amount, adena=got)
        return got

    def teleport_to(self, name: str) -> Point | None:
        """
        The priest's teleport to a necropolis or catacomb near the town (paid in Ancient Adena); where it put the
        character, ``None`` when there is none to ``name`` or the Ancient Adena is short.
        """
        s = self.session
        dialog = self.visit(self.cycle.cabal)
        page = self._follow(dialog, r"HuntingGroundsTeleport")
        words = [w for w in re.findall(r"[A-Z][a-z]+", name) if w not in ("Necropolis", "Catacomb", "Of", "The")]
        link = next((lk for lk in (page.links if page else []) if all(w.lower() in lk.text.lower() for w in words)), None)
        if link is None:
            self.refusal = "no teleport there from here"
            return None
        cost = int(link.command.split()[-1])
        if s.item_count(ANCIENT_ADENA) < cost:
            self.refusal = f"{cost} Ancient Adena wanted"
            return None
        teleports = s.world.teleports
        self.talker.follow(link, expect=lambda: s.world.teleports > teleports, timeout=15.0)
        if s.world.teleports == teleports:
            self.refusal = "no teleport"
            return None
        s.idle(2.0)
        self.journal.write("priest_teleport", to=name, ancient_adena=cost)
        return Point(*s.position)
