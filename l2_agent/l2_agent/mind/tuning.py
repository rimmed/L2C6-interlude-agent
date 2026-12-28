"""
The numbers of the party play that the mind (or a person) may change while the agent runs: ``tuning.json`` in the
mind's folder, read again whenever it changes, or the ``tune`` command (the agent writes the file then).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULTS: dict[str, float] = {
    # the MP budget: every skill of the model above this share of MP, below it only the emergency skills
    "mp_free": 0.8,
    # ... and those only while the character or a party member has less than this share of HP
    "emergency_hp": 0.4,
    # 1: the model of a tank in a party casts only stuns and its defence (roles.tanks; the hate is cast by the guard),
    # above tank_mp_reserve of its MP, and the tank does not sit down for MP; 0: as the others (until the model learns it)
    "tank_role_only": 1.0,
    "tank_mp_reserve": 0.5,
    # rest: only when the room is clear, below this share of HP or MP, up again at rest_until or when monsters come
    "sit_below": 0.8,
    "rest_until": 0.95,
    # in the middle of a fight it sits only below this share of HP and when nothing attacks it
    "emergency_rest_hp": 0.3,
    # monsters within this distance (same floor, with a way to them) make the room "not clear": no rest yet; lead
    # pulls within pull_radius of the party, and from the rest of the room when nothing is nearer
    "room_radius": 1800.0,
    "pull_radius": 1100.0,
    # lead: pull only with this share of HP, the healer within healer_near and with healer_mp of its MP
    "pull_hp": 0.5,
    "healer_near": 1200.0,
    "healer_mp": 0.3,
    # follow: walk when farther from the leader than *_keep, stop at *_stop
    "tank_keep": 300.0,
    "tank_stop": 180.0,
    "dps_keep": 600.0,
    "dps_stop": 400.0,
    "support_keep": 700.0,
    "support_stop": 450.0,
    # healer role: keeps this close to the leader; heals below heal_below (Battle Heal below battle_heal_below),
    # Group Heal when two are below group_heal_below; sits for MP below healer_sit_mp when nothing happens
    "healer_keep": 400.0,
    "healer_stop": 250.0,
    "heal_below": 0.6,
    "battle_heal_below": 0.4,
    "group_heal_below": 0.7,
    # ... between the fights Heal on those below calm_heal_below too, as long as calm_heal_mp of its MP is left for the
    # next one: nobody sits for the HP then
    "calm_heal_below": 0.85,
    "calm_heal_mp": 0.5,
    "healer_sit_mp": 0.3,
    # who knows dances or songs, in the fight: 1 keeps them on the party (buffsets.BATTLE), 0 leaves them; a Mana
    # Potion below this share of MP while it dances
    "dances": 1.0,
    "dancer_mp_potion": 0.35,
    # "хіл!" in the party chat below this share of HP (at most every 45 s; 0: never)
    "ask_heal_hp": 0.35,
    # with a healer of the party near no healing potion above this share of HP: the heals are the healer's part
    "potion_hp_healer": 0.4,
    # guard: a monster on another party member is taken by Aggression (at most this often per monster) or attacked
    "aggression_every_s": 4,
    # ... one on another tank only below this share of that tank's HP, by a tank that has more left
    "relieve_tank_hp": 0.35,
    # ... when it hit the member within this many seconds and is within guard_range of the character
    "guard_s": 3.0,
    "guard_range": 900.0,
    # lead: a pull the character has not reached / hurt in this long is given up (for unreachable_s)
    "pull_timeout_s": 40.0,
    "unreachable_s": 120.0,
    # lead: a way to the monster longer than this many times the straight line counts as no way
    "detour_max": 2.0,
    # lead: with the monster on it, back to the party when farther from it than this
    "pull_back": 450.0,
    # 1: in a dungeon the one who leads builds a tactic (tactics/) and the party keeps to it: the aggressive monsters are
    # lured out into the corridor; 0: the nearest monster is hit where it stands
    "tactics": 0.0,
    # party loot of Bramwell's invitations: 0 finders keepers, 1 random, 2 random with spoil, 3/4 by turn
    "loot_distribution": 1.0,
    # the shop action buys shots up to this many, keeping this much adena
    "ss_buy_target": 3000,
    "adena_reserve": 30000,
    # 1: without a party it invites its friends in sight by itself, 0: it waits to be invited
    "auto_invite": 1.0,
    # without a word of the mind this long, the agent goes for shots itself when it has none (0: never)
    "self_supply_s": 300.0,
    # 1: the monsters' and the character's places are counted between the server's packets (tracking.py), 0: as before it
    "tracking": 1.0,
    # a support too high to hunt alone (roles.SUPPORT_ALONE_TO) that has had no party for so many minutes hunts alone for the
    # time being, monsters at least so many levels under its own (0 minutes: never)
    "support_alone_after_min": 20.0,
    "support_alone_below": 6.0,
    # chat: 1 Cyrillic as it is (but ґ as г: the client has no glyph for it), 0 all in Latin
    "chat_cyrillic": 1.0,
}


def check(values: dict) -> dict[str, float]:
    """Known keys with numbers only; ``ValueError`` otherwise."""
    out = {}
    for key, value in values.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown tuning key {key!r} (known: {sorted(DEFAULTS)})")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ValueError(f"{key} must be a number >= 0")
        out[key] = float(value)
    return out


class Tuning(dict):
    """The current numbers: the defaults with ``tuning.json`` on top."""

    def __init__(self, path: Path):
        super().__init__(DEFAULTS)
        self.path = path
        self._mtime = -1.0

    def reload(self) -> bool:
        """Read the file again if it changed; whether something changed."""
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            return False
        if mtime == self._mtime:
            return False
        self._mtime = mtime
        try:
            values = check(json.loads(self.path.read_text() or "{}"))
        except (ValueError, json.JSONDecodeError) as exc:
            log.warning("tuning.json ignored: %s", exc)
            return False
        self.clear()
        self.update(DEFAULTS)
        self.update(values)
        log.info("Tuning: %s", values)
        return True

    def save(self, values: dict) -> None:
        """Merge ``values`` into the file (and into the numbers at once)."""
        values = check(values)
        try:
            old = json.loads(self.path.read_text()) if self.path.exists() else {}
        except json.JSONDecodeError:
            old = {}
        old.update(values)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(old, indent=1))
        tmp.replace(self.path)
        self.reload()
