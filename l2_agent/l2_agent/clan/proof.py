"""
Proof of Clan Alliance (quest 501): the leader of a clan of level 3 gets the Proof of Alliance its fourth level takes.
The quest is the clan's, not the leader's alone:

    leader   Sir Kristof Rodemai (Giran) starts it; Kalis (north of Oren, beside the Statue of Offering) wants three
             Symbols of Loyalty
    members  three of level 40+ offer their lives to the statue (it kills most of them) and get a symbol each, which
             they hand to the leader by trade
    leader   drinks Kalis' poison: 70 minutes, it hurts and holds the leader where it stands
    members  the same three (only the statue starts the quest for a member) hunt one herb each, of three kinds of
             shamans (1 in 10 kills, one kind a member); the holder of the first herb pays Athrea 10 000 adena, 16
             boxes appear, all die, Athrea gives the Blood of Eva; it is handed to the leader
    leader   Kalis makes the antidote and gives a voucher, Sir Kristof the proof

:class:`AllianceProof` is one character's part: what stage the leader is at (read from the quest's condition and the
bag, so a restart loses nothing) and the steps of a leader and of a member. Who does what when is agreed in the clan's
chat (:mod:`l2_agent.society.clan_talk`); the things change hands in a plain trade between members of the clan.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace

from ..knowledge import Point

log = logging.getLogger(__name__)

QUEST = 501
KRISTOF, STATUE, ATHREA, KALIS = 30756, 30757, 30758, 30759
SYMBOL, BLOOD, VOUCHER, RECIPE, PROOF, ANTIDOTE = 3837, 3835, 3873, 3872, 3874, 3889
#: the shamans and the herb of each
HERBS = {20685: 3833, 20644: 3832, 20576: 3834}
SHAMAN_NAMES = {20685: "Vanor Silenos Shaman", 20644: "Harit Lizardman Shaman", 20576: "Oel Mahum Witch Doctor"}
BOXES = (27173, 27174, 27175, 27176, 27177)
#: the middle of the boxes' ground beside Athrea
BOX_GROUND = Point(102230, 103230, -3520)
SYMBOLS, MEMBER_LEVEL, BOX_ADENA = 3, 40, 10000
#: the clan level the quest is for
CLAN_LEVEL = 3
#: a herb is hunted for so long in one go, the boxes for so long (the server's game lasts 5 minutes)
HERB_S, BOXES_S = 2400.0, 420.0
#: the leader's stages
START, KALIS_FIRST, WAIT_SYMBOLS, POISON, POISONED, ANTIDOTE_NOW, REPORT, DONE = (
    "start", "kalis", "symbols", "poison", "poisoned", "antidote", "report", "done")
#: a member's parts
SYMBOL_PART, HERB_PART, DELIVER = "symbol", "herb", "deliver"
#: what a member hands to the leader, the first it has
HANDED = (SYMBOL, BLOOD)


class AllianceProof:
    """One character in the clan's quest for the fourth level."""

    def __init__(self, session, quests, hunter, traveller):
        self.session = session
        self.quests = quests
        self.hunter = hunter
        self.traveller = traveller
        self.refusal = ""

    # ------------------------------------------------------------------
    # What is
    # ------------------------------------------------------------------

    def _has(self, *items: int) -> bool:
        return any(self.session.item_count(item) > 0 for item in items)

    def stage(self) -> str:
        """Where the leader stands, by the quest's condition and its bag."""
        s = self.session
        if self._has(PROOF):
            return DONE
        cond = s.quests.get(QUEST)
        if cond is None:
            return START
        if cond >= 4 or self._has(VOUCHER):
            return REPORT
        if cond == 3:
            return ANTIDOTE_NOW if self._has(BLOOD, *HERBS.values()) else POISONED
        if cond == 2:
            return POISON if s.item_count(SYMBOL) >= SYMBOLS else WAIT_SYMBOLS
        return KALIS_FIRST

    def may_start(self) -> bool:
        """The clan has the members the statue takes."""
        s = self.session
        return sum(1 for m in s.clan.members.values()
                   if m.level >= MEMBER_LEVEL and not s.clan.is_leader(m.name)) >= SYMBOLS

    def holds(self) -> int:
        """The thing of the quest a member carries for its leader (0: none)."""
        return next((item for item in HANDED if self._has(item)), 0)

    def brief(self, leader: bool) -> dict:
        s = self.session
        if leader:
            return {"id": QUEST, "stage": self.stage(), "symbols": s.item_count(SYMBOL)}
        herb = next((item for item in HERBS.values() if self._has(item)), 0)
        return {"id": QUEST, "holds": self.holds(), "herb": herb}

    # ------------------------------------------------------------------
    # The leader
    # ------------------------------------------------------------------

    def lead(self) -> bool:
        """The leader's next step; false with :attr:`refusal` when it did not get on."""
        s, q = self.session, self.quests
        self.refusal = ""
        facts = q.book.facts(QUEST)
        q.refresh()
        stage = self.stage()
        log.info("Proof of Clan Alliance: the leader is at %r", stage)
        if stage == DONE:
            return True
        if stage == START:
            self._talk(KRISTOF, facts, prefer=("30756-07.htm",))
            if QUEST not in s.quests:
                self.refusal = getattr(q, "refusal", "") or "Sir Kristof Rodemai did not give the quest"
                return False
            stage = self.stage()
        if stage == KALIS_FIRST:
            self._talk(KALIS, facts, prefer=("30759-02.htm", "30759-03.htm"))
            return self._moved(stage, "Kalis did not ask for the symbols")
        if stage in (WAIT_SYMBOLS, POISONED):
            # it waits beside Kalis: the members bring the symbols there, and the poison holds it there anyway
            if not self.traveller.go_to_npc(KALIS):
                self.refusal = "no way to Kalis"
                return False
            s.idle(20.0)
            return True
        if stage == POISON:
            self._talk(KALIS, facts, prefer=("30759-07.htm",))
            return self._moved(stage, "Kalis gave no poison")
        if stage == ANTIDOTE_NOW:
            self._talk(KALIS, facts)
            if not self._has(VOUCHER):
                # the boxes are not all dead yet, or the poison has gone (a death): Kalis says which
                self.refusal = "Kalis made no antidote yet"
                return False
            stage = REPORT
        if stage == REPORT:
            self._talk(KRISTOF, facts)
            if not self._has(PROOF):
                self.refusal = "Sir Kristof Rodemai gave no proof"
                return False
        return True

    def _talk(self, npc_id: int, facts, prefer: tuple[str, ...] = ()) -> None:
        """Travel to the NPC, wherever it stands (the quest leads far from the character's own ground), and talk."""
        if self.traveller.go_to_npc(npc_id):
            self.quests.advance(npc_id, facts, prefer=prefer)
        else:
            log.info("Proof of Clan Alliance: no way to NPC %d", npc_id)

    def _moved(self, before: str, refusal: str) -> bool:
        if self.stage() == before:
            self.refusal = refusal
            return False
        return True

    # ------------------------------------------------------------------
    # A member
    # ------------------------------------------------------------------

    def errand(self, part: str, monster: int = 0) -> str:
        """
        A member's part, done as far as it goes now. Returns the part to go on with (``""``: nothing left for it):
        after the symbol it is to be delivered, after the herb come the boxes and the blood is to be delivered.
        """
        self.refusal = ""
        if part == SYMBOL_PART:
            return self._sacrifice()
        if part == HERB_PART:
            return self._herb(int(monster))
        if part == DELIVER:
            return self._deliver()
        self.refusal = f"no part {part} in the quest"
        return ""

    def _sacrifice(self) -> str:
        s, q = self.session, self.quests
        if self._has(SYMBOL):
            return self._deliver()
        if s.char.level < MEMBER_LEVEL:
            self.refusal = f"the statue takes level {MEMBER_LEVEL}+"
            return ""
        dialog = q.open(STATUE, q.book.facts(QUEST)) if self.traveller.go_to_npc(STATUE) else None
        link = next((lk for lk in (dialog.links if dialog else []) if lk.command.endswith("30757-03.htm")), None)
        if link is None:
            self.refusal = "the statue asks for no life (three symbols are given, or the leader has not come to it)"
            return ""
        self.quests.talker.follow(link)
        s.wait_until(lambda: self._has(SYMBOL), 12.0)  # at once, or after the statue's blow
        if not self._has(SYMBOL):
            self.refusal = "the statue gave no symbol"
            return SYMBOL_PART
        log.info("Proof of Clan Alliance: got a Symbol of Loyalty")
        return DELIVER  # dead or alive: to the leader with it (a dead one is raised or walks back first)

    def _herb(self, monster: int) -> str:
        s, q = self.session, self.quests
        if self._has(BLOOD):
            return self._deliver()
        facts = q.book.facts(QUEST)
        mine = next((item for item in HERBS.values() if self._has(item)), 0)
        if not mine:
            if monster not in HERBS:
                self.refusal = "no shaman named"
                return ""
            herb = HERBS[monster]
            result = q.hunt_spread(replace(facts, kill_npcs=[monster]), until=lambda: self._has(herb), timeout=HERB_S)
            if not self._has(herb):
                self.refusal = f"no herb yet ({result.reason})"
                return HERB_PART
            log.info("Proof of Clan Alliance: got the herb of %s", SHAMAN_NAMES[monster])
        return self._boxes(facts)

    def _boxes(self, facts) -> str:
        """With a herb: Athrea's game. She speaks only when all three herbs are found, and to the first one's holder."""
        s, q = self.session, self.quests
        if s.adena >= BOX_ADENA:
            self._talk(ATHREA, facts, prefer=("30758-02.htm", "30758-03.htm"))
        elif not self.traveller.go_to_npc(ATHREA):
            self.refusal = "no way to Athrea"
            return HERB_PART

        def boxes() -> bool:
            return any(npc.npc_id in BOXES for npc in s.npcs.values())

        s.wait_until(boxes, 6.0)
        if not boxes():
            self.refusal = "no boxes yet (not all herbs are found, or another member holds the first)"
            s.idle(30.0)
            return HERB_PART
        deadline = time.time() + BOXES_S
        self.hunter.hunt(BOX_GROUND, until=lambda: not boxes() or time.time() > deadline, timeout=BOXES_S,
                         monsters=set(BOXES))
        q.advance(ATHREA, facts)  # the blood goes to who asks first after the fourth "Bingo!"
        if self._has(BLOOD):
            log.info("Proof of Clan Alliance: got the Blood of Eva")
            return self._deliver()
        return "" if not boxes() else HERB_PART  # another member has the blood: nothing left for this one

    def _deliver(self) -> str:
        """To the leader beside Kalis with the symbol or the blood; the hand-over itself is a trade."""
        if not self.holds():
            return ""
        if not self.traveller.go_to_npc(KALIS):
            self.refusal = "no way to Kalis"
        return DELIVER
