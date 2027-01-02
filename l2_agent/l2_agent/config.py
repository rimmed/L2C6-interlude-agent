"""What is set from outside for a character, and what it keeps between runs."""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING

from .knowledge import TALKING_ISLAND, Area

if TYPE_CHECKING:
    from .store import Record

#: everything an agent writes: states, personas, journals, status files
STATE_DIR = Path("checkpoints/agent")


@dataclass
class CharacterConfig:
    """Thresholds of a character: when to shop, how much to buy, how long to hunt."""

    area: Area = TALKING_ISLAND
    state_dir: Path = STATE_DIR
    #: potions bought when fewer are left
    potions_min: int = 5
    potions_buy: int = 20
    shots_buy: int = 500
    #: adena kept back when buying gear (for potions and shots)
    reserve: int = 300
    #: a hunt lasts about this long before the character looks at what else there is to do
    hunt_round_s: float = 600.0
    #: a hunting ground is left for another when more players than this share of its monsters hunt within this radius
    crowd_share: float = 0.5
    crowd_radius: float = 1500.0
    #: //gmspeed asked for after the login (tests: the character must have GM access), 0: none
    gm_speed: int = 0
    #: a mind gives directives through files (:mod:`l2_agent.mind`): without one the character holds its spot
    mind: bool = False
    #: the character trades with players: its loot goes to a store, a buy store, the warehouse or the merchant
    #: (:mod:`l2_agent.market`); without it the shop step stows materials and recipes and sells the rest to the merchant
    market: bool = True
    #: the character plays the Seven Signs from level 20 on (:mod:`l2_agent.signs`): a side, the stones, the dungeons
    signs: bool = True
    #: a crafter sits in a craft store and works for others out of their goods (:mod:`l2_agent.craft.service`). Off until it
    #: has been tried on the live server; ``--craft-service`` or ``L2_CRAFT_SERVICE=1`` turns it on
    craft_service: bool = field(default_factory=lambda: os.environ.get("L2_CRAFT_SERVICE") == "1")
    #: the second class the character goes for (``second_career.SECOND_PROFESSIONS``), 0: none
    second_class: int = 0
    #: the language model is asked when a quest of the second class change does not get on
    quest_llm: bool = False
    #: without a mind the character has reached its goal at this level and with its first class, 0: with either
    goal_level: int = 0
    #: ... and knows this skill, 0: none
    goal_skill: int = 0
    #: the character takes part in clans (:mod:`l2_agent.clan`): founds one, gives to its warehouse, leads it. Off
    #: until it has been tried on the live server; ``--clans`` or ``L2_CLANS=1`` turns it on
    clans: bool = field(default_factory=lambda: os.environ.get("L2_CLANS") == "1")
    #: long walks go along the roads and to the player's taste (:mod:`l2_agent.waytaste`), not the shortest way;
    #: ``--no-roads`` or ``L2_ROADS=0`` turns it off
    roads: bool = field(default_factory=lambda: os.environ.get("L2_ROADS") != "0")
    #: what the player wants of the game steers what it does (:mod:`l2_agent.aims`). Off until it has been tried on the
    #: live server; ``--aims`` or ``L2_AIMS=1`` turns it on
    aims: bool = field(default_factory=lambda: os.environ.get("L2_AIMS") == "1")
    #: the character reads enchant scrolls, trades in them and goes for them (:mod:`l2_agent.enchant`). Off until it has been
    #: tried on the live server; ``--enchant`` or ``L2_ENCHANT=1`` turns it on
    enchant: bool = field(default_factory=lambda: os.environ.get("L2_ENCHANT") == "1")
    #: the character thinks of raid bosses and gathers parties for them (:mod:`l2_agent.raid.desk`). Off until it has been
    #: tried on the live server; ``--raids`` or ``L2_RAIDS=1`` turns it on
    raids: bool = field(default_factory=lambda: os.environ.get("L2_RAIDS") == "1")
    #: the character thinks of the Dimensional Rift, gathers its fragments and parties for it (:mod:`l2_agent.rift.wish`). Off
    #: until it has been tried on the live server; ``--rifts`` or ``L2_RIFTS=1`` turns it on
    rifts: bool = field(default_factory=lambda: os.environ.get("L2_RIFTS") == "1")
    #: the character takes its pet along and sees to it (:mod:`l2_agent.pets`). Off until it has been tried on the live
    #: server; ``--pets`` or ``L2_PETS=1`` turns it on
    pets: bool = field(default_factory=lambda: os.environ.get("L2_PETS") == "1")
    #: the character grows soul crystals, trades in them and puts special abilities into its weapons (:mod:`l2_agent.soulcrystal`).
    #: Off until it has been tried on the live server; ``--soul`` or ``L2_SOUL=1`` turns it on
    soul: bool = field(default_factory=lambda: os.environ.get("L2_SOUL") == "1")


@dataclass
class State:
    """What a character has done, kept between runs in ``state_<account>.json``."""

    done_quests: list[int] = field(default_factory=list)
    failed: dict[str, int] = field(default_factory=dict)
    #: quest id -> kills of its monsters since the last quest item (:class:`~.questneeds.Harvest`)
    fruitless: dict[str, int] = field(default_factory=dict)
    #: quest id -> [seconds hunted for it, quest items got]; the quests left as too slow -> at which level
    quest_pace: dict[str, list[float]] = field(default_factory=dict)
    quest_slow: dict[str, int] = field(default_factory=dict)
    #: quest id -> {item id: how many} its NPC waits for: not gone on with before they are there or affordable
    quest_lacks: dict[str, dict[str, int]] = field(default_factory=dict)
    #: quest id -> when it last died at it alone (:class:`~.questneeds.LoneDeaths`)
    quest_deaths: dict[str, list[float]] = field(default_factory=dict)
    #: its pets and how far the quests for them are (:class:`~.pets.memory.PetMemory`)
    pets: dict = field(default_factory=dict)
    #: its soul crystals (:class:`~.soulcrystal.bag.CrystalBag`)
    soul: dict = field(default_factory=dict)
    deaths: int = 0
    started: float = field(default_factory=time.time)
    #: the first class it goes for (``profession.PROFESSIONS``), 0: not chosen yet
    profession: int = 0
    #: the tutorial's errands are over (the guild master gave the recommendation's gift)
    tutorial_done: bool = False
    #: the Newbie Helper gave the gemstone task
    helper_met: bool = False
    #: the blue gemstone was brought to the Newbie Helper
    gem_done: bool = False
    #: Warehouse NPCs without a private warehouse (freightmen)
    no_warehouse: list[int] = field(default_factory=list)
    #: the coupons of the Adventurers' Guild it has had, one of each for a character (:mod:`l2_agent.guild_arms`)
    guild_coupons: list[int] = field(default_factory=list)
    #: seconds it sat for MP over its craft (:mod:`l2_agent.roster`)
    mana_waited: float = 0.0
    #: the hours it hunted of late and the adena they brought (:class:`~.income.Income`)
    income: list[float] = field(default_factory=list)
    #: adena a day the recipes would have earned that had no place in its book (:mod:`l2_agent.roster`)
    recipes_passed: float = 0.0
    #: the level at which it reached the goal its player had set for it (``CharacterConfig.goal_level``), 0: not yet
    raised: int = 0

    @classmethod
    def load(cls, record: Record) -> "State":
        kept = record.load()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (kept or {}).items() if k in known})

    def save(self, record: Record) -> None:
        record.save(asdict(self))
