"""
The first class change: the class's test quest from level 19, then the grand master at level 20.

Each quest is a function from its state (the cond and what is in the bag) to the next thing to do, taken from the
quest scripts (``Q00401`` - ``Q00418``). So a character goes on from wherever it is: after a death, a restart, or with half
of the items hunted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from typing import Callable

from .dialog import Talker
from .hunting import Hunter
from .journal import recorded
from .knowledge import Point
from .quests import QuestRunner
from .regions import FISTS, weapon_kind
from .session import Session
from .travel import Traveller

log = logging.getLogger(__name__)

QUEST_LEVEL, CHANGE_LEVEL = 19, 20
#: a monster the quest calls is there at once
CALLED_S = 240.0


@dataclass(frozen=True)
class Talk:
    """Talk to an NPC about the quest; ``prefer``: the events to choose where a page offers several."""

    npc_id: int
    prefer: tuple[str, ...] = ()


@dataclass(frozen=True)
class Hunt:
    """
    Kill ``monsters`` until ``count`` of ``item`` are carried, with ``weapon`` in hand when the quest wants it.
    ``spoil``: the monsters that count only when the character spoiled them.
    """

    monsters: tuple[int, ...]
    item: int
    count: int
    weapon: int = 0
    spoil: tuple[int, ...] = ()


@dataclass(frozen=True)
class Fight:
    """
    Kill one of ``monsters`` beside an NPC, which the quest calls there: no spawn of them is known. ``call``: a talk
    with the NPC calls them (each time), else they stand there since an earlier step.
    """

    npc_id: int
    monsters: tuple[int, ...]
    call: bool = False


Step = Talk | Hunt | Fight
Has = Callable[[int], int]


def warrior(cond: int, has: Has) -> Step:
    auron, simplon = 30010, 30253
    if cond == 2 and has(1140) < 10:
        return Hunt((20035, 20042), 1140, 10)
    if cond == 5 and has(1144) < 20:  # only kills with the mended sword count
        return Hunt((20038, 20043), 1144, 20, weapon=1142)
    return Talk(simplon if cond in (1, 2, 3) else auron)


def knight(cond: int, has: Has) -> Step:
    """Three of the six coins are enough; those of Gludio and Gludin are near each other."""
    # (who gives the task and the coin, the coin, the mark of the task, the monsters, their item, how many)
    tasks = ((30332, 1162, 1168, (20775,), 1169, 10), (30289, 1163, 1170, (27024,), 1171, 12),
             (30379, 1164, 1172, (20038, 20043, 20050), 1173, 20))
    for npc, coin, mark, monsters, item, count in tasks:
        if has(coin):
            continue
        return Hunt(monsters, item, count) if has(mark) and has(item) < count else Talk(npc)
    return Talk(30417, prefer=("30417-13.htm", "30417-14.htm"))  # finish; the first link goes on for more coins


def rogue(cond: int, has: Has) -> Step:
    bezique, neti, dagger = 30379, 30425, 1182
    if cond == 2 and has(1183) < 10:
        return Hunt((20035, 20042, 20045, 20051, 20054, 20060), 1183, 10, weapon=dagger)
    if cond == 5:
        missing = next((i for i in (1186, 1187, 1188, 1189) if not has(i)), 0)
        if missing:
            return Hunt((27038,), missing, 1, weapon=dagger)
    return Talk(neti if cond in (1, 2, 3) else bezique)


def wizard(cond: int, has: Has) -> Step:
    parina, snake, lizardman, salamander, sylph, undine = 30391, 30409, 30410, 30411, 30412, 30413
    if cond == 2:
        return Hunt((20359,), 1281, 1)
    if cond == 8:
        return Hunt((27030,), 1287, 2)
    if cond == 11:
        return Hunt((20021,), 1290, 1)
    return Talk({1: salamander, 3: salamander, 4: sylph, 5: lizardman, 6: sylph, 7: undine, 9: undine, 10: snake,
                 12: snake}.get(cond, parina))


def cleric(cond: int, has: Has) -> Step:
    zigaunt, simplon, praga, vivyan, lionel, gallint = 30022, 30253, 30333, 30030, 30408, 30017
    if cond == 1:
        if not has(1195):
            return Talk(simplon)
        if not has(1194):
            return Talk(vivyan)
        if has(1199) and not has(1198):
            return Hunt((20029, 20026), 1198, 1)
        return Talk(praga)
    return Talk({3: lionel, 4: gallint, 5: lionel}.get(cond, zigaunt))


def elven_knight(cond: int, has: Has) -> Step:
    if cond == 1:
        return Hunt((20035, 20042, 20045, 20051, 20054, 20060), 1205, 20)
    if cond == 4:
        return Hunt((20782,), 1206, 20)
    return Talk(30317 if cond in (3, 5) else 30327)  # Kluto, Sorius


def elven_scout(cond: int, has: Has) -> Step:
    reisa, moretti, prias = 30328, 30337, 30426
    if cond == 2:  # each patrol has the next piece of the torn letter
        missing = next((i for i in (1208, 1209, 1210, 1211) if not has(i)), 0)
        if missing:
            return Hunt((20053,), missing, 1)
    if cond == 5:
        return Hunt((27031,), 1293, 1)
    return Talk(prias if cond in (4, 6) else reisa if cond == 8 else moretti)


def elven_wizard(cond: int, has: Has) -> Step:
    """Three gems, one after the other, all under cond 1: what is in the bag says how far each is."""
    rosella = 30414
    # (the gem, Rosella's gift for its keeper, the keeper, the keeper's charm, the monster, its item, how many, her event)
    gems = ((1220, 1218, 30157, 1272, 20466, 1219, 5, "30414-07.htm"),
            (1221, 1222, 30371, 1273, 20019, 1223, 5, "30414-14.htm"),
            (1226, 1224, 30423, 1274, 20047, 1225, 2, "30414-18.htm"))
    for _, gift, keeper, charm, monster, item, count, _ in gems:
        if has(gift):
            return Talk(keeper)
        if has(charm):
            return Hunt((monster,), item, count) if has(item) < count else Talk(keeper)
    return Talk(rosella, prefer=tuple(event for gem, *_, event in gems if not has(gem))[:1])


def palus_knight(cond: int, has: Has) -> Step:
    virgil, kalinta = 30329, 30422
    if cond == 1:
        return Hunt((20049,), 1238, 13)
    if cond == 4:
        return Hunt((20038,), 1241, 1) if not has(1241) else Hunt((20043,), 1242, 5)
    return Talk(kalinta if cond in (3, 5) else virgil)


def assassin(cond: int, has: Has) -> Step:
    triskel, arkenia, leikan = 30416, 30419, 30382
    if cond == 3:
        return Hunt((20369,), 1248, 10)
    if cond == 5:
        return Hunt((27036,), 1250, 1)
    if cond in (1, 6):
        return Talk(arkenia, prefer=("30419-05.htm",))
    return Talk(leikan if cond in (2, 4) else triskel)


def dark_wizard(cond: int, has: Has) -> Step:
    """Three seeds, all under cond 1; Arkenia lives beside Varika, so her errand is taken first and done last."""
    varika, charkeren, annika, arkenia = 30421, 30415, 30418, 30419
    if not has(1256) and not has(1279):
        return Talk(arkenia)
    # (who has the seed, the seed, the mark of the errand, the monsters, their item, how many)
    for npc, seed, mark, monsters, item, count in ((annika, 1255, 1278, (20022, 20517, 20518), 1259, 2),
                                                   (charkeren, 1253, 1277, (20015,), 1257, 3),
                                                   (arkenia, 1256, 1279, (20045,), 1260, 3)):
        if not has(seed):
            return Hunt(monsters, item, count) if has(mark) and has(item) < count else Talk(npc)
    return Talk(varika)


def orc_raider(cond: int, has: Has) -> Step:
    karukia, kasman = 30570, 30501
    if cond == 1:  # a Kuruka Ratman Leader comes after some of the goblins
        return Hunt((20320, 27045), 1580, 10)
    if cond == 3:
        return Hunt((27054,), 1591, 2)
    # of the two ways the one to Gludin, where the class is changed as well: the other's Timora Orcs have two spawns only
    return Talk(kasman if cond == 4 else karukia, prefer=("30570-07a.htm",))


def monk(cond: int, has: Has) -> Step:
    """The quest is over at once when one of its monsters falls to a weapon other than fists (``Profession.fights_with``)."""
    gantaki, rosheek, kasman, toruku = 30587, 30590, 30501, 30591
    pouches = {2: (20479, 1600), 4: (20478, 1601), 6: (20415, 1602)}
    if cond in pouches:  # the fifth is put into the pouch with the others: the cond says when it is full
        monster, item = pouches[cond]
        return Hunt((monster,), item, 5)
    if cond == 11:
        for monster, item in ((20014, 1612), (20359, 1610), (20017, 1609), (20024, 1611)):
            if has(item) < 3:
                return Hunt((monster,), item, 3)
    if cond in (1, 3, 5, 7):
        return Talk(rosheek)
    if cond in (10, 12):
        return Talk(toruku)
    # of the two ways that by Prefect Kasman: a talk with Khavatari Aren that breaks off at cond 19 cannot be taken up
    return Talk(kasman if cond in (9, 13) else gantaki, prefer=("30587-09a.htm",))


def orc_shaman(cond: int, has: Has) -> Step:
    tataru, hestui, umos, duda_mara = 30585, 30592, 30502, 30593
    if cond == 1:
        for monster, item in ((20479, 1617), (20478, 1618), (20415, 1619)):
            if not has(item):
                return Hunt((monster,), item, 1)
    if cond == 6:
        return Hunt((20335,), 1625, 3)
    if cond == 9:  # the Durka Spirit comes after six to nine spiders
        return Hunt((20038, 20043, 27056), 1628, 1)
    if cond in (8, 10):
        return Talk(duda_mara)
    if cond == 3:
        return Talk(hestui)
    # of the two ways the one to Umos in Gludin, where the class is changed as well
    return Talk(umos if cond in (5, 7, 11) else tataru, prefer=("30585-11b.htm",))


def oracle(cond: int, has: Has) -> Step:
    manuel, allana, perrin = 30293, 30424, 30428
    if cond == 2:  # the lizardmen come when she has told her story
        return Fight(allana, (27032, 27033, 27034))
    if cond == 4:
        return Fight(perrin, (27035,), call=True)
    if cond in (1, 3, 6):
        return Talk(allana, prefer=("spawn_lizards", "30424-08.htm"))
    return Talk(perrin if cond == 5 else manuel)


def shillien_oracle(cond: int, has: Has) -> Step:
    sidra, adonius, talbot = 30330, 30375, 30377
    if cond == 2:
        return Hunt((20776,), 1264, 5)
    if cond == 5:
        return Hunt((20457, 20458, 20514, 20515), 1268, 10)
    return Talk({1: talbot, 3: talbot, 4: adonius, 6: adonius}.get(cond, sidra))


def scavenger(cond: int, has: Has) -> Step:
    mion, toma, yasheni = 30519, 30556, 31958
    if cond in (2, 3):
        # errands for Mion until Mion trusts the character: a thing to bring to its buyer, the pay back to Mion
        buyer = next((npc for item, npc in ((1647, 30525), (1648, 30517), (1649, 30538)) if has(item)), None)
        return Talk(buyer) if buyer else Talk(mion)
    if cond == 5 and has(1655) < 5:  # a Honey Bear comes after some twenty Hunter Bears
        return Hunt((20777, 27058), 1655, 5, spoil=(27058,))
    if cond == 7 and has(1656) < 20:
        return Hunt((20403, 20508), 1656, 20, spoil=(20403, 20508))
    if cond in (9, 10, 11):
        return Talk(30557 if cond == 10 else 30316)
    if cond == 12:
        return Talk(yasheni)
    # of the two buyers Toma names the near one, in Schuttgart, is one teleport away; the other sends to Giran and back
    return Talk(mion) if cond == 1 else Talk(toma, prefer=("30556-06b.htm",))


def artisan(cond: int, has: Has) -> Step:
    silvera, kluto, pinter = 30527, 30317, 30298
    if cond == 1:
        return Hunt((20389,), 1636, 10) if has(1636) < 10 else Hunt((20390,), 1637, 2)
    if cond == 5:
        return Hunt((20017,), 1640, 1)
    if cond in (4, 6):
        return Talk(pinter)
    if cond in (3, 7):
        return Talk(kluto, prefer=("30317-10.htm",))
    return Talk(silvera, prefer=("30527-08a.htm",))


@dataclass(frozen=True)
class Profession:
    """A first class: its test quest and who changes the class for the proof of it."""

    class_id: int
    name: str
    base: int
    quest_id: int
    start_npc: int
    proof: int
    script: str
    masters: tuple[int, ...]
    plan: Callable[[int, Has], Step] = field(compare=False)
    #: what the master's script calls the change by, "": the class id
    change: str = ""
    #: the kind of weapon it fights with from its quest on, when the quest counts no other ("": any)
    fights_with: str = ""


_FIGHTER = ("ElfHumanFighterChange1", (30373, 30288, 30066))
_MYSTIC = ("ElfHumanWizardChange1", (30037, 30289, 30070))
_DARK = ("DarkElfChange1", (30290, 30297, 30462))
_ORC = ("OrcChange1", (30500, 30505, 30508, 32097))
PROFESSIONS = {p.class_id: p for p in (
    Profession(1, "Warrior", 0, 401, 30010, 1145, *_FIGHTER, warrior),
    Profession(4, "Human Knight", 0, 402, 30417, 1161, *_FIGHTER, knight),
    Profession(7, "Rogue", 0, 403, 30379, 1190, *_FIGHTER, rogue),
    Profession(11, "Human Wizard", 10, 404, 30391, 1292, *_MYSTIC, wizard),
    Profession(15, "Cleric", 10, 405, 30022, 1201, *_MYSTIC, cleric),
    Profession(19, "Elven Knight", 18, 406, 30327, 1204, *_FIGHTER, elven_knight),
    Profession(22, "Elven Scout", 18, 407, 30328, 1217, *_FIGHTER, elven_scout),
    Profession(26, "Elven Wizard", 25, 408, 30414, 1230, *_MYSTIC, elven_wizard),
    Profession(29, "Elven Oracle", 25, 409, 30293, 1235, *_MYSTIC, oracle),
    Profession(32, "Palus Knight", 31, 410, 30329, 1244, *_DARK, palus_knight, change="0"),
    Profession(35, "Assassin", 31, 411, 30416, 1252, *_DARK, assassin, change="1"),
    Profession(39, "Dark Wizard", 38, 412, 30421, 1261, *_DARK, dark_wizard, change="2"),
    Profession(42, "Shillien Oracle", 38, 413, 30330, 1270, *_DARK, shillien_oracle, change="3"),
    Profession(45, "Orc Raider", 44, 414, 30570, 1592, *_ORC, orc_raider),
    Profession(47, "Monk", 44, 415, 30587, 1615, *_ORC, monk, fights_with=FISTS),
    Profession(50, "Orc Shaman", 49, 416, 30585, 1631, *_ORC, orc_shaman),
    Profession(54, "Scavenger", 53, 417, 30524, 1642, "DwarfWarehouseChange1", (30498, 30503, 30594, 32092), scavenger),
    Profession(56, "Artisan", 53, 418, 30527, 1635, "DwarfBlacksmithChange1", (30499, 30504, 30595, 32093), artisan),
)}


def choices(class_id: int) -> list[Profession]:
    """The first classes a starting class may take by itself."""
    return [p for p in PROFESSIONS.values() if p.base == class_id]


class Career:
    """Takes the character through its test quest and the class change."""

    def __init__(self, session: Session, profession: Profession, quests: QuestRunner, hunter: Hunter,
                 traveller: Traveller, talker: Talker):
        self.session = session
        self.profession = profession
        self.quests = quests
        self.hunter = hunter
        self.traveller = traveller
        self.talker = talker

    def has_proof(self) -> bool:
        return self.session.item_count(self.profession.proof) > 0

    def favourite(self) -> str:
        """The kind of weapon it goes for whatever else it carries (:attr:`.gear.GearRater.favourite`), "": any."""
        s, p = self.session, self.profession
        begun = s.char.level >= QUEST_LEVEL or p.quest_id in s.quests
        return p.fights_with if s.char.class_id == p.base and begun else ""

    def due(self) -> bool:
        s = self.session
        if s.char.class_id != self.profession.base:
            return False
        if self.has_proof():
            return s.char.level >= CHANGE_LEVEL
        if self.profession.fights_with and not self._armed():
            return False  # the first kill with another weapon would end the quest: it buys one first
        # once taken it goes on even when a death cost the level
        return s.char.level >= QUEST_LEVEL or self.profession.quest_id in s.quests

    def _armed(self) -> bool:
        """The weapon in hand is of the kind the quest counts."""
        rows = (self.session.knowledge.item(i["item_id"]) for i in self.session.char.items if i.get("equipped"))
        return any(row is not None and row["type"] == "Weapon" and weapon_kind(row) == self.profession.fights_with
                   for row in rows)

    def next_step(self) -> Step | None:
        """What the quest wants now; ``None`` when it is not started."""
        cond = self.session.quests.get(self.profession.quest_id)
        return None if cond is None else self.profession.plan(cond, self.session.item_count)

    def fare(self) -> int | None:
        """What it costs to get to whom the quest sends it next; ``None``: more than there is, it takes some saving."""
        s, step = self.session, self.next_step() or Talk(self.profession.start_npc)
        spawn = s.knowledge.nearest_spawn(step.npc_id, *s.position[:2]) if isinstance(step, (Talk, Fight)) else None
        return 0 if spawn is None else self.traveller.fare(spawn)

    @recorded("class_quest", lambda self: {"quest": self.profession.quest_id, "step": repr(self.next_step()),
                                           "cond": self.session.quests.get(self.profession.quest_id)})
    def advance(self) -> bool:
        """Do the next step of the quest; whether it moved on (the cond, the quest items or the proof)."""
        s, runner, quest_id = self.session, self.quests, self.profession.quest_id
        facts = runner.book.facts(quest_id)
        runner.refresh()
        step = self.next_step() or Talk(self.profession.start_npc)
        before = self._mark(facts)
        log.info("[%s] cond %s: %s", facts.name, s.quests.get(quest_id), step)
        if isinstance(step, Talk):
            if not self._go_to(step.npc_id):
                return False
            runner.advance(step.npc_id, facts, prefer=step.prefer)
            s.idle(0.5)
        elif isinstance(step, Fight):
            self._fight(step, facts)
            runner.refresh()
        else:
            self._hunt(step, facts)
            runner.refresh()
        return self._mark(facts) != before

    def _go_to(self, npc_id: int) -> bool:
        self.quests.area = None
        return self.traveller.go_to_npc(npc_id)

    def _mark(self, facts) -> tuple:
        s = self.session
        return s.quests.get(facts.id), self.has_proof(), tuple(s.item_count(i) for i in facts.quest_items)

    def weapon(self) -> int:
        """The weapon the next step wants in hand, 0: any. Whoever calls :meth:`advance` takes it in hand before."""
        step = self.next_step()
        return step.weapon if isinstance(step, Hunt) else 0

    def _hunt(self, step: Hunt, facts) -> None:
        s = self.session
        area = self.hunter.go_to_monsters(step.monsters)
        if area is None:
            return
        self.traveller.scope, self.quests.area = None, area
        result = self.quests.hunt_spread(replace(facts, kill_npcs=list(step.monsters)), timeout=1200, spoil=step.spoil,
                                         until=lambda: s.item_count(step.item) >= step.count, max_deaths=3)
        log.info("[%s] %d of %d %s: %s", facts.name, s.item_count(step.item), step.count,
                 s.knowledge.item_name(step.item), result)

    def _fight(self, step: Fight, facts) -> None:
        s = self.session
        if not self._go_to(step.npc_id):
            return
        cond = s.quests.get(facts.id)
        if step.call:
            self.quests.advance(step.npc_id, facts)
        result = self.hunter.hunt(Point(*map(int, s.position)), until=lambda: s.quests.get(facts.id) != cond,
                                  monsters=set(step.monsters), timeout=CALLED_S, max_deaths=1)
        log.info("[%s] %s beside %s: %s", facts.name, [s.knowledge.npc_name(m) for m in step.monsters],
                 s.knowledge.npc_name(step.npc_id), result)

    @recorded("class_change", lambda self: {"to": self.profession.name, "level": self.session.char.level})
    def change(self) -> bool:
        """Take the proof to the nearest grand master and change the class."""
        s, p, talker = self.session, self.profession, self.talker
        master = self.traveller.nearest_anywhere(p.masters)
        if master is None or not self._go_to(master):
            return False
        dialog = self.traveller.visit(master)
        # the script's page, the page of the class, the change itself
        for pattern in (rf"Script {p.script}$", rf"(^|\s){p.name}s?\W*$", rf"Script {p.script} {p.change or p.class_id}$"):
            link = talker.choose(dialog, pattern)
            if link is None:
                log.warning("%s has no link %s: %s", s.knowledge.npc_name(master), pattern,
                            [(lk.text, lk.command) for lk in (dialog.links if dialog else [])])
                return False
            dialog = talker.follow(link)
        changed = s.wait_until(lambda: s.char.class_id == p.class_id, 5.0)
        if changed:
            log.info("Class changed to %s at level %d", p.name, s.char.level)
            s.encoder.bind_character(s.char)
        return changed
