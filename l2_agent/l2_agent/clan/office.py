"""
The clan's business at a village master (the "Clan" page of every guild's grand master): found a clan, raise its level,
learn clan skills, found the academy, a royal guard or an order of knights, found an alliance.

:class:`ClanOffice` knows what each step costs (:data:`LEVELS`, :data:`SKILLS`, as the server has them since
2026-12-26: official Interlude) and walks the dialogs as a player does. What the server answered is read from the
clan window (:class:`~.state.ClanState`), not from the pages.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from l2_client import packets

from ..dialog import Talker
from ..session import Session
from ..travel import Traveller
from .state import ClanState

log = logging.getLogger(__name__)

ADENA = 57
BLOOD_MARK, ALLIANCE_MANIFESTO, SEAL_OF_ASPIRATION = 1419, 3874, 3870
#: the quests that give the items of levels 4 and 5 (the Blood Mark of level 3 drops from the Blood Queen)
PROOF_OF_CLAN_ALLIANCE, PURSUIT_OF_CLAN_AMBITION = 501, 503
#: a character founds a clan from this level
FOUNDER_LEVEL = 10
#: a clan has a warehouse from this level (ClanWarehouse.java)
WAREHOUSE_LEVEL = 1
#: village masters with the "Clan" page (scripts/village_master/ClanMaster)
CLAN_MASTERS = (
    30026, 30031, 30037, 30066, 30070, 30109, 30115, 30120, 30154, 30174, 30175, 30176, 30187, 30191, 30195, 30288,
    30289, 30290, 30297, 30358, 30373, 30462, 30474, 30498, 30499, 30500, 30503, 30504, 30505, 30508, 30511, 30512,
    30513, 30520, 30525, 30565, 30594, 30595, 30676, 30677, 30681, 30685, 30687, 30689, 30694, 30699, 30704, 30845,
    30847, 30849, 30854, 30857, 30862, 30865, 30894, 30897, 30900, 30905, 30910, 30913, 31269, 31272, 31276, 31279,
    31285, 31288, 31314, 31317, 31321, 31324, 31326, 31328, 31331, 31334, 31336, 31755, 31958, 31961, 31965, 31968,
    31974, 31977, 31996, 32092, 32093, 32094, 32095, 32096, 32097, 32098)


@dataclass(frozen=True)
class LevelCost:
    """What raising the clan to a level takes: the leader's SP, adena, an item; or clan reputation and members."""

    sp: int = 0
    adena: int = 0
    item: int = 0
    reputation: int = 0
    members: int = 0
    quest: int = 0


#: Clan.levelUpClan and Feature.ini
LEVELS = {
    1: LevelCost(sp=20000, adena=650000),
    2: LevelCost(sp=100000, adena=2500000),
    3: LevelCost(sp=350000, item=BLOOD_MARK),
    4: LevelCost(sp=1000000, item=ALLIANCE_MANIFESTO, quest=PROOF_OF_CLAN_ALLIANCE),
    5: LevelCost(sp=2500000, item=SEAL_OF_ASPIRATION, quest=PURSUIT_OF_CLAN_AMBITION),
    6: LevelCost(reputation=10000, members=30),
    7: LevelCost(reputation=20000, members=80),
    8: LevelCost(reputation=40000, members=120),
}
MAX_LEVEL = 8
#: reputation taken by founding a royal guard / an order of knights (Feature.ini), and the clan level each needs
ROYAL_GUARD_COST, KNIGHTS_COST = 5000, 10000
ACADEMY_LEVEL, ROYAL_GUARD_LEVEL, KNIGHTS_LEVEL, ALLIANCE_LEVEL = 5, 6, 7, 5
#: raid materials of the clan skills
EGG, HEART, NUCLEUS, MORI, ESSENCE, CRADLE, TOMBSTONE = 8166, 8163, 8169, 8160, 8172, 8175, 8176
#: clan skills (pledgeSkillTree.xml): skill id -> (item, [(clan level, reputation) of each skill level])
SKILLS: dict[int, tuple[int, list[tuple[int, int]]]] = {
    391: (TOMBSTONE, [(5, 0)]),  # Clan Imperium
    373: (EGG, [(5, 1500), (7, 6900)]),  # Clan Lifeblood
    379: (ESSENCE, [(5, 1500), (7, 6900)]),  # Clan Magic Protection
    370: (EGG, [(5, 1500), (7, 6900)]),  # Clan Vitality
    377: (EGG, [(6, 3000), (7, 6500), (8, 13000)]),  # Clan Aegis
    376: (HEART, [(6, 3000), (7, 6500), (8, 13000)]),  # Clan Might
    374: (NUCLEUS, [(6, 2600), (8, 13000)]),  # Clan Morale
    383: (HEART, [(6, 2100), (8, 12000)]),  # Clan Shield Defense
    371: (NUCLEUS, [(6, 2100), (7, 5600), (8, 12000)]),  # Clan Spirit
    384: (TOMBSTONE, [(7, 5100), (8, 12000)]),  # Clan Cyclonic Resistance
    386: (TOMBSTONE, [(7, 5100), (8, 12000)]),  # Clan Fortitude
    387: (TOMBSTONE, [(7, 5100), (8, 12000)]),  # Clan Freedom
    380: (MORI, [(7, 5600), (8, 12000)]),  # Clan Guidance
    390: (CRADLE, [(7, 6900), (8, 14000)]),  # Clan Luck
    385: (TOMBSTONE, [(7, 5100), (8, 12000)]),  # Clan Magmatic Resistance
    388: (TOMBSTONE, [(7, 5100), (8, 12000)]),  # Clan Vigilance
    382: (MORI, [(7, 5100), (8, 12000)]),  # Clan Withstand-Attack
    381: (MORI, [(8, 12000)]),  # Clan Agility
    375: (ESSENCE, [(8, 11700)]),  # Clan Clarity
    378: (ESSENCE, [(8, 11700)]),  # Clan Empowerment
    372: (ESSENCE, [(8, 11700)]),  # Clan Essence
    389: (CRADLE, [(8, 11400)]),  # Clan March
}
#: AcquireSkillType.PLEDGE
PLEDGE_SKILL = 2


def item_count_of(item: int) -> int:
    """How many of a raid material a clan skill takes."""
    return 1 if item in (TOMBSTONE, CRADLE) else 10


#: the refusal when no village master was found or reached (often a late answer of the knowledge service)
NO_MASTER = "no village master in reach"

class ClanOffice:
    """The clan's steps at a village master."""

    def __init__(self, session: Session, traveller: Traveller, talker: Talker):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        #: why the last step was not done
        self.refusal = ""

    # ------------------------------------------------------------------
    # What things cost
    # ------------------------------------------------------------------

    def missing(self, state: ClanState, bank_adena: int = 0, bank_items: dict[int, int] | None = None) -> dict:
        """
        What raising the clan by one level still lacks: ``sp``, ``adena`` (the leader's own plus what it can take from
        the clan's warehouse), ``item`` (its id; ``quest`` names the quest that gives it; one in the clan's warehouse
        counts as there), ``reputation``,
        ``members``. Empty: the level can be raised now. ``{"level": 8}`` for a clan at the top.
        """
        s = self.session
        if state.level >= MAX_LEVEL:
            return {"level": MAX_LEVEL}
        cost = LEVELS[state.level + 1]
        out: dict = {}
        sp = int(getattr(s.char, "sp", 0) or 0)
        if sp < cost.sp:
            out["sp"] = cost.sp - sp
        if s.adena + bank_adena < cost.adena:
            out["adena"] = cost.adena - s.adena - bank_adena
        if cost.item and s.item_count(cost.item) < 1 and (bank_items or {}).get(cost.item, 0) < 1:
            out["item"] = cost.item
            if cost.quest:
                out["quest"] = cost.quest
        if state.reputation < cost.reputation:
            out["reputation"] = cost.reputation - state.reputation
        if len(state.members) < cost.members:
            out["members"] = cost.members - len(state.members)
        return out

    def learnable(self, state: ClanState, keep: int = 0) -> list[tuple[int, int, int]]:
        """
        Clan skills the leader can learn now, cheapest first: (skill id, level, reputation). ``keep``: reputation
        that must stay (for the next clan level).
        """
        s = self.session
        out = []
        for skill_id, (item, levels) in SKILLS.items():
            have = state.skills.get(skill_id, 0)
            if have >= len(levels):
                continue
            clan_level, reputation = levels[have]
            if state.level >= clan_level and state.reputation - reputation >= keep \
                    and s.item_count(item) >= item_count_of(item):
                out.append((skill_id, have + 1, reputation))
        return sorted(out, key=lambda row: row[2])

    def master(self) -> int | None:
        """The village master to go to: one of the area, else the easiest to reach."""
        return self.traveller.nearest(CLAN_MASTERS) or self.traveller.nearest_anywhere(CLAN_MASTERS)

    # ------------------------------------------------------------------
    # The dialogs
    # ------------------------------------------------------------------

    def _page(self, *path: str):
        """Go to a village master, open its "Clan" page and follow ``path`` (patterns of the links to click)."""
        self.refusal = ""
        npc_id = self.master()
        dialog = self.traveller.visit(npc_id) if npc_id is not None else None
        if dialog is None:
            self.refusal = NO_MASTER
            return None
        for pattern in (r"Script ClanMaster$", *path):
            link = self.talker.choose(dialog, pattern)
            if link is None:
                self.refusal = f"no link {pattern} at {self.session.knowledge.npc_name(npc_id)}"
                log.warning("Clan office: %s", self.refusal)
                return None
            dialog = self.talker.follow(link)
        return dialog

    def _press(self, dialog, button: str, done, values: dict | None = None, timeout: float = 6.0) -> bool:
        """Press ``button`` of the form (typing ``values`` first) and wait until ``done()``."""
        link = self.talker.button(dialog, button) or self.talker.choose(dialog, button)  # some forms end in a link
        if link is None:
            self.refusal = self.refusal or f"no button {button}"
            return False
        if values:
            self.talker.submit(link, values, expect=done, timeout=timeout)
        else:
            self.talker.follow(link, expect=done, timeout=timeout)
        return bool(done())

    def create(self, name: str) -> bool:
        """Found the clan ``name`` (the character is level 10 or higher, in no clan, with no waiting time left)."""
        s = self.session
        if s.char.level < FOUNDER_LEVEL or s.clan.in_clan:
            self.refusal = "level below 10" if s.char.level < FOUNDER_LEVEL else "already in a clan"
            return False
        dialog = self._page(r"9000-02\.htm")
        ok = self._press(dialog, r"create_clan", lambda: s.clan.in_clan and bool(s.clan.listed_at), {"name": name})
        if not ok:
            self.refusal = self.refusal or "the server did not found the clan (the name is taken, or a waiting time)"
        log.info("Clan %s: %s", name, "founded" if ok else self.refusal)
        return ok

    def level_up(self) -> bool:
        """Raise the clan's level (the leader carries what it costs)."""
        s = self.session
        level = s.clan.level
        dialog = self._page(r"9000-03\.htm")
        ok = self._press(dialog, r"increase_clan_level", lambda: s.clan.level > level)
        if not ok:
            self.refusal = self.refusal or "the server did not raise the level"
        log.info("Clan level %d -> %d: %s", level, s.clan.level, "done" if ok else self.refusal)
        return ok

    def learn(self, skill_id: int, level: int) -> bool:
        """Learn a clan skill (the leader; reputation and the raid materials are taken)."""
        s = self.session
        asked = time.time()
        self._page()
        dialog = s.dialog
        link = self.talker.choose(dialog, r"learn_clan_skills")
        if link is None:
            self.refusal = self.refusal or "no clan skills offered"
            return False
        self.talker.follow(link, expect=lambda: (s.skill_list or {}).get("received", 0.0) >= asked
                           or (s.dialog is not None and s.dialog.received >= asked and s.dialog is not dialog))
        offered = s.skill_list if s.skill_list and s.skill_list.get("received", 0.0) >= asked else None
        if offered is None or not any(row["id"] == skill_id and row["level"] == level for row in offered["skills"]):
            self.refusal = "the skill is not offered"
            return False
        s.transact(packets.build_request_acquire_skill(skill_id, level, PLEDGE_SKILL))
        ok = s.wait_until(lambda: s.clan.skills.get(skill_id, 0) >= level, 6.0)
        if not ok:
            self.refusal = "the server did not teach the skill"
        return ok

    def found_academy(self, name: str) -> bool:
        """Found the clan's academy (clan level 5; free)."""
        s = self.session
        dialog = self._page(r"9000-12\.htm", r"9000-12a\.htm")
        ok = self._press(dialog, r"create_academy", lambda: packets.PLEDGE_ACADEMY in s.clan.units, {"name": name})
        if not ok:
            self.refusal = self.refusal or "the server did not found the academy"
        return ok

    def found_unit(self, name: str, leader: str, knights: bool = False) -> bool:
        """Found a royal guard (clan level 6) or an order of knights (level 7) under the member ``leader``."""
        s = self.session
        units = packets.PLEDGE_KNIGHTS if knights else packets.PLEDGE_ROYAL_GUARDS
        before = sum(1 for unit in units if unit in s.clan.units)
        page = (r"9000-14\.htm", r"9000-14a\.htm") if knights else (r"9000-13\.htm", r"9000-13a\.htm")
        dialog = self._page(*page)
        button = r"create_knight" if knights else r"create_royal"
        ok = self._press(dialog, button, lambda: sum(1 for unit in units if unit in s.clan.units) > before,
                         {"name": name, "lname": leader})
        if not ok:
            self.refusal = self.refusal or "the server did not found the unit"
        return ok

    def found_alliance(self, name: str) -> bool:
        """Found an alliance (the leader of a clan of level 5 or higher that is in none)."""
        s = self.session
        self.refusal = ""
        npc_id = self.master()
        dialog = self.traveller.visit(npc_id) if npc_id is not None else None
        for pattern in (r"Script AllianceMaster$", r"create|found|9001-02"):
            link = self.talker.choose(dialog, pattern)
            if link is None:
                self.refusal = f"no alliance page ({pattern})"
                return False
            dialog = self.talker.follow(link)
        # the server tells of it in the UserInfo alone: the clan's own data are asked for after it
        ok = self._press(dialog, r"create_ally", lambda: bool(s.char.ally_id or s.clan.ally_id), {"name": name})
        if ok and not s.clan.ally_name:
            s.send(packets.build_request_pledge_member_list())
            s.wait_until(lambda: bool(s.clan.ally_name), 4.0)
        log.info("Alliance %s: %s", name, "founded" if ok else "not founded")
        if not ok:
            self.refusal = self.refusal or "the server did not found the alliance"
        return ok
