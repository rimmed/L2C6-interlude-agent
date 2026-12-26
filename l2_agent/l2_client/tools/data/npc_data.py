"""
Lineage2 C6 Interlude -- NPC name lookup from server XML datapack.

The MIT License (MIT)

Copyright (c) 2026 Viacheslav Reutskyi <viacheslav.reutskyi@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

import os
import re
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import skill_data

# Path to the npc stats XML files relative to the project root
DEFAULT_NPC_XML_PATH = "../L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/stats/npcs"

_npc_names: dict[int, str] = {}
_npc_levels: dict[int, int] = {}
_npc_hp: dict[int, float] = {}
#: npc template id -> race (``<race>``)
_npc_race: dict[int, str] = {}
#: npc template id -> type (``Monster``, ``RaidBoss``, ``GrandBoss`` ...)
_npc_type: dict[int, str] = {}
_loaded = False


def load_npc_names(path: str = DEFAULT_NPC_XML_PATH) -> dict[int, str]:
    """
    Parse all NPC XML files and return a {npc_id: name} lookup table.

    Also populates the internal ``_npc_levels`` dict with the level
    attribute (e.g. ``<npc id="20120" level="4" …>``) and ``_npc_hp`` with the
    base maximum HP (``<vitals hp="…">``).

    :param path: directory containing ``20000-20099.xml`` etc.
    :returns: dict mapping npc template id -> name
    """
    global _npc_names, _npc_levels, _npc_hp, _npc_race, _npc_type, _loaded
    if _loaded:
        return _npc_names
    from . import gameref  # noqa: PLC0415

    if gameref.source() == "gameref":
        ref = gameref.load()
        for key, (name, level, hp, kind_race, kind) in ref.npcs.items():
            npc_id = int(key)
            _npc_names[npc_id] = name
            _npc_levels[npc_id] = level
            if hp is not None:
                _npc_hp[npc_id] = hp
            if kind_race is not None:
                _npc_race[npc_id] = kind_race
            if kind is not None:
                _npc_type[npc_id] = kind
        ref.npcs = None  # copied
        _loaded = True
        load_monster_templates(path)
        return _npc_names

    if not os.path.isdir(path):
        print(f"[NPC_DATA]  !! Directory not found: {path}")
        _loaded = True
        return _npc_names

    pattern = re.compile(r'<npc\s+id="(\d+)"\s+level="(\d+)"[^>]*\sname="([^"]+)"')
    vitals = re.compile(r'<vitals\s+hp="([\d.]+)"')
    race = re.compile(r'<race>([A-Z_]+)</race>')
    count = 0
    for fname in sorted(os.listdir(path)):
        if not fname.endswith(".xml"):
            continue
        fpath = os.path.join(path, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as fh:
                text = fh.read()
        except Exception:
            continue
        matches = list(pattern.finditer(text))
        for i, m in enumerate(matches):
            npc_id = int(m.group(1))
            level = int(m.group(2))
            name = m.group(3)
            _npc_names[npc_id] = name
            _npc_levels[npc_id] = level
            kind_attr = re.search(r'\stype="([A-Za-z]+)"', m.group(0))
            if kind_attr:
                _npc_type[npc_id] = kind_attr.group(1)
            # The first <vitals> before the next <npc> belongs to this one.
            block_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            hp = vitals.search(text, m.end(), block_end)
            if hp:
                _npc_hp[npc_id] = float(hp.group(1))
            kind = race.search(text, m.end(), block_end)
            if kind:
                _npc_race[npc_id] = kind.group(1)
            count += 1

    _loaded = True
    print(f"[NPC_DATA]  Loaded {count} NPC entries (name + level) from {path}")
    load_monster_templates(path)  # the model's monster features need them wherever the names are loaded
    return _npc_names


def get_npc_name(template_id: int) -> str:
    """Return the human-readable name for an NPC template ID, or ``""``."""
    return _npc_names.get(template_id, "")


def get_npc_level(template_id: int) -> int:
    """Return the level for an NPC template ID, or 0 if unknown."""
    return _npc_levels.get(template_id, 0)


def is_boss(template_id: int) -> bool:
    """A raid boss or grand boss: group content, never a farming target."""
    return _npc_type.get(template_id) in ("RaidBoss", "GrandBoss")


def boss_ids() -> list[int]:
    """All raid and grand bosses."""
    return [i for i in _npc_type if is_boss(i)]


#: the guards of the raid and grand bosses (``<minions>`` of their templates), common monsters by their type. Here and not
#: in ``gameref.npz``: another reference is another hash, and the models refuse it. ``tests/test_raid.py`` holds it to the
#: datapack.
_RAID_GUARDS = (
    "25002-25003 25005-25006 25008-25009 25011-25012 25014-25015 25017-25018 25021-25022 25024-25025 25027-25028 "
    "25030-25031 25033-25034 25036-25037 25039-25040 25042-25043 25045-25046 25048-25049 25052-25053 25055-25056 "
    "25058-25059 25061-25062 25065-25066 25068-25069 25071-25072 25074-25075 25077-25078 25080-25081 25083-25084 "
    "25086-25087 25090-25091 25093-25094 25096-25097 25100-25101 25104-25105 25107-25108 25110-25111 25113-25114 "
    "25116-25117 25120-25121 25123-25124 25129-25130 25132-25133 25135-25136 25138-25139 25141-25142 25144-25145 "
    "25147-25148 25150-25151 25153-25154 25156-25157 25160-25161 25167-25168 25171-25172 25174-25175 25177-25178 "
    "25180-25181 25183-25184 25186-25187 25190-25191 25193-25194 25200-25201 25203-25204 25206-25207 25209-25210 "
    "25212-25213 25215-25216 25218-25219 25221-25222 25224-25225 25227-25228 25231-25232 25236-25237 25239-25240 "
    "25242-25243 25246-25247 25250-25251 25253-25254 25257-25258 25261-25262 25264-25265 25267-25268 25270-25271 "
    "25274-25275 25278-25279 25284-25285 25287-25289 25291-25292 25294-25295 25297-25298 25300-25301 25303-25304 "
    "25307-25308 25310-25311 25313-25314 25317-25318 25320-25321 25323-25324 25326-25327 25329-25332 25353 "
    "25355-25356 25358-25359 25361 25363-25364 25367-25368 25370-25371 25374 25376-25377 25379 25381-25382 25384 "
    "25386-25387 25389-25390 25393 25396-25397 25399-25400 25402-25403 25405-25406 25408-25409 25411 25413-25414 "
    "25416-25417 25419 25421-25422 25424-25425 25427-25428 25430 25432-25433 25435-25436 25439-25440 25442-25443 "
    "25445-25446 25448-25449 25451-25452 25454-25455 25457-25459 25461-25462 25464-25466 25468-25469 25471-25472 "
    "25474 25476-25477 25479-25480 25482-25483 25485-25486 25488-25489 25491-25492 25494-25495 25497 25499-25500 "
    "25502-25503 25505 25507-25508 25510-25511 25515-25516 25518-25519 25525-25526 29003 29005 29007-29008 29011 "
    "29016 29031-29032 29034-29035 29038-29039 29041-29044 29057-29058 29063-29064 29097-29098"
)
RAID_GUARDS = frozenset(i for run in _RAID_GUARDS.split() for a, _, b in (run.partition("-"),)
                        for i in range(int(a), int(b or a) + 1))


def is_raid(template_id: int) -> bool:
    """A raid or grand boss or one of its guards: nobody begins a fight with it by itself."""
    return is_boss(template_id) or template_id in RAID_GUARDS


def is_summon(template_id: int) -> bool:
    """A player's pet or servitor: never a farming target, though the server shows another player's summon as
    attackable while its owner is PvP flagged or has karma."""
    return _npc_type.get(template_id) in ("Pet", "BabyPet", "Servitor")


def get_npc_race(template_id: int) -> str:
    """Return the race of an NPC template (``UNDEAD``, ``ANIMAL`` ...), or ``""`` if unknown."""
    return _npc_race.get(template_id, "")


def get_npc_max_hp(template_id: int) -> float:
    """Return the base maximum HP for an NPC template ID from the datapack, or 0 if unknown."""
    return _npc_hp.get(template_id, 0.0)


@dataclass(frozen=True)
class MonsterTemplate:
    """What a monster template tells about a fight with it: base stats with its passive skills applied."""

    #: attacks a character that comes into ``aggro_range`` (``isAggressive``, the server's default is true)
    aggressive: bool
    aggro_range: int
    #: hits from afar: a bow, a long attack range or a long-range magic attack
    ranged: bool
    race: str
    max_hp: float
    p_def: float
    m_def: float
    #: trait (``BLUNT``, ``BOW``, ``DAGGER`` ...) -> ``DefenceTrait`` value: below 0 a weak point, above 0 a resistance
    defence_traits: dict[str, float] = field(default_factory=dict)


#: ``<attack range>`` from which a monster counts as ranged (melee monsters hit at 40 .. 80)
RANGED_ATTACK_RANGE = 200
_monsters: dict[int, MonsterTemplate] = {}
_monsters_loaded = False
_monsters_lock = threading.Lock()
#: the offline reference (:mod:`gameref`) the templates come from, ``None`` when they are read from the XML
_monsters_ref = None


def load_monster_templates(path: str = DEFAULT_NPC_XML_PATH) -> dict[int, MonsterTemplate]:
    """
    Parse the ``<npc>`` templates of ``path`` (``custom/`` last, as the server overrides them) into
    :class:`MonsterTemplate` s. The passive skills of a template (HP Increase, Strong P. Def., weak points
    ...) are applied through :mod:`skill_data`, which is loaded from the ``skills`` folder next to ``path``.
    """
    global _monsters_loaded, _monsters_ref
    with _monsters_lock:
        if not _monsters_loaded:
            from . import gameref  # noqa: PLC0415

            if gameref.source() == "gameref":
                _monsters_ref = gameref.load()  # templates are made when asked (get_monster_template)
            else:
                _load_monster_templates(path)
            _monsters_loaded = True
    return _monsters


def _load_monster_templates(path: str) -> None:
    if not os.path.isdir(path):
        print(f"[NPC_DATA]  !! Directory not found: {path}")
        return
    skill_data.load_skill_data(os.path.join(os.path.dirname(os.path.abspath(path)), "skills"))

    files = []
    for root_dir, _, names in os.walk(path):
        files += [os.path.join(root_dir, name) for name in names if name.endswith(".xml")]
    for fpath in sorted(files, key=lambda f: (os.path.dirname(f) != path.rstrip("/"), f)):
        try:
            root = ET.parse(fpath).getroot()
        except ET.ParseError:
            continue
        # only the direct children: a <minions> list holds <npc id=... count=...> references too
        for npc in root.findall("npc"):
            template = _monster_template(npc)
            if template is not None:
                _monsters[int(npc.get("id"))] = template
    print(f"[NPC_DATA]  Loaded {len(_monsters)} monster templates from {path}")


def _monster_template(npc: ET.Element) -> MonsterTemplate | None:
    stats = npc.find("stats")
    if stats is None:
        return None

    def number(element: ET.Element | None, attribute: str) -> float:
        try:
            return float(element.get(attribute, 0)) if element is not None else 0.0
        except ValueError:
            return 0.0

    attack = stats.find("attack")
    ai = npc.find("ai")
    aggro_range = int(number(ai, "aggroRange"))
    long_range_magic = any("LongRange" in (skill.get("name") or "") for skill in npc.iterfind("parameters/skill"))

    max_hp = number(stats.find("vitals"), "hp")
    p_def = number(stats.find("defence"), "physical")
    m_def = number(stats.find("defence"), "magical")
    traits: dict[str, float] = {}
    for skill in npc.iterfind("skillList/skill"):
        try:
            skill_id, level = int(skill.get("id")), int(skill.get("level", 1))
        except (TypeError, ValueError):
            continue
        multipliers = skill_data.stat_multipliers(skill_id, level)
        max_hp *= multipliers.get("maxHp", 1.0)
        p_def *= multipliers.get("pDef", 1.0)
        m_def *= multipliers.get("mDef", 1.0)
        for trait, value in skill_data.defence_traits(skill_id, level).items():
            traits[trait] = traits.get(trait, 0.0) + value

    return MonsterTemplate(
        aggressive=aggro_range > 0 and (ai is None or ai.get("isAggressive", "true").lower() == "true"),
        aggro_range=aggro_range,
        ranged=(attack is not None and (attack.get("type") == "BOW" or number(attack, "range") >= RANGED_ATTACK_RANGE))
        or long_range_magic,
        race=(npc.findtext("race") or "").strip(),
        max_hp=max_hp,
        p_def=p_def,
        m_def=m_def,
        defence_traits=traits,
    )


def get_monster_template(template_id: int) -> MonsterTemplate | None:
    """The :class:`MonsterTemplate` of an NPC template id (:func:`load_monster_templates` first), ``None`` if unknown."""
    template = _monsters.get(template_id)
    if template is None and _monsters_ref is not None:
        template = _gameref_template(template_id)
        if template is not None:
            _monsters[template_id] = template
    return template


def _gameref_template(template_id: int) -> MonsterTemplate | None:
    ref = _monsters_ref
    row = ref.monster_row(template_id)
    if row is None:
        return None
    aggro_range, max_hp, p_def, m_def = (float(v) for v in ref.mon_f[row])
    aggressive, ranged = (bool(v) for v in ref.mon_flags[row])
    return MonsterTemplate(aggressive=aggressive, aggro_range=int(aggro_range), ranged=ranged,
                           race=ref.races[ref.mon_race[row]], max_hp=max_hp, p_def=p_def, m_def=m_def,
                           defence_traits={name: float(v) for name, v in zip(ref.trait_names, ref.mon_traits[row])
                                           if v == v})  # NaN: no such trait


def monster_ids() -> list[int]:
    """Every NPC id with a monster template."""
    if _monsters_ref is not None:
        return [int(i) for i in _monsters_ref.mon_ids]
    return sorted(_monsters)


def npc_ids() -> list[int]:
    """Every NPC id with a name."""
    return sorted(_npc_names)


def npc_hp_value(template_id: int) -> float | None:
    return _npc_hp.get(template_id)


def npc_race_value(template_id: int) -> str | None:
    return _npc_race.get(template_id)


def npc_type_value(template_id: int) -> str | None:
    return _npc_type.get(template_id)
