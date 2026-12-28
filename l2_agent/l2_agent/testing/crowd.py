"""
The characters of a long run (:mod:`l2_agent.longrun`): players of level 20-32 of every race and first class, with
D-grade gear and supplies, spread over the four market towns; below level 20 still of the race's starting class, with
no-grade gear::

    python -m l2_agent.testing.crowd plan   crowd.json --count 100       # who, which class, where (reads the names)
    python -m l2_agent.testing.crowd plan   more.json --count 150 --first 101 --levels 15-32       # more of them
    python -m l2_agent.testing.crowd names  crowd.json                   # new names for those taken since (reads)
    python -m l2_agent.testing.crowd create crowd.json [--limit 2] [--shard 0/4]    # the server
    python -m l2_agent.testing.crowd check  crowd.json                   # what the server's database holds (reads)

``create`` writes to the server's database: a new character per account, level and class while it is offline, master GM
for the moment to get its skills and gear, then a player again in its town. It goes on where it broke off: a character
that is finished (in its town, access 0, of its level) is left alone. The plan file is what ``longrun run`` reads.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from ..fleet import RACE_CLASSES
from ..market.places import FAR_MARKETS, MARKETS
from ..nicks import nick
from ..regions import FAR_LEVEL
from . import server
from .gm import MASTER, command

LEVELS = (20, 32)
#: experience at the start of the levels (``stats/players/experience.xml``)
EXP = dict(enumerate((
    254327, 331864, 426284, 539995, 675590, 835854, 1023775, 1242536, 1495531, 1786365, 2118860, 2497059, 2925229,  # 15-27
    3407873, 3949727, 4555766, 5231213, 5981539, 6812472, 7729999, 8740372, 9850111, 11066012, 12395149, 13844879,  # 28-39
    15422851, 17137002, 18995573, 21007103, 23180442, 25524751, 28049509, 30764519, 33679907, 36806133, 40153995,  # 40-50
    45524865, 51262204, 57383682, 63907585, 70852742, 80700339, 91162131, 102265326, 114038008, 126509030,  # 51-60
    146307211, 167243291, 189363788, 212716741, 237351413, 271973532, 308441375, 346825235, 387197529, 429632402,  # 61-70
    474205751, 532692055, 606319094, 696376867, 804219972, 931275828, 1151275834, 1511275834), 15))  # 71-78
#: a new character has this part of its level already: the first death would take a level off, and the grade with it
EXP_SHARE = 0.4
RACES = {"human": 0, "elf": 1, "darkelf": 2, "orc": 3, "dwarf": 4}
HEAVY = {351: 1, 2378: 1, 2411: 1, 2425: 1}  # Blast Plate, Brigandine Gaiters, Helmet and Boots
LIGHT = {391: 1, 413: 1, 2411: 1, 2425: 1}  # Puma Skin Shirt and Gaiters
ROBE = {437: 1, 470: 1, 2411: 1, 2425: 1}  # Mithril Tunic and Stockings
SHIELD, REVOLUTION, BONEBREAKER, DAGGER, FISTS, STAFF = 2493, 129, 159, 225, 262, 189
SOULSHOTS, SPIRITSHOTS = {1463: 3000}, {3948: 2000}  # D grade
SUPPLIES = {57: 150_000, 1539: 30, 736: 3}  # adena, Greater Healing Potions, Scrolls of Escape
MANA = {728: 15}
#: the first class is chosen at this level; whoever is below it wears no-grade gear instead: what stands for what
FIRST_CLASS = 20
NO_GRADE = {351: 26, 2378: 34, 391: 27, 413: 33, 437: 431, 470: None, 2411: 44, 2425: 39,  # Bronze, Hard Leather, robe
            SHIELD: 625, REVOLUTION: 68, BONEBREAKER: 155, DAGGER: 219, FISTS: 257, STAFF: 177,
            1463: 1835, 3948: 3947}


@dataclass(frozen=True)
class Kind:
    """A first class: its race and starting branch, how many of a hundred players choose it, what it wears."""

    race: str
    mage: bool
    share: int
    gear: dict


KINDS = {
    4: Kind("human", False, 6, {**HEAVY, REVOLUTION: 1, SHIELD: 1}),  # Knight
    19: Kind("elf", False, 5, {**HEAVY, REVOLUTION: 1, SHIELD: 1}),  # Elven Knight
    32: Kind("darkelf", False, 5, {**HEAVY, REVOLUTION: 1, SHIELD: 1}),  # Palus Knight
    15: Kind("human", True, 8, {**ROBE, STAFF: 1}),  # Cleric
    29: Kind("elf", True, 6, {**ROBE, STAFF: 1}),  # Oracle
    42: Kind("darkelf", True, 5, {**ROBE, STAFF: 1}),  # Shillien Oracle
    54: Kind("dwarf", False, 7, {**HEAVY, BONEBREAKER: 1, SHIELD: 1}),  # Scavenger
    56: Kind("dwarf", False, 4, {**HEAVY, BONEBREAKER: 1, SHIELD: 1}),  # Artisan
    1: Kind("human", False, 8, {**HEAVY, BONEBREAKER: 1}),  # Warrior
    7: Kind("human", False, 6, {**LIGHT, DAGGER: 1}),  # Rogue
    22: Kind("elf", False, 5, {**LIGHT, DAGGER: 1}),  # Elven Scout
    35: Kind("darkelf", False, 5, {**LIGHT, DAGGER: 1}),  # Assassin
    45: Kind("orc", False, 6, {**HEAVY, BONEBREAKER: 1}),  # Orc Raider
    47: Kind("orc", False, 5, {**LIGHT, FISTS: 1}),  # Monk
    50: Kind("orc", True, 3, {**ROBE, STAFF: 1}),  # Orc Shaman
    11: Kind("human", True, 7, {**ROBE, STAFF: 1}),  # Wizard
    26: Kind("elf", True, 4, {**ROBE, STAFF: 1}),  # Elven Wizard
    39: Kind("darkelf", True, 5, {**ROBE, STAFF: 1}),  # Dark Wizard
}


@dataclass
class Resident:
    """One character of the crowd."""

    account: str
    name: str
    class_id: int
    level: int
    town: str
    x: int
    y: int
    z: int
    #: below FIRST_CLASS: the first class it is going to choose, which says what it wears
    path: int = 0

    @property
    def kind(self) -> Kind:
        return KINDS[self.path or self.class_id]


def _place(spot, rng: random.Random, ground, around: int = 150) -> tuple[int, int, int]:
    """A spot of the market square at its own height (beside the square of Gludin the ground lies 80 lower)."""
    for _ in range(50):
        x, y = int(spot.x) + rng.randint(-around, around), int(spot.y) + rng.randint(-around, around)
        z = ground(x, y, spot.z) if ground is not None else spot.z
        if z is not None and abs(z - spot.z) <= 24:
            return x, y, int(z)
    return int(spot.x), int(spot.y), int(spot.z)


#: the fields around Dion and Giran have nothing to hunt under this level
OUTER_FIELDS = 18


def plan(count: int, prefix: str = "ptlr", seed: int = 25, taken: set[str] | None = None, ground=None,
         levels: tuple[int, int] = LEVELS, first: int = 1) -> list[Resident]:
    """
    ``count`` characters, the classes in their shares; no name twice nor one of ``taken`` (in any case). ``ground``:
    the height of the ground at x, y near z (``GeoMap.height_near``). ``first``: the number of the first account.
    """
    rng = random.Random(seed)
    total = sum(k.share for k in KINDS.values())
    classes = [c for c, k in KINDS.items() for _ in range(int(k.share * count / total))]
    rest = list(KINDS)
    classes += rng.choices(rest, [KINDS[c].share for c in rest], k=count - len(classes))
    rng.shuffle(classes)
    used = {t.lower() for t in taken or ()}
    out = []
    for i, class_id in enumerate(classes, first):
        account = f"{prefix}{i:03d}"
        name, tries = nick(account), 0
        while name.lower() in used:
            tries += 1
            name = nick(f"{account}/{tries}")
        used.add(name.lower())
        level, path = rng.randint(*levels), 0
        towns = [t for t in MARKETS if level >= OUTER_FIELDS or t not in ("Dion", "Giran")]
        towns = [t for t in towns if level >= FAR_LEVEL or t not in FAR_MARKETS]
        town = towns[i % len(towns)]
        spot = MARKETS[town]
        if level < FIRST_CLASS:
            fighter, mystic, _, _ = RACE_CLASSES[KINDS[class_id].race]
            class_id, path = mystic if KINDS[class_id].mage else fighter, class_id
        out.append(Resident(account, name, class_id, level, town, *_place(spot, rng, ground), path))
    return out


def items(r: Resident) -> dict[int, int]:
    """What the character gets."""
    kind = r.kind
    gear = {**kind.gear, **(SPIRITSHOTS if kind.mage else SOULSHOTS)}
    if r.level < FIRST_CLASS:
        gear = {NO_GRADE[i]: n for i, n in gear.items() if NO_GRADE[i]}
    return {**gear, **SUPPLIES, **(MANA if kind.mage else {})}


class NotOurs(RuntimeError):
    """The name belongs to a character of another account: nothing of it is touched."""


def _row(r: Resident) -> list[str]:
    """
    Level, class, access level and online of the character; empty when there is none. A character of this name (the
    database does not tell cases apart) on another account is an error: 2026-12-26 "MadSmith" of a plan was written over
    the "madsmith" somebody had made in the meantime.
    """
    account, *row = server.sql("SELECT account_name, level, classid, accesslevel, online FROM characters "
                               f"WHERE char_name='{r.name}'").split() or [r.account]
    if account.lower() != r.account.lower():
        raise NotOurs(f"{r.name} belongs to the account {account}")
    return row


def _ours(r: Resident) -> str:
    """The condition of every write: the name alone is not enough."""
    return f"char_name='{r.name}' AND account_name='{r.account}'"


def rename(people: list[Resident]) -> list[tuple[str, str]]:
    """Another name for everybody whose name a character of another account has; (old, new) of them."""
    owner = {}
    for line in server.sql("SELECT char_name, account_name FROM characters").splitlines():
        name, account = line.split()
        owner[name.lower()] = account.lower()
    used, out = set(owner) | {r.name.lower() for r in people}, []
    for r in people:
        if owner.get(r.name.lower(), r.account.lower()) == r.account.lower():
            continue
        old, tries = r.name, 0
        while r.name.lower() in used:
            tries += 1
            r.name = nick(f"{r.account}/{tries}")
        used.add(r.name.lower())
        out.append((old, r.name))
    return out


def born(r, login: dict, race: str, mage: bool) -> None:
    """The character on its account, as a player makes it."""
    from ..session import Session, SessionConfig  # noqa: PLC0415

    fighter, mystic, _, _ = RACE_CLASSES[race]
    look = dict(name=r.name, race=RACES[race], female=len(r.name) % 2 == 0, class_id=mystic if mage else fighter,
                hair_style=1, hair_color=1, face=0)
    s = Session(SessionConfig(**login, create=look))
    s.connect()
    s.close()
    time.sleep(4.0)
    if not _row(r):
        raise RuntimeError("not made")


@contextmanager
def raised(r, login: dict):
    """
    The character at its level and class, in the game as a master GM for the moment, its skills learned: a session. When
    anything goes wrong it is no GM any more, and its level tells the next run that it is not finished; when all went well
    :func:`settle` takes the access back.
    """
    from ..session import Session, SessionConfig  # noqa: PLC0415
    from .llm_load import all_skills  # noqa: PLC0415

    exp = EXP[r.level] + int(EXP_SHARE * (EXP.get(r.level + 1, EXP[r.level]) - EXP[r.level]))
    try:
        server.sql(f"UPDATE characters SET level={r.level}, exp={exp}, sp=0, classid={r.class_id}, "
                   f"base_class={r.class_id} WHERE {_ours(r)} AND online=0")
        if not server.set_access(r.name, MASTER, account=r.account):
            raise RuntimeError("online or unknown")
        s = Session(SessionConfig(**login))
        s.connect()
        try:
            s.idle(1.5)
            all_skills(s, command)
            yield s
        finally:
            s.close()
            time.sleep(4.0)
    except BaseException:
        server.sql(f"UPDATE characters SET accesslevel=0, level=1 WHERE {_ours(r)}")
        raise


def handed(s, things: dict[int, int]) -> None:
    """The GM makes itself what it lacks of ``things``; broken off in the middle it does not get them twice."""
    for item_id, count in things.items():
        if s.item_count(item_id) < count:
            command(s, f"create_item {item_id} {count - s.item_count(item_id)}", 1.2)
    short = [i for i, n in things.items() if s.item_count(i) < n]
    if short:
        raise RuntimeError(f"items not there: {short}")


def settle(r) -> None:
    """A player again, in its town."""
    for _ in range(10):  # refused while the server still has it in the game
        if server.set_position(r.name, r.x, r.y, r.z, access_level=0, account=r.account):
            return
        time.sleep(3.0)
    raise RuntimeError("still online, access level not taken back")


def finished(r, row: list[str]) -> bool:
    return bool(row) and row[0] == str(r.level) and row[1] == str(r.class_id) and row[2] == "0"


def create(r: Resident, model: str) -> str:
    """Makes one character; what it did."""
    row = _row(r)
    if finished(r, row):
        return "there already"
    login = dict(account=r.account, password=r.account + "pw", model=model)
    if not row:
        born(r, login, r.kind.race, r.kind.mage)
    with raised(r, login) as s:
        handed(s, items(r))
    settle(r)
    return f"class {r.class_id} level {r.level} in {r.town}"


def check(people: list[Resident]) -> list[str]:
    """What is not as planned, from the database."""
    if not people:
        return []
    names = ",".join(f"'{r.name}'" for r in people)
    rows = {}
    for line in server.sql("SELECT c.char_name, c.level, c.classid, c.accesslevel, c.account_name, "
                           "(SELECT count(*) FROM character_skills s WHERE s.charId=c.charId), "
                           "(SELECT count(*) FROM items i WHERE i.owner_id=c.charId) "
                           f"FROM characters c WHERE c.char_name IN ({names})").splitlines():
        name, *values = line.split()
        rows[name] = values
    wrong = []
    for r in people:
        level, class_id, access, account, skills, bag = rows.get(r.name) or ("0", "0", "0", "", "0", "0")
        if (int(level), int(class_id), access, account) != (r.level, r.class_id, "0", r.account):
            wrong.append(f"{r.account} {r.name}: level {level} class {class_id} access {access} account {account or '-'}")
        elif int(skills) < 5 or int(bag) < len(items(r)):
            wrong.append(f"{r.account} {r.name} class {class_id}: {skills} skills, {bag} items")
    return wrong


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m l2_agent.testing.crowd", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=("plan", "names", "create", "check"))
    p.add_argument("file", type=Path)
    p.add_argument("--count", type=int, default=100)
    p.add_argument("--first", type=int, default=1, help="plan: the number of the first account")
    p.add_argument("--levels", default="{}-{}".format(*LEVELS), help="plan: from-to")
    p.add_argument("--limit", type=int, default=0, help="only the first so many")
    p.add_argument("--shard", default="0/1", help="K/N: every N-th from the K-th on (several at once)")
    p.add_argument("--model", default="checkpoints/agent/combat_policy.onnx")
    args = p.parse_args(argv)
    if args.cmd == "plan":
        if args.file.exists():
            p.error(f"{args.file} is there already")
        from ..geomap import GeoMap  # noqa: PLC0415

        taken = set(server.sql("SELECT char_name FROM characters").split())
        people = plan(args.count, taken=taken, ground=GeoMap().height_near, first=args.first,
                      levels=tuple(map(int, args.levels.split("-"))))
        args.file.write_text(json.dumps([asdict(r) for r in people], indent=1), encoding="utf-8")
        return 0
    people = [Resident(**r) for r in json.loads(args.file.read_text(encoding="utf-8"))]
    if args.cmd == "names":  # names taken since the plan was made
        for old, new in (changed := rename(people)):
            print(f"{old} -> {new}")
        if changed:
            args.file.write_text(json.dumps([asdict(r) for r in people], indent=1), encoding="utf-8")
        return 0
    people = people[:args.limit] if args.limit else people
    if args.cmd == "check":
        wrong = check(people)
        print("\n".join(wrong) or f"all {len(people)} as planned")
        return bool(wrong)
    shard, of = map(int, args.shard.split("/"))
    failed = 0
    for r in people[shard::of]:
        try:
            print(f"{r.account} {r.name}: {create(r, args.model)}", flush=True)
        except Exception as exc:  # noqa: BLE001 - the next one; a second run mends this one
            failed += 1
            print(f"{r.account} {r.name}: FAILED {exc}", flush=True)
            if failed >= 3:
                print("three failures: stopped", flush=True)
                return 1
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
