"""
Quests through the NPC dialogs. The facts come from the quest table (``l2jc6_quests``): the start and talk NPCs,
the monsters, the quest items and, from the script, which dialog event starts the quest (the event after which the
script calls ``startQuest()``). What to do in which order is scripted per quest in :data:`PLANS`.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, replace
from functools import cached_property

from l2_client import packets

from .combat import HuntResult
from .deadly import DEATHS
from .dialog import Talker, html_text
from .hunting import Hunter
from .knowledge import Area, Point
from .questneeds import FRUITLESS, FRUITLESS_UNCOUNTED, Harvest, asked_for, counted_items, outside_items
from .session import Dialog, Link, Session
from .travel import Traveller

log = logging.getLogger(__name__)

#: a quest's hunting ground that gave no kill for this long is left for another of its monsters' spawns
SPOT_S = 180.0
#: the quest's monsters this near a spawn count for it: a lone one is no hunting ground
SPOT_RANGE = 1500.0
#: a quest monster this many levels above the character is left until it is stronger
QUEST_LEVELS = 2
#: so many hunting grounds in a row that could not be reached end the hunt; how near to one counts as there
OUT_OF_REACH, THERE = 3, 2500.0
#: a hunt is not worth starting with less than this left of its time
LEAST_HUNT_S = 30.0
#: players within this radius of a spawn count as hunting there
CROWD_RADIUS = 1500.0

#: the server's answer to a quest's link when the bag is too full: under 80 % of the weight and the slots it wants
BAG_TOO_FULL = 1118

#: links that only close a dialog or go back
_WAYS_OUT = re.compile(r"^\W*(close|go back|back|return|quit|cancel|no)\W*$|\b(refuse|decline|quit)\b", re.I)
_DEAD_ENDS = re.compile(r"\b(close|back|return|quit|cancel|no\b|later)", re.I)


@dataclass
class QuestFacts:
    """The facts of one quest taken from the quest table."""

    id: int
    name: str
    script: str
    start_npcs: list[int]
    talk_npcs: list[int]
    kill_npcs: list[int]
    quest_items: list[int]
    min_level: int
    repeatable: bool
    start_events: list[str]


class QuestBook:
    """The quest table, read through the session's knowledge."""

    def __init__(self, session: Session):
        self.session = session
        self._facts: dict[int, QuestFacts] = {}

    def facts(self, quest_id: int) -> QuestFacts:
        """The quest's facts, kept once read; ``LookupError``: unknown, or the knowledge service gave no answer."""
        if (known := self._facts.get(quest_id)) is not None:
            return known
        q = self.session.knowledge.quest(quest_id)
        if q is None:
            raise LookupError(f"quest {quest_id}: not in the reference (or the reference is unavailable)")
        source = q["source"]
        events = re.findall(r'(?:equals(?:IgnoreCase)?\("([^"]+)"\)|case\s+"([^"]+)"\s*:)[^{}]*?\{?[^{}]*?startQuest',
                            source, re.S)
        facts = self._facts[quest_id] = QuestFacts(
            int(q["id"]), q["name"], q["script"], [int(x) for x in q["start_npcs"]], [int(x) for x in q["talk_npcs"]],
            [int(x) for x in q["kill_npcs"]], [int(x) for x in q["quest_items"]],
            int(q["min_level"]) if q["min_level"] == q["min_level"] else 1, bool(q["repeatable"]),
            [a or b for a, b in events])
        return facts


class QuestRunner:
    """Starts and advances quests through dialogs and hunts their items."""

    #: how many levels above the character a quest's monster may be (the career's quests have no weaker ones)
    levels = QUEST_LEVELS
    #: a hunt with company: at the place with the most of the monsters
    fullest = False

    def __init__(self, session: Session, traveller: Traveller, talker: Talker, hunter: Hunter):
        self.session = session
        self.traveller = traveller
        self.talker = talker
        self.hunter = hunter
        #: the quests' NPCs and monsters are looked for in here (``None``: anywhere)
        self.area: Area | None = None
        #: spawns no way was found to: left alone from then on
        self._unreachable: set[Point] = set()
        self.book = QuestBook(session)
        #: {quest id: kills since the last quest item}: the character puts the one it keeps between runs here
        self.fruitless: dict[str, int] = {}
        #: {quest id: [seconds hunted, quest items got]}, kept as well
        self.pace: dict[str, list[float]] = {}
        #: quest id -> the items (and how many) its NPC asked for that the character has not got
        self.lacks: dict[int, dict[int, int]] = {}
        self._harvests: dict[int, Harvest] = {}
        #: (NPC, level, the gate the way begins at) -> whether that way is too hard for one alone
        self._hard_ways: dict[tuple[int, int, Point], bool] = {}
        #: why an NPC did not talk of the quest, when the server said it (``open`` sets it)
        self.refusal = ""

    def harvest(self, facts: QuestFacts) -> Harvest:
        """What the quest's monsters gave so far."""
        if facts.id not in self._harvests:
            self._harvests[facts.id] = Harvest(self.session, facts.id, facts.quest_items, facts.kill_npcs,
                                               self.fruitless, self.pace)
        return self._harvests[facts.id]

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------

    def refresh(self, timeout: float = 3.0) -> dict[int, int]:
        """Ask the server for the quest list and return {quest id: cond} of the started quests."""
        s = self.session
        asked = time.time()
        s.send(packets.build_request_quest_list())
        s.wait_until(lambda: s.quests_at >= asked, timeout)
        return s.quests

    def started(self, quest_id: int) -> bool:
        return quest_id in self.session.quests

    # ------------------------------------------------------------------
    # Dialog steps
    # ------------------------------------------------------------------

    def open(self, npc_id: int, facts: QuestFacts | None = None) -> Dialog | None:
        """Talk to ``npc_id`` and open its quest dialog (of ``facts`` when it offers several)."""
        t, asked = self.talker, time.time()
        self.refusal = ""
        dialog = self.traveller.visit(npc_id)
        for _ in range(3):
            if dialog is None:
                return None
            if facts is not None and self._quest_link(dialog, facts) is None and not self._quest_menu(dialog):
                return dialog  # already the quest's own page
            link = (self._quest_link(dialog, facts) if facts else None) or self._quest_menu(dialog)
            if link is None:
                return dialog
            dialog = t.follow(link)
            if dialog is None and any(at >= asked and msg == BAG_TOO_FULL for at, msg in self.session.system_messages):
                self.refusal = "the bag is too full or too heavy for a quest"
                log.info("%s: %s", self.session.knowledge.npc_name(npc_id), self.refusal)
        return dialog

    def advance(self, npc_id: int, facts: QuestFacts, max_links: int = 6, prefer: tuple[str, ...] = ()) -> Dialog | None:
        """
        Talk to ``npc_id`` about the quest and follow its links forward (the start event first, never a dead end)
        until the dialog has no more; return the last dialog. ``prefer``: events to take where a page offers a choice.
        """
        dialog, taken = self.open(npc_id, facts), set()
        for _ in range(max_links):
            link = next((lk for event in prefer for lk in (dialog.links if dialog else []) if lk.command.endswith(event)), None) \
                or self._forward_link(dialog, facts)
            if link is None or link.command in taken:  # an event without a page of its own: not again
                break
            taken.add(link.command)
            dialog = self.talker.follow(link) or dialog
        if dialog is not None:
            log.info("[%s] %s: %s", facts.name, self.session.knowledge.npc_name(npc_id),
                     html_text(dialog.html)[:200].replace("\n", " "))
        self.refresh()
        return dialog

    def _quest_menu(self, dialog: Dialog) -> Link | None:
        return next((lk for lk in dialog.links if re.search(r"_Quest$|^Quest$|^Script$", lk.command)
                     or lk.text.strip().lower() == "quest"), None)

    def _quest_link(self, dialog: Dialog, facts: QuestFacts | None) -> Link | None:
        if facts is None:
            return None
        return next((lk for lk in dialog.links if facts.script in lk.command and not re.search(r"\.htm", lk.command)
                     or lk.text.strip().lower().startswith(facts.name.lower())), None)

    def _forward_link(self, dialog: Dialog | None, facts: QuestFacts) -> Link | None:
        if dialog is None or not dialog.links:
            return None
        links = [lk for lk in dialog.links if not _DEAD_ENDS.search(lk.text)]
        for event in facts.start_events:
            for lk in links:
                if event in lk.command:
                    return lk
        def own(candidates: list[Link]) -> list[Link]:
            return [lk for lk in candidates if facts.script in lk.command or re.search(r"\d{5}-\d+\w*\.htm", lk.command)]

        # a page whose only way on reads like a way out ("I shall return!") is followed all the same
        ways = own(links) or own([lk for lk in dialog.links if not _WAYS_OUT.search(lk.text)])
        return ways[0] if ways else None

    # ------------------------------------------------------------------
    # Hunting for quest items
    # ------------------------------------------------------------------

    def hunt_items(self, facts: QuestFacts, item_id: int, count: int, timeout: float = 3600.0,
                   stop=lambda: False) -> bool:
        """Kill the quest's monsters near their nearest spawn until ``count`` of ``item_id`` are in the bag."""
        s = self.session
        spawns = [p for m in facts.kill_npcs for p in s.knowledge.spawn_points(m, self.area)]
        if not spawns:
            log.warning("[%s] no spawn of its monsters %s known", facts.name, facts.kill_npcs)
            return False
        log.info("[%s] hunting %s for %d x %s", facts.name, [s.knowledge.npc_name(m) for m in facts.kill_npcs],
                 count, s.knowledge.item_name(item_id))
        result = self.hunt_spread(facts, until=lambda: s.item_count(item_id) >= count or stop(), timeout=timeout,
                                  max_deaths=5)
        log.info("[%s] hunt: %s, %d/%d", facts.name, result, s.item_count(item_id), count)
        return s.item_count(item_id) >= count

    def hunt_spread(self, facts: QuestFacts, until, timeout: float, max_deaths: int = 5,
                    spot_s: float = SPOT_S, spoil: tuple[int, ...] = (), wanted=None, levels: int = 0,
                    fullest: bool = False) -> HuntResult:
        """
        :meth:`_hunt_spread`; ``fullest``: with company, so at the place with the most of the monsters; ``levels``:
        others wait for this hunt, so monsters up to so many levels above the character will do, and its deaths of late do not send it to weaker ones.
        """
        self.fullest = fullest
        if not levels:
            return self._hunt_spread(facts, until, timeout, max_deaths, spot_s, spoil, wanted)
        before = self.levels, self.hunter.must
        self.levels, self.hunter.must = levels, True
        try:
            return self._hunt_spread(facts, until, timeout, max_deaths, spot_s, spoil, wanted)
        finally:
            self.levels, self.hunter.must = before

    def _hunt_spread(self, facts: QuestFacts, until, timeout: float, max_deaths: int, spot_s: float,
                     spoil: tuple[int, ...], wanted) -> HuntResult:
        """
        Hunt the quest's monsters until ``until()``, moving to another of their spawns when one gave no kill for
        ``spot_s``: dozens of agents on the same quest emptied the few nearest spawns (2-3 monsters each) and the
        last to come waited there 20 minutes for nothing. A spawn is drawn by its monsters, the players already
        there and the way to it. ``wanted()``: the monsters (template ids) still worth it, all of them without it; when
        they change the ground is chosen anew.
        """
        s = self.session
        everything = facts
        hunted = wanted() if wanted is not None else set(facts.kill_npcs)
        facts = replace(facts, kill_npcs=[m for m in facts.kill_npcs if m in hunted]) if wanted is not None else facts
        # taken already (a class quest): with its monsters in camps only, to a camp
        spots = self._spawns(facts) or self._spawns(facts, camps=True)
        if not spots and self.levels > QUEST_LEVELS:  # one that must be done: where stronger ones live too
            spots = self._spawns(facts, camps=True, dangerous=True)
        total = HuntResult(reason="no spawn")
        if not spots:
            return total
        deadline = time.time() + timeout
        tried: set[Point] = set()
        home, missed, patient = None, 0, True

        def turn() -> bool:
            return until() or wanted is not None and wanted() != hunted

        while time.time() < deadline and not until():
            if wanted is not None and (now_wanted := wanted()) != hunted:
                hunted, home = now_wanted, None
                facts = replace(everything, kill_npcs=[m for m in everything.kill_npcs if m in hunted])
                tried.clear()
                # what is left of an ordinary quest lives among too many for one: it waits
                spots = self._spawns(facts) or ([] if self.hunter.alone and not self.hunter.must else self._spawns(facts, camps=True))
                if not spots:
                    total.reason = "no spawn"
                    break
            if home is None:
                left = [sp for sp in spots if sp[0] not in tried] or spots
                if len(left) == len(spots):
                    tried.clear()
                home = self._draw_spot(left)
                log.info("[%s] hunting ground %s (%d monsters, %d players near)", facts.name, home,
                         sum(m for q, m in spots if q.distance(home.x, home.y) <= SPOT_RANGE), s.players_near(home.x, home.y, CROWD_RADIUS))
                if not self.traveller.reach(home, arrive=600, interrupt=until) and not until() \
                        and s.distance(home.x, home.y) > THERE:
                    # hunting where the character happens to stand would find none of them
                    if not self.traveller.interrupted and not s.world.dead:
                        self._unreachable.add(home)
                    spots = [sp for sp in spots if sp[0] != home]
                    home, missed = None, missed + 1
                    if missed >= OUT_OF_REACH or not spots:
                        total.reason = "no way"
                        break
                    continue
                missed = 0
            if deadline - time.time() < LEAST_HUNT_S and not until():
                total.reason = "timeout"  # the way took the rest of the time: not a hunt without a kill
                break
            r = self.hunter.hunt(home, until=turn, monsters=set(facts.kill_npcs),
                                 timeout=min(spot_s, max(deadline - time.time(), 1.0)),
                                 max_deaths=min(max(max_deaths - total.deaths, 1), DEATHS), spoil=set(spoil))
            total.kills += r.kills
            total.deaths += r.deaths
            total.picked += r.picked
            total.left += r.left
            total.refused += r.refused
            total.reason = r.reason
            if r.reason == "deaths" and total.deaths < max_deaths:  # this spawn is too hard: one elsewhere, if any
                spots = [sp for sp in spots if not self.hunter.avoids(sp[0].x, sp[0].y)]
                home = None
                if spots:
                    if s.world.dead:  # to the town first: the way to the next one begins there
                        self.hunter.fighter.revive()
                        self.hunter.fighter.recover()
                    continue
            if r.reason == "no fight" and not r.kills and not self.hunter.must:  # all that is here stands among too many for one
                spots = [sp for sp in spots if sp[0] != home]
                home, patient = None, True
                if not spots:
                    total.reason = "no way"  # the quest waits
                    break
                continue
            if r.reason == "deaths" or r.reason == "done" and (wanted is None or until() or wanted() == hunted):
                break
            if r.reason == "done":
                continue  # enough from these monsters: the others now
            if r.kills:
                patient = True
            elif patient and s.world.target_alive():
                patient = False  # a slow fight (a healer with a mace) goes on, for one more turn
            else:  # nothing here for a while: another spawn
                tried.add(home)
                home, patient = None, True
        if until():
            total.reason = "done"
        return total

    def _spawns(self, facts: QuestFacts, camps: bool = False, dangerous: bool = False) -> list[tuple[Point, int]]:
        """
        (spawn point, monsters there) of the quest's monsters in the area, alike points merged; ``camps``: also those
        where more aggressive monsters live than the character can take; ``dangerous``: and much stronger ones, or
        where the character died.
        """
        k, level = self.session.knowledge, self.session.char.level
        # only monsters the character can take (up to ``levels`` above it), in no aggressive stronger company
        most, ceiling = level + self.levels, getattr(self.hunter, "ceiling", None)
        if ceiling is not None and not self.hunter.must:  # it died alone again and again: this quest waits, or its weaker
            # monsters
            most = min(most, ceiling)
        fit = [m for m in facts.kill_npcs if (npc := k.npc(m)) is not None and int(npc["level"]) <= most]
        found: list[tuple[Point, int]] = []
        for r in k.spawns_of(fit) if fit else ():
            if r["cx"] != r["cx"]:
                continue
            p = Point(int(r["cx"]), int(r["cy"]), int(r["cz"]) if r["cz"] == r["cz"] else 0)
            if p not in self._unreachable and (self.area is None or self.area.contains(p.x, p.y)) \
                    and (dangerous or not self.hunter.avoids(p.x, p.y)):
                found.append((p, int(r["count"] or 1)))
        out: dict[Point, int] = {}
        for (p, count), danger in zip(found, k.dangerous_at([p for p, _ in found], level)):
            if dangerous or not danger:
                out[p] = out.get(p, 0) + count
        clear = set(self.hunter.clear_of_raids(list(out)))
        out = {p: n for p, n in out.items() if p in clear}
        if not camps:
            packed = self.hunter.too_much([(p.x, p.y, p.z) for p in out])
            out = {p: n for (p, n), much in zip(out.items(), packed) if not much}
        if camps or self.hunter.must:
            rim = set(self.hunter.least_packed(list(out)))
            out = {p: n for p, n in out.items() if p in rim}
        return list(out.items())

    def too_hard(self, quest_id: int) -> bool:
        """The quest has monsters to hunt but none the character can take yet, or alone, where they live: later."""
        facts = self.book.facts(quest_id)
        return bool(facts.kill_npcs) and not self._spawns(facts)

    def hard_way(self, quest_id: int, bold: int = 0) -> bool:
        """
        One alone would not get through to one of the quest's NPCs, from the town: later, some levels on. The measure is that
        of the hunting places (``dangerous_at``, :meth:`.hunting.Hunter.too_much`), along the walk and around the NPC.
        ``bold``: so many levels more it trusts itself. 2026-12-29: 25 of the first 37 deaths of a hundred newbies were at the
        letters to Sir Collin Windawood (quests 155 and 6, from level 3 on), whose way leads past werewolves of level 10.
        """
        if not self.hunter.alone:
            return False
        facts = self.book.facts(quest_id)
        gate = self.traveller.town_gate() or Point(*map(int, self.session.position))
        return any(self._hard_to_reach(n, gate, bold) for n in dict.fromkeys((*facts.start_npcs, *facts.talk_npcs)))

    def hard_npc(self, npc_id: int, bold: int = 0) -> bool:
        """:meth:`hard_way` for one NPC only: that of the next step."""
        gate = self.traveller.town_gate() or Point(*map(int, self.session.position))
        return self.hunter.alone and self._hard_to_reach(npc_id, gate, bold)

    def _hard_to_reach(self, npc_id: int, gate: Point, bold: int) -> bool:
        s = self.session
        k, level = s.knowledge, max(s.char.level + bold, 1)
        key = npc_id, level, gate
        if key not in self._hard_ways:
            spawn = k.nearest_spawn(npc_id, gate.x, gate.y, self.traveller.here)
            hard = False
            if spawn is not None:
                hard = any(k.dangerous_at([spawn, *self.traveller.footsteps(spawn, gate)], level)) \
                    or self.hunter.too_much([(spawn.x, spawn.y, spawn.z)], passing=True)[0]
            self._hard_ways[key] = hard
            if hard:
                log.info("The way to %s is too hard at level %d", k.npc_name(npc_id), s.char.level)
        return self._hard_ways[key]

    def _draw_spot(self, spots: list[tuple[Point, int]]) -> Point:
        """A spawn by the monsters around it per player already there, the nearer ones likelier; with company the fullest."""
        s = self.session
        x, y = s.position[:2]
        around = [sum(m for q, m in spots if abs(q.z - p.z) < 500 and q.distance(p.x, p.y) <= SPOT_RANGE) for p, _ in spots]
        if self.fullest:
            return max(zip(around, spots), key=lambda e: (e[0], -e[1][0].distance(x, y)))[1][0]
        weights = [n / (1.0 + s.players_near(p.x, p.y, CROWD_RADIUS)) / (1.0 + p.distance(x, y) / 4000.0)
                   for (p, _), n in zip(spots, around)]
        return random.choices([p for p, _ in spots], weights=weights)[0]

    @cached_property
    def plans(self) -> dict:
        return PLANS


# ----------------------------------------------------------------------
# Plans: what to do for each quest, in order. A step is ("talk", npc id) or ("hunt", item id, count).
# ----------------------------------------------------------------------

PLANS: dict[int, list[tuple]] = {
    # Letters of Love: Darin's letter to Roxxy, her kerchief back, the receipt to Baulro, his potion back.
    1: [("talk", 30048), ("talk", 30006), ("talk", 30048), ("talk", 30033), ("talk", 30048)],
    # Bring Wolf Pelts: 40 pelts from wolves to Lector.
    258: [("talk", 30001), ("hunt", 702, 40), ("talk", 30001)],
    # The Guard is Busy: amulets, necklaces and fangs from orcs and werewolves to Gilbert (10+ for the bonus).
    257: [("talk", 30039), ("hunt_any", (752, 1085, 1086), 10), ("talk", 30039)],
}


def run_plan(runner: QuestRunner, quest_id: int, stop=lambda: False) -> bool:
    """Do the plan of ``quest_id``; ``True`` when its last step was reached, ``False`` also when ``stop()`` ended it."""
    facts = runner.book.facts(quest_id)
    s = runner.session
    if s.char.level < facts.min_level:
        log.info("[%s] needs level %d", facts.name, facts.min_level)
        return False
    active = quest_id in runner.refresh()
    for step in PLANS[quest_id]:
        if stop():
            return False
        if step[0] == "talk":
            if runner.advance(step[1], facts) is None:
                return False
            quests = runner.refresh()
            if active and quest_id not in quests:
                return True  # finished at this talk (the quest was further along than the plan's start)
            active = quest_id in quests
        elif step[0] == "hunt":
            if not runner.hunt_items(facts, step[1], step[2], stop=stop):
                return False
        elif step[0] == "hunt_any":
            items, count = step[1], step[2]
            ok = runner.hunt_spread(facts, until=lambda: sum(s.item_count(i) for i in items) >= count or stop(),
                                    timeout=3600, max_deaths=5)
            if ok.reason != "done":
                return False
    return True


# ----------------------------------------------------------------------
# Quests without a plan: from the quest table alone
# ----------------------------------------------------------------------

def _named_first(npc_ids: list[int], text: str, knowledge, speaker: int | None = None) -> list[int]:
    """
    ``npc_ids`` with those whose name ``text`` (said by ``speaker``) mentions first, the last mentioned first ("I see
    you talked with Sir Collin Windawood! You should now speak back to Gatekeeper Roxxy").
    """
    where = {}
    for n in npc_ids:
        if text and n != speaker:
            hits = [m.start() for m in re.finditer(rf"\b{re.escape(knowledge.npc_name(n))}\b", text, re.I)]
            if hits:
                where[n] = hits[-1]
    named = sorted(where, key=lambda n: -where[n])
    return named + [n for n in npc_ids if n not in where]


def item_targets(facts: QuestFacts, source: str, constants: dict[str, int]) -> dict[int, int]:
    """How many of each quest item the script checks for (``getQuestItemsCount(player, X) >= N``)."""
    return {i: n for i, n in counted_items(source, constants).items() if i in facts.quest_items}


def _note_items(s: Session, quest_id: int, before: dict[int, int], now: dict[int, int], by: str) -> None:
    """Journal the quest items got and handed in: many quests never change their cond while they go well."""
    change = {i: n - before.get(i, 0) for i, n in now.items() if n != before.get(i, 0)}
    if change:
        s.journal.write({"kind": "quest_items", "status": "note", "quest": quest_id, "by": by,
                         "got": {i: n for i, n in change.items() if n > 0},
                         "handed": {i: -n for i, n in change.items() if n < 0}})


def run_generic(runner: QuestRunner, quest_id: int, max_rounds: int = 6, pause=lambda: False,
                stop=lambda: False) -> str:
    """
    A quest without a plan: start it at its start NPC, then by turns talk to its NPCs (the start NPC last) and,
    when no talk moves it on (no new cond, no new item), hunt its monsters for the quest items its script counts.
    ``done`` when it left the quest list, ``refused`` when it did not start (level, race, class), ``paused`` when
    ``pause()`` broke a hunt off (the character needs a shop; the quest goes on later) or ``stop()`` the hunt or the
    round of talks (its party waits), ``lacks`` when its NPC asks for something from outside that is not in the bag
    (``runner.lacks``), ``fruitless`` when its monsters gave nothing for too long, ``slow`` when they
    give too little, ``stuck`` else.
    """
    s = runner.session
    facts = runner.book.facts(quest_id)
    row = s.knowledge.quest(quest_id)
    constants = {c["name"]: int(c["value"]) for c in row["constants"]}
    targets = item_targets(facts, row["source"], constants)
    outside = outside_items(facts.quest_items, row["source"], constants)
    harvest = runner.harvest(facts)
    enough = FRUITLESS if targets else FRUITLESS_UNCOUNTED
    runner.lacks.pop(quest_id, None)
    resumed = quest_id in runner.refresh()  # taken before (e.g. before a restart)
    if not resumed:
        x, y, _ = s.position
        starts = [n for n in facts.start_npcs if s.knowledge.nearest_spawn(n, x, y, runner.area)]
        if not starts:
            return "refused"
        if runner.advance(min(starts, key=lambda n: s.knowledge.nearest_spawn(n, x, y, runner.area).distance(x, y)),
                          facts) is None:
            return "stuck"  # its NPC was not reached: that says nothing about the quest
        if quest_id not in runner.refresh():
            log.info("[%s] did not start", facts.name)
            return "refused"
    talkers = [n for n in facts.talk_npcs if n not in facts.start_npcs] + [n for n in facts.talk_npcs if n in facts.start_npcs]
    said, speaker = "", None  # the last reply: an NPC it names ("go to Gatekeeper Roxxy") is the next to visit
    stale = 0
    while stale < max_rounds:
        quests = runner.refresh()
        if quest_id not in quests:
            return "done"
        cond = quests[quest_id]
        bag = harvest.bag()
        moved, replies = False, []
        # A quest taken before whose counted items are still short: nobody has anything new to say, hunt first.
        # With not one quest item yet the NPC is asked first: it may wait for something, and nothing drops till then.
        short = resumed and any(bag.values()) and any(s.item_count(i) < n for i, n in targets.items())
        remaining = [] if short else list(talkers)
        resumed = False
        while remaining:  # after each talk the NPC its reply names comes next
            if stop():
                return "paused"
            npc_id = _named_first(remaining, said, s.knowledge, speaker)[0]
            remaining.remove(npc_id)
            dialog = runner.advance(npc_id, facts)
            said, speaker = (html_text(dialog.html) if dialog is not None else ""), npc_id
            replies.append(said)
            quests = runner.refresh()
            _note_items(s, quest_id, bag, harvest.bag(), "talk")
            if quest_id not in quests:
                return "done"
            if quests[quest_id] != cond or harvest.bag() != bag:
                moved = True
                break
        if moved:
            stale = 0
            harvest.reset()
            continue
        stale += 1
        missing = asked_for("\n".join(replies), {i: n for i, n in outside.items() if s.item_count(i) < n},
                            s.knowledge.item_name)
        if missing and not any(bag.values()):
            log.info("[%s] its NPC waits for %s", facts.name, {s.knowledge.item_name(i): n for i, n in missing.items()})
            runner.lacks[quest_id] = missing
            return "lacks"
        if facts.kill_npcs and harvest.barren >= enough and replies:
            log.info("[%s] %d kills without a quest item: given up", facts.name, harvest.barren)
            return "fruitless"
        if not facts.kill_npcs and stale >= 2:
            break  # everybody was asked twice and nothing is there to hunt
        if facts.kill_npcs:
            need = {i: n for i, n in targets.items() if s.item_count(i) < n}
            wanted = harvest.wanted(targets)
            if not runner._spawns(replace(facts, kill_npcs=[m for m in facts.kill_npcs if m in wanted])):
                log.info("[%s] its monsters do not live in the area", facts.name)
                return "stuck"
            # the items the script counts, or the cond moving on (kills it counts in its state; the server telling
            # that enough was collected)
            def until(need=need, cond=cond) -> bool:
                return s.quests.get(quest_id, -1) != cond or bool(need) and all(
                    s.item_count(i) >= n for i, n in need.items())

            def over() -> bool:
                harvest.look()
                return until() or harvest.barren >= enough or harvest.slow(targets) or pause() or stop()
            result = runner.hunt_spread(facts, until=over, timeout=1200, max_deaths=3,
                                        wanted=lambda: harvest.wanted(targets))
            _note_items(s, quest_id, bag, harvest.bag(), "hunt")
            log.info("[%s] hunt for %s: %s", facts.name, {s.knowledge.item_name(i): n for i, n in need.items()} or "the cond",
                     result)
            if result.reason == "no way":
                return "stuck"
            if harvest.slow(targets) and not until():
                hunted, got = harvest.pace[harvest.key]
                log.info("[%s] %d quest items in %.0f min: it would take too long", facts.name, got, hunted / 60.0)
                return "slow"
            if (pause() or stop()) and not until():
                return "paused"
    log.info("[%s] no progress after %d rounds", facts.name, stale)
    return "stuck"
