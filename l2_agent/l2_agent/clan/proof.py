"""
Proof of Clan Alliance (quest 501): the leader of a clan of level 3 gets the Proof of Alliance its fourth level takes.
The quest is the clan's, not the leader's alone:

    leader   Sir Kristof Rodemai (Giran) starts it; Kalis (north of Oren, beside the Statue of Offering) wants three
             Symbols of Loyalty
    members  three of level 40+ offer their lives to the statue (it kills most of them) and get a symbol each, which
             they hand to the leader by trade
    leader   drinks Kalis' poison: 70 minutes, it holds the leader where it stands and takes 20 HP a second, 84 000 in
             all: potions keep it alive, bought before the quest. A death ends the poison and the quest with it: all give
             it up and begin anew (the statue remembers who gave a symbol)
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
from l2_client import packets
from l2_client.constants import NUKERS

log = logging.getLogger(__name__)

QUEST = 501
KRISTOF, STATUE, ATHREA, KALIS = 30756, 30757, 30758, 30759
SYMBOL, BLOOD, VOUCHER, RECIPE, PROOF, ANTIDOTE = 3837, 3835, 3873, 3872, 3874, 3889
#: the shamans and the herb of each
HERBS = {20685: 3833, 20644: 3832, 20576: 3834}
SHAMAN_NAMES = {20685: "Vanor Silenos Shaman", 20644: "Harit Lizardman Shaman", 20576: "Oel Mahum Witch Doctor"}
#: the level of each shaman; a member hunts one up to so many levels above its own, whatever its deaths of late say
SHAMAN_LEVELS = {20685: 49, 20644: 54, 20576: 55}
HERB_LEVELS = 6
#: who comes for the quest: the three with the symbols are the only ones that find herbs, so each is a match for any shaman
HELPER_LEVEL = max(SHAMAN_LEVELS.values()) - HERB_LEVELS
#: ends of a hunt that another try does not change, and the deaths that end one
STUCK, HERB_DEATHS = ("no spawn", "no way", "deaths", "too strong"), 3
BOXES = (27173, 27174, 27175, 27176, 27177)
#: the middle of the boxes' ground beside Athrea
BOX_GROUND = Point(102230, 103230, -3520)
SYMBOLS, MEMBER_LEVEL, BOX_ADENA = 3, 40, 10000
#: the clan level the quest is for
CLAN_LEVEL = 3
#: the shamans stand one or two together and many places lie side by side: an empty one is left after so long
#: (2026-12-28 a hunter of level 77 waited six minutes at one place, and the poison ran); over a minute, for
#: under it the hunter does not walk about its ground
HERB_SPOT_S = 75.0
#: a herb is hunted for so long in one go, the boxes for so long (the server's game lasts 5 minutes)
HERB_S, BOXES_S = 2400.0, 420.0
#: the leader's stages
START, KALIS_FIRST, WAIT_SYMBOLS, POISON, POISONED, ANTIDOTE_NOW, REPORT, DONE = (
    "start", "kalis", "symbols", "poison", "poisoned", "antidote", "report", "done")
#: a member's parts; ``ANEW``: the leader died of the poison, the quest is given up
SYMBOL_PART, HERB_PART, DELIVER, ANEW = "symbol", "herb", "deliver", "anew"
#: ... and Athrea's game, once all three herbs are found
BOXES_PART = "boxes"
#: who has its herb waits beside Athrea so long, then lives its own life until the leader calls (:data:`BOXES_PART`)
BOXES_WAIT_S = 240.0
#: the skill of Kalis' poison
POISON_SKILL = 4082
#: healing potions: item -> HP one gives (skills 2037, 2032, 2031: 50, 24, 8 HP a second for 15 s), the best first
POTION_HP = {1539: 750, 1061: 360, 1060: 120}
#: so much HP in potions is taken along: what the poison takes less what comes back by itself (about 6 HP a second)
POISON_HP = 60000
#: the potion that is bought, one is drunk when the last is over and the HP are below this share
BOUGHT_POTION, DRINK_EVERY_S, DRINK_BELOW = 1061, 15.0, 0.75
#: what a member hands to the leader, the first it has
HANDED = (SYMBOL, BLOOD)


class AllianceProof:
    """One character in the clan's quest for the fourth level."""

    def __init__(self, session, quests, hunter, traveller, trader=None):
        self.session = session
        self.quests = quests
        self.hunter = hunter
        self.traveller = traveller
        self.trader = trader
        self.refusal = ""
        #: a member: its part cannot be done as things are (no monster within reach, no way), not only not yet
        self.stuck = False
        self._drank_at = 0.0
        #: whether the member's part has been called off meanwhile (the desk sets it): a long hunt stops then
        self.called_off = lambda: False
        #: when the leader lost the poison and gave the quest up, for the clan's chat
        self.anew_at = 0.0
        #: a member: since when it waits beside Athrea for the boxes
        self._waits_since = 0.0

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
        """The clan has three members that are a match for the shamans (the statue takes weaker ones)."""
        s = self.session
        return sum(1 for m in s.clan.members.values()
                   if m.level >= HELPER_LEVEL and not s.clan.is_leader(m.name)) >= SYMBOLS

    def gave(self) -> bool:
        """A member the statue has had already: it takes nobody twice."""
        return QUEST in self.session.quests

    def herb(self) -> int:
        """The herb a member carries (0: none): it says so, and comes when all three are found."""
        return next((item for item in HERBS.values() if self._has(item)), 0)

    def rests(self, now: float) -> bool:
        """Nobody is called together for this quest (the interface of :class:`~.ambition.ClanAmbition`)."""
        return False

    def holds(self) -> int:
        """The thing of the quest a member carries for its leader (0: none)."""
        return next((item for item in HANDED if self._has(item)), 0)

    def brief(self, leader: bool) -> dict:
        s = self.session
        if leader:
            return {"id": QUEST, "stage": self.stage(), "symbols": s.item_count(SYMBOL), "anew_at": self.anew_at}
        return {"id": QUEST, "holds": self.holds(), "herb": self.herb()}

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
        if stage in (START, POISON) and not self._stocked():
            return False
        if stage in (POISONED, ANTIDOTE_NOW) and not s.wait_until(self.poisoned, 10.0):
            log.info("Proof of Clan Alliance: the poison has gone, the quest is given up and begun anew")
            s.send(packets.build_quest_abort(QUEST))
            self.anew_at = time.time()
            s.idle(2.0)
            self.refusal = "the poison has gone (a death)"
            return False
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
            self._wait(20.0)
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
            self._cured()
            self._talk(KRISTOF, facts)
            if not self._has(PROOF):
                self.refusal = "Sir Kristof Rodemai gave no proof"
                return False
        return True

    def poisoned(self) -> bool:
        return any(int(b.get("skill_id", 0)) == POISON_SKILL for b in getattr(self.session.char, "buffs", None) or ())

    def _healing(self) -> int:
        """The HP in the potions of the bag."""
        return sum(self.session.item_count(item) * hp for item, hp in POTION_HP.items())

    def _stocked(self) -> bool:
        """With the potions the poison takes, bought in Sir Kristof's town when they are too few."""
        s = self.session
        if self._healing() >= POISON_HP:
            return True
        count = -(-(POISON_HP - self._healing()) // POTION_HP[BOUGHT_POTION])
        merchant = self.traveller.merchant(BOUGHT_POTION) if self.traveller.go_to_npc(KRISTOF) else None
        if merchant is not None and self.trader is not None:
            log.info("Proof of Clan Alliance: %d healing potions against the poison", count)
            self.trader.buy(merchant, {BOUGHT_POTION: count})
        if self._healing() < POISON_HP:
            self.refusal = f"too few healing potions for the poison ({count} more wanted)"
            return False
        return True

    def _cured(self) -> None:
        """The antidote ends the poison only when it is drunk: until then the leader cannot walk a step."""
        s = self.session
        for item in s.items_of(ANTIDOTE)[:1]:
            log.info("Proof of Clan Alliance: drinks the antidote")
            s.send(packets.build_use_item(item["object_id"]))
            s.wait_until(lambda: not self.poisoned(), 5.0)

    def _wait(self, seconds: float) -> None:
        """Stand and wait; under the poison a potion is drunk whenever the HP want one."""
        s, until = self.session, time.time() + seconds
        while time.time() < until and not s.world.dead:
            item = next((i for i in POTION_HP if s.item_count(i) > 0), None)
            if item and s.char.cur_hp < DRINK_BELOW * max(s.char.max_hp, 1) and time.time() - self._drank_at >= DRINK_EVERY_S:
                self._drank_at = time.time()
                s.send(packets.build_use_item(s.items_of(item)[0]["object_id"]))
            s.idle(1.0)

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
        self.refusal, self.stuck = "", False
        # the shamans live far from the character's own ground
        self.traveller.scope = self.quests.area = None
        if part == ANEW:
            if QUEST in self.quests.refresh():
                self.session.send(packets.build_quest_abort(QUEST))
                self.session.idle(1.0)
            return ""
        if part == SYMBOL_PART:
            return self._sacrifice()
        if part == HERB_PART:
            return self._herb(int(monster))
        if part == DELIVER:
            return self._deliver()
        if part == BOXES_PART:
            return self._deliver() if self._has(BLOOD) else self._boxes(self.quests.book.facts(QUEST))
        self.refusal = f"no part {part} in the quest"
        return ""

    def _sacrifice(self) -> str:
        s, q = self.session, self.quests
        if self._has(SYMBOL):
            return self._deliver()
        if s.char.level < MEMBER_LEVEL:
            self.refusal = f"the statue takes level {MEMBER_LEVEL}+"
            return ""
        if not self.traveller.go_to_npc(STATUE):
            self.refusal, self.stuck = "no way to the statue yet", True
            return SYMBOL_PART
        dialog = q.open(STATUE, q.book.facts(QUEST))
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
        if not self.herb():
            if monster not in HERBS:
                self.refusal = "no shaman named"
                return ""
            herb = HERBS[monster]
            s.executor.hurry = s.char.class_id not in NUKERS  # the poison runs: 2026-12-28 two fighters sat five minutes each for their mana
            try:
                result = q.hunt_spread(replace(facts, kill_npcs=[monster]), until=lambda: self._has(herb) or self.called_off(),
                                       timeout=HERB_S, max_deaths=HERB_DEATHS, spot_s=HERB_SPOT_S, levels=HERB_LEVELS)
            finally:
                s.executor.hurry = False
            if not self._has(herb):
                self.refusal, self.stuck = f"no herb yet ({result.reason})", result.reason in STUCK
                return HERB_PART
            log.info("Proof of Clan Alliance: got the herb of %s", SHAMAN_NAMES[monster])
        return self._boxes(facts)

    def _boxes(self, facts) -> str:
        """
        With a herb: Athrea's game. She speaks only when all three herbs are found, and to the first one's holder.
        2026-12-28 the second one stood beside her for 23 minutes: the third was not found, and the first had gone home.
        """
        s, q = self.session, self.quests
        if s.adena >= BOX_ADENA:
            self._talk(ATHREA, facts, prefer=("30758-02.htm", "30758-03.htm"))
        elif not self.traveller.go_to_npc(ATHREA):
            self.refusal = "no way to Athrea"
            return BOXES_PART

        def boxes() -> bool:
            return any(npc.npc_id in BOXES for npc in s.npcs.values())

        s.wait_until(boxes, 6.0)
        if not boxes():
            now = time.time()
            if now - self._waits_since > 2 * BOXES_WAIT_S:  # it has just come
                self._waits_since = now
            if now - self._waits_since >= BOXES_WAIT_S:
                log.info("Proof of Clan Alliance: no boxes at Athrea's yet: not waited for any longer, the leader will call")
                self._waits_since = 0.0
                return ""
            s.idle(20.0)
            return BOXES_PART
        self._waits_since = 0.0
        deadline = time.time() + BOXES_S
        self.hunter.hunt(BOX_GROUND, until=lambda: not boxes() or self.called_off() or time.time() > deadline, timeout=BOXES_S,
                         monsters=set(BOXES))
        q.advance(ATHREA, facts)  # the blood goes to who asks first after the fourth "Bingo!"
        if self._has(BLOOD):
            log.info("Proof of Clan Alliance: got the Blood of Eva")
            return self._deliver()
        return "" if not boxes() else BOXES_PART  # another member has the blood: nothing left for this one

    def _deliver(self) -> str:
        """To the leader beside Kalis with the symbol or the blood; the hand-over itself is a trade."""
        if not self.holds():
            return ""
        if not self.traveller.go_to_npc(KALIS):
            self.refusal = "no way to Kalis"
        return DELIVER
