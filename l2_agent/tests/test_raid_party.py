"""
A whole party of nine before Greyclaw Kutus in a toy world: every member plays by itself, sees the others only as a client
does, and blows, hate and heals are simple numbers. It shows whether they come to the same steps, not how strong they are.

Run from ``l2_agent/``: ``python -m unittest tests.test_raid_party``.
"""

import math
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from l2_agent.mind.healer import BATTLE_HEAL, HEAL, RESURRECTION, HealerPlay
from l2_agent.mind.party_play import AGGRESSION, PartyPlay
from l2_agent.mind.tuning import DEFAULTS
from l2_agent.raid.book import boss
from l2_agent.testing.books import books, books_for_module
from l2_agent.travel import SCROLL_OF_ESCAPE
from l2_client import packets
from l2_client.tools.data import npc_data

from tests.test_party_play import FakeApproach, FakeFighter, FakeGeo, FakeSession, attack
from tests.test_raid_trip import CLERIC, GUARD, KNIGHT, KUTUS, ROGUE, WARRIOR

STEP, RUN, REACH = 0.5, 130.0, 60.0
#: a raid boss is faster than any of us and lets nobody go nearer than this (AttackableAI, NPC.ini)
CHASE, LETS_GO = 190.0, 6000.0
#: a Scroll of Escape takes so long
ESCAPE_S = 20.0
with books():
    SPOT = boss(KUTUS).spot
SCROLL = 7360
STAND = packets.build_request_action_use(0)


def setUpModule():
    books_for_module()


class Fighter(FakeFighter):
    def __init__(self, who):
        super().__init__(who)
        self.who = who
        self.cfg.potion_hp = 0.7

    def attackers(self, now=None):
        return [e for e in self.who.char.radar.entries.values() if e.get("attacking_me_until", 0) > time.time()]

    def loot_near(self):
        return [i for i in self.who.world.pending_loot if i.get("mine")]

    def needs_rest(self):
        s = self.who
        low = min(s.char.cur_hp / s.char.max_hp, s.char.cur_mp / s.char.max_mp)
        return low < (s.executor.cfg.rest_until if s.world.sitting else max(s.executor.cfg.rest_mp, s.executor.cfg.rest_hp))

    def tick(self, now):
        super().tick(now)
        s = self.who
        if self.loot_near():
            s.arena.loot.clear()
        elif s.world.target_id in s.char.radar.entries:
            s.arena.strike(s)
        elif s.world.sitting != self.needs_rest():
            s.world.sitting = not s.world.sitting


class One(FakeSession):
    """The client of one member."""

    def __init__(self, arena, oid, name, class_id):
        super().__init__()
        self.arena, self.name, self.chat = arena, name, []
        self.read_at, self.read_from, self.cast_broken_at, self.world.teleports = 0.0, None, 0.0, 0
        self.char.object_id, self.char.name, self.char.class_id, self.char.level = oid, name, class_id, 28
        self.char.skills = [{"id": i} for i in {KNIGHT: (AGGRESSION,), CLERIC: (HEAL, BATTLE_HEAL, RESURRECTION)}.get(class_id, ())]
        self.char.cur_mp = self.char.max_mp = 1500 if class_id == CLERIC else 400
        self.world.last_hit_at = 0.0
        self.world.target_alive = lambda: self.world.target_id in arena.mobs
        self.position = (SPOT.x - 3500 - 20 * oid, SPOT.y, SPOT.z)

    def send(self, data):
        super().send(data)
        if data == STAND:
            self.world.sitting = not self.world.sitting
        elif data == packets.build_use_item(SCROLL):
            self.read_at, self.read_from = self.arena.now, self.position
        elif data == packets.build_use_skill(AGGRESSION):
            self.arena.hate(self)
        elif data in (packets.build_use_skill(HEAL), packets.build_use_skill(BATTLE_HEAL)):
            self.arena.heal(self, 350)
        elif data == packets.build_use_skill(RESURRECTION):
            self.arena.heal(self, 200, dead=True)

    def items_of(self, item_id):
        return [{"object_id": SCROLL}] if item_id == SCROLL_OF_ESCAPE and self.arena.scrolls else []

    def idle(self, seconds):
        pass

    def reads(self):
        """The cast of the scroll goes on, or a blow or a step broke it."""
        if self.read_at and (self.cast_broken_at > self.read_at or self.position != self.read_from):
            self.read_at = 0.0
        if self.read_at and self.arena.now - self.read_at >= ESCAPE_S:
            self.read_at, self.position = 0.0, (SPOT.x + 50000, SPOT.y, SPOT.z)
            self.world.teleports += 1

    def walk(self, goal, arrive=0.0, timeout=5.0, interrupt=None):
        far = self.distance(goal.x, goal.y)
        step = min(RUN * STEP, max(far - arrive, 0.0))
        if far:
            x, y, z = self.position
            self.position = (round(x + (goal.x - x) * step / far), round(y + (goal.y - y) * step / far), z)
        return far - step <= arrive


class Arena:
    """The server: monsters, who hates whom, what everybody is told."""

    def __init__(self, blow=60, scrolls=False, line=(KNIGHT, CLERIC, CLERIC, WARRIOR, WARRIOR, ROGUE, ROGUE, WARRIOR, ROGUE)):
        self.scrolls = scrolls
        self.now, self.blow, self.loot, self.said, self.bad = 1e9, blow, [], [], []
        self.mobs = {1000: {"npc": KUTUS, "hp": 20000, "max": 20000, "hate": {}, "at": (SPOT.x, SPOT.y)},
                     **{1000 + n: {"npc": GUARD, "hp": 2500, "max": 2500, "hate": {}, "at": (SPOT.x + 60 * n, SPOT.y)} for n in (1, 2, 3)}}
        self.dead_mobs = {}
        self.us = [One(self, i + 1, f"P{i + 1}", c) for i, c in enumerate(line)]
        self.plays = []

    def begin(self):
        for s in self.us:
            role = {KNIGHT: "tank", CLERIC: "healer"}.get(s.char.class_id, "dps")
            nav = SimpleNamespace(geomap=FakeGeo(), move_to=s.walk)
            fighter = Fighter(s)
            fighter.approach = FakeApproach(s)
            play = (HealerPlay if role == "healer" else PartyPlay)(
                s, fighter, nav, way="lead" if s is self.us[0] else "follow", leader="P1", role=role, tuning=dict(DEFAULTS), raid=KUTUS)
            play.say = lambda text, holds=None, s=s: self.say(s, text)
            self.plays.append(play)

    def say(self, who, text):
        self.said.append((who.name, text))
        for s in self.us:
            s.chat.append({"time": self.now, "own": s is who, "channel": "party", "name": who.name, "text": text})

    def tell(self, attacker, target):
        for p in self.plays:
            p.listen(attack(attacker, target), self.now)

    def strike(self, s):
        m = self.mobs[s.world.target_id]
        if math.dist(s.position[:2], m["at"]) > (500 if s.char.class_id == ROGUE else REACH):
            s.walk(SimpleNamespace(x=m["at"][0], y=m["at"][1]))
            return
        m["hp"] -= 45 * STEP
        m["hate"][s] = m["hate"].get(s, 0) + 45 * STEP
        s.world.last_hit_at = self.now
        self.tell(s.char.object_id, s.world.target_id)

    def hate(self, s):
        if (m := self.mobs.get(s.world.target_id)) is not None:
            m["hate"][s] = max(m["hate"].values(), default=0) + 500
            s.encoder._cooldown_until[AGGRESSION] = self.now + 6
            self.tell(s.char.object_id, s.world.target_id)

    def heal(self, s, hp, dead=False):
        for o in self.us:
            if o.char.object_id == s.world.target_id and (o.char.cur_hp <= 0) == dead:
                o.char.cur_hp = min(max(o.char.cur_hp, 0) + hp, o.char.max_hp)
                s.char.cur_mp -= 40

    def step(self):
        self.now += STEP
        for oid, m in list(self.mobs.items()):
            if m["hp"] <= 0:
                self.dead_mobs[oid] = self.mobs.pop(oid)
                if m["npc"] == KUTUS:
                    self.loot.append({"object_id": 5000, "dropper_id": oid, "x": 0, "y": 0})
        kutus = self.mobs.get(1000)
        for oid, m in self.mobs.items():
            m["hate"] = {s: h for s, h in m["hate"].items() if s.char.cur_hp > 0 and math.dist(s.position[:2], m["at"]) < LETS_GO}
            if not m["hate"] and kutus and kutus["hate"]:
                m["hate"][max(kutus["hate"], key=kutus["hate"].get)] = 1
            if not m["hate"]:
                m["at"] = (SPOT.x, SPOT.y)  # nobody left: home
            else:
                victim = max(m["hate"], key=m["hate"].get)
                far = math.dist(victim.position[:2], m["at"])
                way = min(CHASE * STEP / far, 1.0) if far else 1.0
                m["at"] = tuple(round(a + (b - a) * way) for a, b in zip(m["at"], victim.position))
                m["victim"] = victim
                if far <= CHASE * STEP + REACH:
                    victim.char.cur_hp -= self.blow * STEP * (1 if m["npc"] == KUTUS else 0.3)
                    victim.cast_broken_at = self.now
                    self.tell(oid, victim.char.object_id)
        for s in self.us:
            self.shows(s)
        for s, play in zip(self.us, self.plays):
            s.reads()
            s.world.dead = s.char.cur_hp <= 0
            if not s.world.dead:
                s.char.cur_mp = min(s.char.cur_mp + (8 if s.world.sitting else 1), s.char.max_mp)
                play.tick(self.now)
                self.watch(s, play)

    def watch(self, s, play):
        """Nobody but the tank strikes the boss while a guard lives."""
        if s.world.target_id == 1000 and s is not self.us[0] and s.char.class_id != CLERIC and play.raid.fights \
                and len(self.mobs) > 1 and self.now - play.raid.since > 12:
            self.bad.append((self.now, s.name))

    def shows(self, s):
        """What the client of one of us knows now."""
        s.party.members = {o.char.object_id: {"name": o.name, "class_id": o.char.class_id, "level": 28, "pos": o.position,
                                              "cur_hp": max(o.char.cur_hp, 0), "max_hp": o.char.max_hp, "cur_mp": o.char.cur_mp,
                                              "max_mp": o.char.max_mp} for o in self.us if o is not s}
        s.players = {o.char.object_id: o.position[:2] for o in self.us if o is not s}
        s.players_sitting = {o.char.object_id for o in self.us if o.world.sitting}
        s.player_targets = {o.char.object_id: (o.world.target_id, self.now) for o in self.us if o is not s and o.world.target_id}
        s.world.pending_loot = [dict(i) for i in self.loot]
        for oid, m in {**self.mobs, **self.dead_mobs}.items():
            npc = s.npcs.setdefault(oid, SimpleNamespace(dead=False, attackable=True, npc_id=m["npc"]))
            npc.dead = m["hp"] <= 0
            entries = s.char.radar.entries if oid not in s.world._ignored_entries else s.world._ignored_entries
            if npc.dead or math.dist(s.position[:2], m["at"]) > 3000:
                entries.pop(oid, None)
                continue
            e = entries.setdefault(oid, {"object_id": oid, "npc_id": m["npc"], "z": SPOT.z, "level": 23, "name": str(m["npc"])})
            e.update(x=m["at"][0], y=m["at"][1])
            if m["hate"] and m.get("victim") is s:
                e["attacking_me_until"] = self.now + 3
            if s.world.target_id == oid:
                e.update(cur_hp=m["hp"], max_hp=m["max"])  # the server tells it of the target only

    def run(self, seconds):
        until = self.now + seconds
        with mock.patch.object(time, "time", lambda: self.now):
            self.begin()
            while self.now < until and any(p.raid.on for p in self.plays):
                self.step()
        return self


class PartyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        npc_data.load_npc_names()

    def test_from_the_road_to_the_loot(self):
        a = Arena().run(900)
        self.assertEqual({p.raid.why for p in a.plays}, {"killed"}, [(p.session.name, p.raid.phase, p.raid.why) for p in a.plays])
        self.assertEqual([s.name for s in a.us if s.char.cur_hp <= 0], [])
        self.assertEqual(a.loot, [])
        self.assertEqual(a.bad, [], "the guards first")
        self.assertEqual({who for who, text in a.said if "ману" not in text}, {"P1"}, "the leader alone speaks")

    def test_home_when_it_is_too_strong(self):
        a = Arena(blow=900)
        a.run(1500)
        self.assertIn(1000, a.mobs)
        living = [s for s in a.us if s.char.cur_hp > 0]
        self.assertEqual(len(living), 9, "the tank held the boss, the others got away and raised it")
        self.assertEqual(max(p.raid.deaths for p in a.plays), 1)
        self.assertEqual({p.raid.on for p, s in zip(a.plays, a.us) if s.char.cur_hp > 0}, {False})
        self.assertLessEqual(sum("відходимо" in text for _, text in a.said), 3)

    def test_by_scroll_to_the_town(self):
        a = Arena(blow=450, scrolls=True).run(300)
        self.assertEqual({p.raid.phase for p in a.plays[1:]}, {"regroup"})
        self.assertGreater(min(math.dist(s.position[:2], (SPOT.x, SPOT.y)) for s in a.us[1:]), 10000, "nobody walks back")
        self.assertTrue(all(s.char.cur_hp > 0 for s in a.us[1:]))

    def _flees_at(self, hp) -> Arena:
        """The boss at ``hp`` strikes too hard; two minutes later all are in the town, by scroll or as the fallen are."""
        a = Arena(scrolls=True)
        with mock.patch.object(time, "time", lambda: a.now):
            a.begin()
            fled = 0.0
            for _ in range(int(900 / STEP)):
                a.step()
                if a.mobs[1000]["hp"] <= hp and not fled:
                    a.blow = 900
                    if all(p.raid.phase == "retreat" for p, s in zip(a.plays, a.us) if s.char.cur_hp > 0):
                        a.blow, fled = 60, a.now
                if fled and a.now - fled > 120:
                    break
            for s in a.us:
                if s.char.cur_hp <= 0:
                    s.char.cur_hp, s.position = 600, (SPOT.x + 50000, SPOT.y, SPOT.z)
                    s.world.teleports += 1
            self.assertGreater(min(math.dist(s.position[:2], (SPOT.x, SPOT.y)) for s in a.us), 40000, "nobody goes back alone")
        return a

    def test_again_from_the_town(self):
        """Trial of 2026-12-31: Princess Molrang had 22 % left, six took the trip for ended, three waited for them."""
        a = self._flees_at(7000)
        with mock.patch.object(a, "begin"):
            a.run(1500)
        self.assertEqual({(p.raid.why, p.raid.tries) for p in a.plays}, {("killed", 1)}, a.said)

    def test_not_again_when_little_was_done(self):
        """The leader calls it off, all of them hear it in the town."""
        a = self._flees_at(15000)
        with mock.patch.object(a, "begin"):
            a.run(200)
        self.assertEqual({p.raid.phase for p in a.plays}, {"over"}, a.said)
        self.assertEqual(a.plays[0].raid.why, "beaten")


if __name__ == "__main__":
    unittest.main()
