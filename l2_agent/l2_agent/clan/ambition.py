"""
Pursuit of Clan Ambition (quest 503): the leader of a clan of level 4 gets the Seal of Aspiration its fifth level takes.
All of it is the leader's own quest, but its monsters (level 54 to 65) are not for one player, and a kill counts for it
whoever of the clan made it, as long as the leader stands near. So the clan comes along:

    eggs       10 eggs of each of four dragons: Lutz, Fritz and Kurtz of the Dragon Valley give most of two kinds and
               call Blitz Wyrms, two and two (four eggs, not one more in the world: with one lost the quest is taken
               anew, so these come first); the rest from the drakes and thunder wyrms of the valley
    giants     10 Nebulite Crystals and 10 Power Stones from the lesser giants
    graves     6 Imperial Keys: a killed Grave Guard calls a Grave Keymaster, which has one mostly; then the Imperial
               Gravekeeper, whose death leaves a coffer for three minutes (it throws who hits it with a plain weapon
               out of the cemetery once it is half dead)

:func:`plan` names the step for the quest's condition and the bag, without a game; :class:`ClanAmbition` does it: the
leader's :meth:`~ClanAmbition.lead` and a member's :meth:`~ClanAmbition.errand` (to hunt beside the leader).

To the giants and the graves (:data:`GROUNDS`) the clan goes as an ordinary party with a tank and a healer: the leader holds
a :class:`~.muster.Muster` in the town, its search for parties (``society.party_finder``) invites who has come.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from l2_client import packets

from ..knowledge import Point
from ..profession import Talk
from ..roles import party_role
from .muster import HUNTER_LEVEL, MUSTER, Comer, Ground, Muster

log = logging.getLogger(__name__)

QUEST = 503
#: the clan level the quest is for
CLAN_LEVEL = 4
MARTIEN, GUSTAF, FRITZ, LUTZ, KURTZ = 30645, 30760, 30761, 30762, 30763
BALTHAZAR, RODEMAI, CLEO, COFFER = 30764, 30868, 30766, 30765
MIST_EGG, BLITZ_EGG, DRAKE_EGG, THUNDER_EGG, BROOCH = 3839, 3840, 3841, 3842, 3843
CRYSTAL, POWER_STONE, KEY, SCEPTER, SEAL = 3844, 3846, 3847, 3869, 3870
BLITZ_WYRM, GRAVE_GUARD, KEYMASTER, SLAVE, GRAVEKEEPER = 27178, 20668, 27179, 27180, 27181
EGGS, KEYS = 10, 6
#: NPCs whose place the knowledge does not have
PLACES = {CLEO: Point(160611, 21236, -3714)}
#: the Dragon Valley is entered where the gatekeepers of Giran send one (Antharas' Lair); Hardin's Academy lies nearer to
#: it, but behind the mountains
VALLEY_GATE = Point(131557, 114509, -3712)
#: so near to the gravekeeper the fight with it begins
BESIDE = 700
#: the parts a member can come to, as the leader calls them in the clan's chat
WYRMS_PART, EGGS_PART, GIANTS_PART, GRAVES_PART = "wyrms", "eggs", "giants", "graves"
#: the parts the clan goes to as a party. Aden's gatekeeper sends to Silent Valley too, but from there the way to the
#: giants is a quarter longer and leads past packs of three and four
ADEN_GATE = Point(146737, 25807, -2013)
GROUNDS = {GIANTS_PART: Ground("Giants' Cave", "Aden", ADEN_GATE, Point(168217, 37990, -4072)),
           GRAVES_PART: Ground("Cemetery", "Aden", ADEN_GATE, Point(184742, 19745, -3168))}
#: so near to the gatekeeper one is at the muster; the leader sees who stands so near
AT_MUSTER, IN_SIGHT = 350.0, 2500.0
#: one look round at the muster; the party has to be together so long after they were to set out
MUSTER_LOOK_S, FORMS_S = 10.0, 300.0
#: the party goes from camp to camp among so many of the fullest
CAMPS = 4
#: one step of the leader hunts so long, a member stays with it so long, the two wyrms beside their caller take
HUNT_S, COMPANY_S, WYRMS_S = 1800.0, 1800.0, 600.0
#: a called monster is in sight after so long, or it is not there (any more)
CALLED_S = 12.0
#: the gravekeeper is tried so often in one step (it throws the leader out, or walks its territory elsewhere)
KEEPER_TRIES = 6
START, TALK, DONE = "start", "talk", "done"


@dataclass(frozen=True)
class Wyrms:
    """The two Blitz Wyrms ``npc_id`` called, until ``count`` of their eggs are carried."""

    npc_id: int
    count: int
    part: str = WYRMS_PART


@dataclass(frozen=True)
class Gather:
    """Kill monsters until ``count`` of each item is carried: item -> the monsters that give it."""

    givers: tuple[tuple[int, tuple[int, ...]], ...]
    count: int
    part: str
    #: monsters that count too but have no place of their own (a kill of the others calls them)
    called: tuple[int, ...] = ()

    def wanted(self, has: Callable[[int], int]) -> set[int]:
        """The monsters still worth it."""
        return {m for item, monsters in self.givers if has(item) < self.count for m in monsters} | set(self.called)

    def full(self, has: Callable[[int], int]) -> bool:
        return all(has(item) >= self.count for item, _ in self.givers)


@dataclass(frozen=True)
class Keeper:
    """The Imperial Gravekeeper and the coffer it leaves."""

    part: str = GRAVES_PART


Step = Talk | Wyrms | Gather | Keeper
DRAGONS = Gather(((DRAKE_EGG, (20137, 20285)), (THUNDER_EGG, (20243, 20282))), EGGS, EGGS_PART)
GIANTS = Gather(((CRYSTAL, (20654, 20656)), (POWER_STONE, (20654, 20656))), EGGS, GIANTS_PART)
GUARDS = Gather(((KEY, (GRAVE_GUARD,)),), KEYS, GRAVES_PART, called=(KEYMASTER,))
#: the leader's place is told when a camp of the monsters is so near
NEAR_CAMP = 3500.0
#: a member waits so long, hunting, where the leader said it is
WAITS_S = 120.0
#: a member looks for the leader for so long
LOOK_S = 1500.0
#: the part a member comes to -> the monsters it hunts there
PART_MONSTERS = {WYRMS_PART: {BLITZ_WYRM}, EGGS_PART: DRAGONS.wanted(lambda item: 0),
                 GIANTS_PART: GIANTS.wanted(lambda item: 0), GRAVES_PART: {GRAVE_GUARD, KEYMASTER, SLAVE, GRAVEKEEPER}}


def monsters_of(part: str, monster: int = 0) -> set[int]:
    """What a member hunts there; ``monster``: one of those the leader still needs, the ones that give nothing more left out."""
    still = {m for _, group in DRAGONS.givers if monster in group for m in group}
    return still if part == EGGS_PART and still else PART_MONSTERS[part]


def part_of(monster: int) -> str:
    """The part played as a party that ``monster`` belongs to."""
    return GRAVES_PART if monster in PART_MONSTERS[GRAVES_PART] else GIANTS_PART


def still_needed(part: str, have: dict) -> int:
    """The leader has the other eggs: the only monster it still needs, else 0."""
    left = [group[0] for item, group in DRAGONS.givers if int(have.get(str(item), 0)) < DRAGONS.count]
    return left[0] if part == EGGS_PART and len(left) == 1 else 0


def plan(cond: int | None, has: Callable[[int], int]) -> Step:
    """What the quest wants from the leader now."""
    if cond is None:
        return Talk(GUSTAF, ("30760-05.htm", "30760-06.htm", "30760-08.htm"))
    if cond == 1:
        return Talk(MARTIEN, ("30645-03.htm",))
    if cond == 2:
        return _eggs(has)
    if cond == 3:
        return Talk(GUSTAF, ("30760-12.htm",))
    if cond == 4:
        return Talk(BALTHAZAR, ("30764-03.htm", "30764-05.htm", "30764-06.htm"))
    if cond == 5:
        return Talk(BALTHAZAR) if GIANTS.full(has) else GIANTS
    if cond == 6:
        return Talk(GUSTAF, ("30760-16.htm",))
    if cond == 7:
        return Talk(RODEMAI, ("30868-03.htm", "30868-04.htm"))
    if cond == 8:
        return Talk(CLEO, ("30766-03.htm", "30766-04.htm"))
    if cond == 9:
        return Talk(RODEMAI, ("30868-06a.htm",))
    if cond == 10:
        return Keeper() if GUARDS.full(has) else GUARDS
    if cond == 11:
        return Talk(RODEMAI, ("30868-10.htm",))
    return Talk(GUSTAF, ("30760-20.htm",))


def _eggs(has: Callable[[int], int]) -> Step:
    """
    The four kinds of eggs. Kurtz gives six of the mist drake and a brooch; Lutz four and three of the blitz wyrm, and
    calls two of them; Fritz three of the blitz wyrm, and two more: in this order the bag tells who has given.
    """
    if has(MIST_EGG) < 6:
        return Talk(KURTZ, ("30763-02.htm",))
    if has(MIST_EGG) < EGGS:
        return Talk(LUTZ, ("30762-02.htm",))
    blitz = has(BLITZ_EGG)
    if blitz < 5:
        return Wyrms(LUTZ, 5)
    if blitz == 5:
        return Talk(FRITZ, ("30761-02.htm",))
    if blitz < EGGS:
        return Wyrms(FRITZ, EGGS)
    return Talk(MARTIEN) if DRAGONS.full(has) else DRAGONS


class ClanAmbition:
    """One character in the clan's quest for the fifth level."""

    def __init__(self, session, quests, hunter, traveller):
        self.session = session
        self.quests = quests
        self.hunter = hunter
        #: when the quest was given up to be taken anew
        self.anew_at = 0.0
        self.traveller = traveller
        self.refusal = ""
        #: a member: the leader has called it to the next hunt meanwhile
        self.called_off = lambda: False
        #: ... and where it last said it hunts (x, y), ``None``: it did not
        self.place = lambda: None
        #: the leader is at a hunt now, not on its way to an NPC
        self._hunts = False
        #: a member: the part whose leader it did not find, since when
        self._missed = ("", 0.0)
        #: the leader: who of the clan comes along to the next hunt; what it had when they set out
        self.muster = Muster()
        self._had: tuple = ()

    # ------------------------------------------------------------------
    # What is
    # ------------------------------------------------------------------

    def step(self) -> Step:
        return plan(self.session.quests.get(QUEST), self.session.item_count)

    def stage(self) -> str:
        """Where the leader stands: ``start``, ``done``, ``talk``, or the part it wants company for."""
        s = self.session
        if s.item_count(SEAL) > 0:
            return DONE
        if QUEST not in s.quests:
            return START
        step = self.step()
        if isinstance(step, Talk) and step.npc_id in (LUTZ, FRITZ):
            return WYRMS_PART  # the way to them leads through the drakes: the company is called before it, not at its end
        return getattr(step, "part", TALK)

    def ground(self) -> tuple[int, int] | None:
        """The leader: where it hunts now, to tell its company."""
        s, home = self.session, getattr(self.session.world, "home", None)
        if not self._hunts or home is None:
            return None
        # a fight on the way is no hunting ground: 2026-12-28 the clan was called from the Giants' Cave to a street of Aden
        monsters = PART_MONSTERS.get(self.stage(), ())
        near = any(p.distance(*home[:2]) <= NEAR_CAMP for m in monsters for p in s.knowledge.spawn_points(m))
        return (int(home[0]), int(home[1])) if near else None

    def rests(self, now: float) -> bool:
        """The leader waits for a better hour to call the clan together."""
        return self.muster.rests(now) and self.stage() in GROUNDS

    def gathers(self, now: float) -> dict | None:
        """The leader's muster for the status: who has come, the parties once they set out; ``None``: it holds none."""
        part, m = self.stage(), self.muster
        if part not in GROUNDS:
            return None
        if m.rests(now):
            return {"part": part, "put_off": True}
        if m.part != part:
            return {"part": part}
        late = {}
        if m.gone_at:
            taken = {name for party in m.parties for name in party}
            late = {"late": [c.name for c in self._here() if c.name not in taken]}
        return {"part": part, "came": [c.name for c in m.came], "go": bool(m.gone_at), "parties": m.parties, **late,
                **({"keeper": True} if isinstance(self.step(), Keeper) else {})}

    def camp(self, part: str) -> Point | None:
        """Where the party hunts for ``part``: the camp with the most of its monsters; at one of them, the next."""
        s = self.session
        known = camps([p for m in sorted(PART_MONSTERS[part] - {GRAVEKEEPER}) for p in s.knowledge.spawn_points(m)])[:CAMPS]
        at = next((i for i, p in enumerate(known) if s.distance(p.x, p.y) <= 1500), -1)
        return known[(at + 1) % len(known)] if known else None

    def may_start(self) -> bool:
        """The leader is a match for the monsters of the quest (with its clan around it)."""
        return int(self.session.char.level) >= HUNTER_LEVEL

    def holds(self) -> int:
        """Nothing changes hands in this quest (the interface of :class:`~.proof.AllianceProof`)."""
        return 0

    def brief(self, leader: bool) -> dict:
        s = self.session
        if not leader:
            return {"id": QUEST, "holds": 0}
        out = {"id": QUEST, "stage": self.stage(), "cond": s.quests.get(QUEST, 0)}
        step = self.step() if QUEST in s.quests else None
        if isinstance(step, Gather):
            out["have"] = {str(item): s.item_count(item) for item, _ in step.givers}
        return out

    # ------------------------------------------------------------------
    # The leader
    # ------------------------------------------------------------------

    def lead(self) -> bool:
        """The leader's next step; false with :attr:`refusal` when it did not get on."""
        s, q = self.session, self.quests
        self.refusal = ""
        q.refresh()
        if self.stage() == DONE:
            return True
        facts, step = q.book.facts(QUEST), self.step()
        before = self._mark(facts)
        log.info("Pursuit of Clan Ambition: cond %s, %s", s.quests.get(QUEST), step)
        if getattr(step, "part", "") in GROUNDS and not self._with_party(step.part):
            return not self.refusal
        if isinstance(step, Talk):
            self._talk(step, facts)
        elif isinstance(step, Wyrms):
            self._wyrms(step)
        elif isinstance(step, Gather):
            self._gather(step, facts)
        else:
            self._keeper(facts)
        q.refresh()
        moved = self._mark(facts) != before
        if not moved and not self.refusal:
            self.refusal = getattr(q, "refusal", "") or f"no progress at condition {s.quests.get(QUEST)}"
        return moved

    def _with_party(self, part: str) -> bool:
        """
        The leader before a hunt of the whole clan: to the town and wait there until enough have come, then for its party.
        True when it stands in it: the party plays by itself (:mod:`l2_agent.mind.party_play`), only the gravekeeper and its
        coffer are the leader's.
        """
        s, m, now = self.session, self.muster, time.time()
        if m.rests(now):
            self.refusal = "the clan comes together later"
            return False
        if m.gone_at and m.part == part:
            if s.party is not None and s.party.members:
                if isinstance(self.step(), Keeper):
                    return True
            elif now - m.gone_at > FORMS_S:  # it fell apart, or never was one
                bag = self._bag()
                if bag == self._had:
                    log.info("Pursuit of Clan Ambition: the party for the %s brought nothing: again later", part)
                    m.put_off(now)
                else:
                    m.end()
                return False
            s.idle(MUSTER_LOOK_S)
            return False
        ground = GROUNDS[part]
        if s.distance(ground.meets.x, ground.meets.y) > 2 * AT_MUSTER \
                and not self.traveller.reach(ground.meets, arrive=AT_MUSTER):
            self.refusal = f"no way to {ground.town}"
            return False
        m.hold(part, time.time())
        s.idle(MUSTER_LOOK_S)
        me = Comer(s.char.name, int(s.char.level), party_role(int(s.char.class_id)))
        called, here = self._called(), self._here()
        if m.ready(me, here, len(called), time.time()):
            self._had = self._bag()
            log.info("Pursuit of Clan Ambition: to the %s with %s", part, m.parties)
        elif m.rests(time.time()):
            log.info("Pursuit of Clan Ambition: %d came for the %s, no party with a tank and a healer: again later", len(here), part)
        return False

    def _called(self) -> list:
        """The clan's members in the game who are strong enough for the hunts."""
        s = self.session
        return [c for c in s.clan.online() if c.level >= HUNTER_LEVEL and c.name != s.char.name]

    def _here(self) -> list[Comer]:
        """Those of them the leader sees beside it."""
        s = self.session
        near = {str((s.player_info.get(oid) or {}).get("name") or "") for oid, at in list(s.players.items())
                if s.distance(at[0], at[1]) <= IN_SIGHT}
        return [Comer(c.name, int(c.level), party_role(int(c.class_id))) for c in self._called() if c.name in near]

    def _bag(self) -> tuple:
        return tuple(self.session.item_count(i) for i in (CRYSTAL, POWER_STONE, KEY, SCEPTER))

    def _mark(self, facts) -> tuple:
        s = self.session
        return s.quests.get(QUEST), s.item_count(SEAL), tuple(s.item_count(i) for i in facts.quest_items)

    def _talk(self, step: Talk, facts) -> None:
        if not self._go_to(step.npc_id):
            self.refusal = f"no way to {self.session.knowledge.npc_name(step.npc_id)}"
            return
        self.quests.advance(step.npc_id, facts, prefer=step.prefer)

    def _reach(self, place: Point, arrive: float, interrupt=None) -> bool:
        """
        To ``place``; into the Dragon Valley by its gate and on foot from there: over the gatekeepers the way seems
        shorter, and they send one to the wrong side of the mountains.
        """
        s, t = self.session, self.traveller
        t.scope = None
        if not in_valley(place.x, place.y):
            return t.reach(place, arrive=arrive, interrupt=interrupt)
        if not in_valley(*s.position[:2]) and not t.reach(VALLEY_GATE, arrive=1500, interrupt=interrupt):
            return False
        return s.distance(place.x, place.y) <= arrive or t.walk(place, arrive=arrive, timeout=1800.0, interrupt=interrupt)

    def _go_to(self, npc_id: int) -> bool:
        place = PLACES.get(npc_id)
        if npc_id in (KURTZ, LUTZ, FRITZ):
            place = self.session.knowledge.nearest_spawn(npc_id, *self.session.position[:2])
            if place is not None and not self._reach(place, 600):
                return False
            return self.traveller.go_to_npc(npc_id)
        if place is None:
            return self.traveller.go_to_npc(npc_id)
        self.traveller.scope = None
        return self.session.distance(place.x, place.y) < 1500 or self.traveller.reach(place, arrive=900)

    def _sees(self, *npc_ids: int) -> bool:
        return any(npc.npc_id in npc_ids and not npc.dead for npc in self.session.npcs.values())

    def _seen(self, npc_id: int):
        s = self.session
        return min((npc for npc in s.npcs.values() if npc.npc_id == npc_id and not npc.dead),
                   key=lambda npc: s.distance(npc.x, npc.y), default=None)

    def _beside(self, npc_id: int) -> bool:
        npc = self._seen(npc_id)
        return npc is not None and self.session.distance(npc.x, npc.y) <= BESIDE

    def _wyrms(self, step: Wyrms) -> None:
        s = self.session
        if not self._go_to(step.npc_id):
            self.refusal = "no way to the wyrms"
            return
        if not s.wait_until(lambda: self._sees(BLITZ_WYRM), CALLED_S):
            # killed far from the leader, or gone: no other gives these eggs, so the quest is taken anew
            log.info("Pursuit of Clan Ambition: %d Blitz Wyrm eggs and no wyrm left: the quest is given up and taken anew",
                     s.item_count(BLITZ_EGG))
            s.send(packets.build_quest_abort(QUEST))
            self.anew_at = time.time()
            s.idle(2.0)
            return
        self.hunter.hunt(Point(*map(int, s.position)), monsters={BLITZ_WYRM}, timeout=WYRMS_S, max_deaths=2,
                         until=lambda: s.item_count(BLITZ_EGG) >= step.count)

    def _gather(self, step: Gather, facts) -> None:
        s = self.session
        self.traveller.scope, self.quests.area = None, None
        if step.part == EGGS_PART and not in_valley(*s.position[:2]) and not self._reach(VALLEY_GATE, 1500):
            self.refusal = "no way into the Dragon Valley"
            return
        monsters = sorted(step.wanted(lambda item: 0))
        self._hunts = True
        try:
            result = self.quests.hunt_spread(replace(facts, kill_npcs=monsters), until=lambda: step.full(s.item_count),
                                             timeout=HUNT_S, wanted=lambda: step.wanted(s.item_count), fullest=True)
        finally:
            self._hunts = False
        log.info("Pursuit of Clan Ambition: %s: %s", {item: s.item_count(item) for item, _ in step.givers}, result)

    def _keeper(self, facts) -> None:
        """Kill the gravekeeper, and open the coffer it leaves within three minutes."""
        s = self.session
        for turn in range(KEEPER_TRIES):
            if self._sees(COFFER):
                break
            keeper = self._seen(GRAVEKEEPER)
            if keeper is not None:  # in sight is not beside: it may stand in its hall, 2000 away behind a wall
                self.traveller.reach(Point(int(keeper.x), int(keeper.y), int(keeper.z)), arrive=BESIDE,
                                     interrupt=lambda: self._sees(COFFER))
            else:
                spots = sorted(s.knowledge.spawn_points(GRAVEKEEPER), key=lambda p: s.distance(p.x, p.y))
                if not spots:
                    self.refusal = "no place of the gravekeeper known"
                    return
                if not self.traveller.reach(spots[turn % len(spots)], arrive=500,
                                            interrupt=lambda: self._sees(COFFER) or self._beside(GRAVEKEEPER)) \
                        and s.world.dead:
                    self.refusal = "died on the way to the gravekeeper"
                    return
            self.hunter.hunt(Point(*map(int, s.position)), monsters={GRAVEKEEPER, SLAVE}, timeout=240.0, max_deaths=1,
                             until=lambda: self._sees(COFFER))
        if not self._sees(COFFER):
            self.refusal = "the gravekeeper is not killed yet"
            return
        self.quests.advance(COFFER, facts, prefer=("Open",))

    # ------------------------------------------------------------------
    # A member
    # ------------------------------------------------------------------

    def errand(self, part: str, monster: int = 0) -> str:
        """To where the leader hunts, and its monsters beside it for a while; then the leader calls again (``""``)."""
        s = self.session
        self.refusal = ""
        if part in GROUNDS:
            return self._to_muster(GROUNDS[part])  # nobody goes there alone, whoever called it
        if part == MUSTER:
            return self._to_muster(GROUNDS[part_of(monster)])
        if part not in PART_MONSTERS:
            self.refusal = f"no part {part} in the quest"
            return ""
        monsters = monsters_of(part, monster)
        if not self._to_leader(part, monsters):
            if self.called_off():
                return part
            # it may still be on its way: it is looked for again, but not for ever
            now = time.time()
            if self._missed[0] != part:
                self._missed = (part, now)
            self.refusal = "the leader was not found"
            if now - self._missed[1] <= LOOK_S:
                return part
            self._missed = ("", 0.0)
            return ""
        self._missed = ("", 0.0)
        until = time.time() + COMPANY_S
        while time.time() < until and not s.world.dead and not self.called_off():
            here = self._leader_at() or Point(*map(int, s.position))
            self.hunter.hunt(here, monsters=monsters, timeout=60.0, max_deaths=1,
                             until=lambda: self.called_off() or self._leader_moved(here))
            leader = self._leader_at()
            if leader is None:  # it went on to other monsters. 2026-12-28 two members gave up two minutes after they came
                if s.world.dead or self.called_off() or not self._to_leader(part, monsters):
                    break
                continue
            if s.distance(leader.x, leader.y) > 600:
                self.traveller.reach(leader, arrive=300)
        return ""

    def _to_muster(self, ground: Ground) -> str:
        """A member: to where the clan meets, and wait there; the party comes as an invitation."""
        s = self.session
        if s.distance(ground.meets.x, ground.meets.y) > 2 * AT_MUSTER \
                and not self.traveller.reach(ground.meets, arrive=AT_MUSTER, interrupt=self.called_off):
            self.refusal = "" if self.called_off() else f"no way to {ground.town}"
        else:
            s.idle(MUSTER_LOOK_S)
        return MUSTER

    def _leader_at(self) -> Point | None:
        """Where the clan's leader stands, when it is in sight."""
        s = self.session
        name = str(s.clan.leader or "").lower()
        at = next((s.players[oid] for oid, info in list(s.player_info.items())
                   if oid in s.players and str(info.get("name") or "").lower() == name), None)
        return None if at is None else Point(int(at[0]), int(at[1]), int(s.position[2]))

    def _leader_moved(self, here: Point) -> bool:
        at = self._leader_at()
        return at is not None and at.distance(here.x, here.y) > 1200

    def _to_leader(self, part: str, monsters: set[int] | None = None) -> bool:
        """
        Look for the leader: where it said it hunts, else beside the wyrms' callers or at the monsters' camps. 2026-12-28
        ten members walked round the valley for a quarter of an hour, through its monsters, and the leader hunted alone.
        """
        s, found = self.session, lambda: self._leader_at() is not None
        k, monsters = s.knowledge, monsters or PART_MONSTERS[part]
        if part == WYRMS_PART:
            places = [k.nearest_spawn(npc, *s.position[:2]) for npc in (LUTZ, FRITZ)]
        else:
            places = tour(camps([p for m in sorted(monsters) for p in k.spawn_points(m)]), *s.position[:2])
        left, been = [place for place in places if place is not None], None

        def over() -> bool:
            return found() or self.called_off() or self.place() not in (None, been)

        while not found() and not self.called_off():
            told = self.place()
            if told not in (None, been):
                been = told
                spots = [p for m in sorted(monsters) for p in k.spawn_points(m)]
                goal = min(spots, key=lambda p: p.distance(*told), default=None)
                if goal is not None and self._reach(goal, 600, over) and not over():
                    self.hunter.hunt(goal, monsters=monsters, timeout=WAITS_S, max_deaths=1, until=over)
            elif left:
                self._reach(left.pop(0), 600, over)
            else:
                break
        return found()


def in_valley(x: float, y: float) -> bool:
    """In the Dragon Valley, from Fritz in the west to its gate in the east (Hardin's Academy lies in its corner)."""
    return 101000 < x < 135000 and 107000 < y < 124000 and not (x < 108500 and y < 113000)


def camps(spots: list[Point], most: int = 10, sight: float = 2000.0) -> list[Point]:
    """
    The places to look for the leader from: each shows the most of ``spots`` no other has shown. The drakes stand
    scattered over their valley: from the four fullest places a member saw 6 of 30 spots, from ten of these 17.
    """
    left, out = list(spots), []
    while left and len(out) < most:
        best = max(spots, key=lambda p: sum(1 for q in left if q.distance(p.x, p.y) <= sight))
        out.append(best)
        left = [q for q in left if q.distance(best.x, best.y) > sight]
    return out


def tour(places: list[Point], x: float, y: float) -> list[Point]:
    """``places`` in the order of a walk from (x, y): always on to the nearest one."""
    left, out = list(places), []
    while left:
        out.append(min(left, key=lambda p: p.distance(x, y)))
        left.remove(out[-1])
        x, y = out[-1].x, out[-1].y
    return out
