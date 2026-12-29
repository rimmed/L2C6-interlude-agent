"""
What a quest wants and what its hunt gives: the items somebody must bring from outside (a merchant's hammer, a recipe),
and which monster gives which quest item. Without it an agent hunts for a quest that cannot move on: 153 agents spent
55 hours on the monsters of "Help the Son!", which drop nothing before its NPC has got a work hammer (2026-12-26).
"""

from __future__ import annotations

import re
import time
from collections import defaultdict

#: the kills of quest monsters without a single quest item after which the hunt for it is given up: with items the
#: script counts, and without (the server may count the kills for itself)
FRUITLESS, FRUITLESS_UNCOUNTED = 80, 200
#: a quest item that comes this soon after a kill is from it
FROM_KILL_S = 6.0
#: the pace of a hunt is judged after so long; a quest that would take longer than this from here on is left for a few
#: levels. 2026-12-27 an archer of level 40 got a dozen of the hundred "Lost Bait Ingredients" in its half an hour
PACE_FROM_S, LEFT_MOST_S, SLOW_LEVELS = 900.0, 7200.0, 4
#: a gap between two looks longer than this was no hunting
LOOK_GAP_S = 5.0
ADENA = 57
#: a quest it died at so often alone within CLOSE_S is put off for so long. 2026-12-28 a bishop of level 67 walked into
#: "The Other Side of Truth" again after each of four deaths, in one go at the quest that lasted half an hour
QUEST_DEATHS, CLOSE_S, PUT_OFF_S = 2, 3600.0, 7200.0

_COUNTED = re.compile(r"getQuestItemsCount\(\s*\w+\s*,\s*(\w+)\s*\)\s*(>=|<|==|>)\s*(\d+)")
_CALL = re.compile(r"\b(hasQuestItems|getQuestItemsCount|takeItems|giveItems|rewardItems|giveItemRandomly)\(([^;{}()]*)\)")


def counted_items(source: str, constants: dict[str, int]) -> dict[int, int]:
    """How many of each item the script checks for (``getQuestItemsCount(player, X) >= N``)."""
    counts: dict[int, int] = {}
    for name, op, number in _COUNTED.findall(source):
        item = int(name) if name.isdigit() else constants.get(name)
        need = int(number) + (1 if op == ">" else 0)
        if item is not None and need > 0:
            counts[item] = max(counts.get(item, 0), need)
    return counts


def outside_items(quest_items: list[int], source: str, constants: dict[str, int]) -> dict[int, int]:
    """The items (and how many) the script asks for or takes that are no quest items and that it never gives."""
    asked: dict[int, int] = {}
    given: set[int] = set()
    for call, args in _CALL.findall(source):
        # the player comes first (and the NPC second in giveItemRandomly): neither is a constant of an item
        words = [w.strip() for w in args.split(",")][1:]
        items = [int(w) if w.isdigit() else constants.get(w) for w in words]
        if call == "hasQuestItems":
            asked.update({i: max(asked.get(i, 0), 1) for i in items if i is not None})
        elif call == "giveItemRandomly":
            given.update(i for i in items[:2] if i is not None)
        elif items and items[0] is not None:
            if call in ("giveItems", "rewardItems"):
                given.add(items[0])
            else:
                count = int(words[1]) if call == "takeItems" and len(words) > 1 and words[1].isdigit() else 1
                asked[items[0]] = max(asked.get(items[0], 0), count, 1)
    counts = counted_items(source, constants)
    return {i: max(n, counts.get(i, 0)) for i, n in asked.items()
            if i not in quest_items and i not in given and i != ADENA}


def asked_for(said: str, items: dict[int, int], item_name) -> dict[int, int]:
    """Those of ``items`` an NPC's words name ("Please bring me a work hammer")."""
    return {i: n for i, n in items.items() if re.search(rf"\b{re.escape(item_name(i))}s?\b", said, re.I)}


class LoneDeaths:
    """The deaths alone at each quest, ``{quest id: when the last of them were}`` as the character keeps it between runs."""

    def __init__(self, kept: dict[str, list[float]]):
        self.kept = kept

    def note(self, quest_id: int, deaths: int, now: float) -> None:
        if deaths > 0:
            self.kept[str(quest_id)] = [*self.kept.get(str(quest_id), []), *[now] * deaths][-QUEST_DEATHS:]

    def put_off(self, quest_id: int, now: float) -> bool:
        """Whether it died there too often a while ago: something else until the time is over."""
        at = self.kept.get(str(quest_id), [])
        return len(at) >= QUEST_DEATHS and at[-1] - at[0] <= CLOSE_S and now - at[-1] < PUT_OFF_S


class Harvest:
    """
    What the monsters of one quest gave this character so far, learnt from its bag: :meth:`look` is called all the time
    during a hunt. ``fruitless``: {quest id: kills since the last quest item}, kept with the character's state.
    """

    def __init__(self, session, quest_id: int, quest_items: list[int], monsters: list[int], fruitless: dict[str, int],
                 pace: dict[str, list[float]] | None = None):
        self.session = session
        self.key, self.quest_items, self.monsters = str(quest_id), quest_items, set(monsters)
        self.fruitless = fruitless
        #: {quest id: [seconds hunted, quest items got]}, kept as well
        self.pace = {} if pace is None else pace
        self._looked = 0.0
        #: monster (template id) -> the quest items it gave
        self.gives: dict[int, set[int]] = defaultdict(set)
        self._bag, self._kills = self.bag(), session.world.events.kills
        self._fought = 0  # the template of the last target
        self._killed: tuple[int, float] = (0, 0.0)

    def bag(self) -> dict[int, int]:
        return {i: self.session.item_count(i) for i in self.quest_items}

    @property
    def barren(self) -> int:
        """Kills of the quest's monsters since the last quest item."""
        return self.fruitless.get(self.key, 0)

    def reset(self) -> None:
        self.fruitless.pop(self.key, None)

    def look(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        pace = self.pace.setdefault(self.key, [0.0, 0.0])
        if 0.0 < now - self._looked <= LOOK_GAP_S:
            pace[0] += now - self._looked
        self._looked = now
        world = self.session.world
        kills = world.events.kills
        if kills > self._kills and self._fought in self.monsters:
            self._killed = (self._fought, now)
            self.fruitless[self.key] = self.barren + kills - self._kills
        self._kills = kills
        target = world.char.radar.entries.get(world.target_id) if world.target_id else None
        if target is not None:
            self._fought = int(target.get("npc_id") or 0)
        bag = self.bag()
        if bag != self._bag:
            grown = {i for i, n in bag.items() if n > self._bag[i]}
            monster, at = self._killed
            if grown:
                pace[1] += sum(bag[i] - self._bag[i] for i in grown)
                self.reset()
                if monster and now - at <= FROM_KILL_S:
                    self.gives[monster] |= grown
            self._bag = bag

    def slow(self, targets: dict[int, int]) -> bool:
        """Whether the items still missing would take too long at the pace of its hunts so far."""
        hunted, got = self.pace.get(self.key, (0.0, 0.0))
        left = sum(max(n - self.session.item_count(i), 0) for i, n in targets.items())
        return hunted >= PACE_FROM_S and left * hunted > LEFT_MOST_S * got

    def wanted(self, targets: dict[int, int]) -> set[int]:
        """
        The monsters still worth hunting: not those known to give only items there are enough of (``targets``: how many
        the quest counts). More than the count can be worse than useless: "Fantasy Wine" wants exactly 80 leaves.
        """
        full = {i for i, n in targets.items() if self.session.item_count(i) >= n}
        left = {m for m in self.monsters if not self.gives.get(m) or not self.gives[m] <= full}
        return left or set(self.monsters)
