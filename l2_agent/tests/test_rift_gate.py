"""
The way to the Dimensional Rift and back against a small server made of the datapack's own pages.

Run from ``l2_agent/``: ``python -m unittest tests.test_rift_gate``.
"""

import random
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from l2_agent.dialog import Talker
from l2_agent.journal import Journal
from l2_agent.knowledge import Point
from l2_agent.mind.directives import parse_command
from l2_agent.mind.mind import Mind
from l2_agent.rift.book import RiftBook
from l2_agent.rift.gate import GUIDES, RiftGate
from l2_agent.session import Dialog, parse_links
from l2_agent.signs.catalog import COMPETITION, DAWN, DUSK, NULL, RECRUITING, VALIDATION
from l2_agent.signs.cycle import SignsCycle
from l2_agent.signs.priest import SignsPriest
from l2_agent.store import file_record
from l2_agent.testing.books import books_for_module
from l2_agent.travel import SCROLL_OF_ESCAPE, Traveller

HTML = Path(__file__).resolve().parents[2] / "L2J_Mobius/L2J_Mobius_CT_0_Interlude/dist/game/data/html"
TOWN, ORACLE = Point(82819, 54607, -1520), {DAWN: Point(-80157, 111344, -4901), DUSK: Point(-81261, 86531, -5157)}
ARRIVAL = Point(-114755, -179466, -6752)
PRIESTS = {DAWN: 31082, DUSK: 31089}


def xyz(p):
    return p.x, p.y, p.z


def setUpModule():
    books_for_module()


class Server:
    """The character (``session``), its feet (``traveller``) and what the server answers, in one."""

    def __init__(self, tmp, period=COMPETITION, winner=NULL, cabal=NULL, party=1, leads=True, fragments=99, at=TOWN):
        self.period, self.won, self.party, self.leads, self.fragments = period, winner, party, leads, fragments
        self.joined = cabal
        self.position, self.dialog, self.bag, self.visited, self.changed = xyz(at), None, {}, [], False
        self.came_from, self.adena = TOWN, 0
        self.world = SimpleNamespace(teleports=0, dead=False, sitting=False, pending_loot=[])
        self.npcs, self.listeners, self.journal = {}, [], Journal()
        self.char = SimpleNamespace(level=42, object_id=1, cur_hp=100, max_hp=100)
        self.knowledge = SimpleNamespace(npc_name=str, nearest_spawn=lambda n, x, y, area=None: Point(0, n, 0))
        self.book = RiftBook()
        cycle = SignsCycle(SimpleNamespace(listeners=[]), file_record(Path(tmp) / "cycle.json"))
        cycle.period, cycle.winner, cycle.cabal = period, winner, cabal
        self.talker = Talker(self)
        self.talker.rng = random.Random(1)
        catalog = SimpleNamespace(priests=lambda cabal: (PRIESTS[cabal],))
        priest = SignsPriest(self, self, self.talker, catalog, cycle, mock.Mock())
        self.gate = RiftGate(self, self, self.talker, priest, self.book)
        self.fighter = SimpleNamespace(revive=self.revive)

    # -- the session ---------------------------------------------------------------------------------------------------

    def idle(self, _s):
        return False

    def wait_until(self, done, _timeout=0.0):
        return done()

    def distance(self, x, y):
        return Point(*self.position).distance(x, y)

    def item_count(self, item_id):
        return self.bag.get(item_id, 0)

    def send(self, body):
        self.asked(body[3:].decode("utf-16-le").rstrip("\0"))

    def show(self, page, **words):
        html = (HTML / page).read_text(encoding="utf-8", errors="replace").replace("%objectId%", "7")
        for word, value in words.items():
            html = html.replace(f"%{word}%", str(value))
        self.dialog = Dialog(7, html, time.time(), parse_links(html))
        return self.dialog

    def jump(self, to):
        self.position, self.world.teleports = xyz(to), self.world.teleports + 1

    # -- the traveller --------------------------------------------------------------------------------------------------

    def nearest(self, ids):
        return None

    def nearest_anywhere(self, ids):
        return min(ids)

    def visit(self, npc_id, by_foot=False, **_):
        self.visited.append(npc_id)
        self.npc = npc_id
        side = next((c for c, n in PRIESTS.items() if n == npc_id or npc_id in GUIDES[c]), None)
        if npc_id in PRIESTS.values():
            name = "dawn" if side == DAWN else "dusk"
            if self.joined not in (NULL, side):
                page = "3a" if self.period == VALIDATION else "3b"
            elif self.period == RECRUITING:
                page = "6"
            elif self.period == COMPETITION:
                page = "1a"
            else:
                page = "2b" if self.won != side else "2a" if self.joined == side else "4"
            return self.show(f"seven_signs/{name}_priest_{page}.htm")
        if side is not None:
            return self.show(f"seven_signs/festival/{'dawn' if side == DAWN else 'dusk'}_guide.htm")
        if 31488 <= npc_id <= 31493:
            return self.show(f"default/{npc_id}.htm")
        return self.show("seven_signs/rift/GuardianOfBorder.htm")

    def escape(self):
        self.bag[SCROLL_OF_ESCAPE] = self.item_count(SCROLL_OF_ESCAPE) - 1
        self.jump(ARRIVAL if self.gate.inside() else TOWN)
        return True

    _unstuck = None

    def revive(self, **_):
        self.world.dead = False
        self.jump(ARRIVAL if self.gate.inside() else TOWN)
        return True

    # -- what a link does -----------------------------------------------------------------------------------------------

    def asked(self, command):
        words = command.removeprefix("npc_7_")
        if m := re.fullmatch(r"SevenSignsDesc (\d+)", words):
            self.show(f"seven_signs/desc_{m[1]}.htm")
        elif m := re.fullmatch(r"SevenSigns 8 (\d)", words):
            self.show(f"seven_signs/signs_8_{'dawn' if m[1] == '2' else 'dusk'}.htm")
        elif words == "Script OracleTeleport":
            self.came_from = Point(*self.position)
            self.jump(ORACLE[next(c for c, n in PRIESTS.items() if n == self.npc)])
        elif words == "Script OracleTeleport Dimensional":
            self.jump(ARRIVAL)
        elif words == "Script OracleTeleport Return":
            self.jump(self.came_from)
        elif m := re.fullmatch(r"EnterRift (\d)", words):
            self.enter(int(m[1]))
        elif words == "Chat 1":
            self.show("seven_signs/rift/GuardianOfBorder-1.htm")
        elif words == "ExitRift":
            self.jump(ARRIVAL)
        elif words == "ChangeRiftRoom" and self.changed:
            self.show("seven_signs/rift/AlreadyTeleported.htm")
        elif words == "ChangeRiftRoom":
            self.changed = True
            self.jump(self.book.rooms(2)[6].at)
        else:
            raise AssertionError(command)

    def enter(self, tier):
        need = self.book.tiers[tier - 1].fragments
        if self.party < 2:
            self.show("seven_signs/rift/NoParty.htm")
        elif not self.leads:
            self.show("seven_signs/rift/NotPartyLeader.htm")
        elif self.fragments < need:
            self.show("seven_signs/rift/NoFragments.htm", count=need)
        elif self.fragments >= 1000:
            return  # the tier is full: a line of the chat, no page
        else:
            self.jump(self.book.rooms(tier)[2].at)


@unittest.skipUnless(HTML.exists(), "the datapack's html is not next to the agent")
class RiftGateTest(unittest.TestCase):
    def server(self, **how):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Server(tmp.name, **how)

    def test_there_and_back(self):
        for how in ({"cabal": DAWN}, {"cabal": DUSK}, {}, {"period": VALIDATION, "winner": DUSK, "cabal": DUSK},
                    {"period": VALIDATION, "winner": DAWN, "cabal": DAWN}):
            with self.subTest(how):
                s = self.server(**how)
                self.assertTrue(s.gate.to_waiting_room(), s.gate.refusal)
                self.assertTrue(s.gate.waits() and s.gate.inside())
                self.assertEqual(s.visited[0], PRIESTS[how.get("cabal") or DAWN])
                self.assertTrue(s.gate.home())
                self.assertEqual(s.position, xyz(TOWN))

    def test_when_the_priests_let_nobody_go(self):
        for how in ({"period": RECRUITING}, {"period": VALIDATION, "winner": DAWN, "cabal": DUSK},
                    {"period": VALIDATION, "winner": DAWN}, {"period": VALIDATION, "winner": NULL, "cabal": DAWN}):
            with self.subTest(how):
                s = self.server(**how)
                self.assertFalse(s.gate.open())
                self.assertFalse(s.gate.to_waiting_room())
                self.assertEqual(s.visited, [], "no walk for nothing")

    def test_the_first_page_tells_the_period(self):
        s = self.server(period=VALIDATION, winner=DUSK, cabal=DAWN)
        s.gate.priest.cycle.period = s.gate.priest.cycle.winner = None  # it has not heard
        s.joined = NULL
        self.assertTrue(s.gate.open())
        self.assertFalse(s.gate.to_waiting_room())
        self.assertEqual(s.position, xyz(TOWN))

    def test_who_has_not_heard_who_won_asks_its_own_priest(self):
        for winner, there in ((DAWN, True), (DUSK, False)):
            s = self.server(period=VALIDATION, winner=winner, cabal=DAWN)
            s.gate.priest.cycle.winner = None  # the login told the period only
            self.assertEqual(s.gate.to_waiting_room(), there)
            self.assertEqual(s.gate.open(), there, "now it knows")

    def test_into_a_room_another_and_out(self):
        s = self.server(at=ARRIVAL, party=5)
        self.assertTrue(s.gate.enter(2), s.gate.refusal)
        self.assertEqual((s.gate.room().number, s.gate.waits(), s.gate.inside()), (3, False, True))
        self.assertTrue(s.gate.change_room())
        self.assertEqual(s.gate.room().number, 7)
        self.assertFalse(s.gate.change_room())
        self.assertEqual(s.gate.refusal, "last room")
        self.assertTrue(s.gate.give_up())
        self.assertTrue(s.gate.waits())

    def test_why_it_is_not_let_in(self):
        for how, why in (({}, "no party"), ({"party": 5, "leads": False}, "not the leader"),
                         ({"party": 5, "fragments": 20}, "no fragments"), ({"party": 5, "fragments": 1000}, "full")):
            with self.subTest(why):
                s = self.server(at=ARRIVAL, **how)
                self.assertFalse(s.gate.enter(2))
                self.assertEqual(s.gate.refusal, why)
        s = self.server(party=5)
        self.assertFalse(s.gate.enter(2))
        self.assertEqual(s.visited, [])

    def test_home_from_a_room(self):
        room = RiftBook().rooms(2)[4].at
        s = self.server(at=room)
        s.bag[SCROLL_OF_ESCAPE] = 1
        self.assertTrue(s.gate.home())
        self.assertEqual(s.position, xyz(TOWN))
        s = self.server(at=room)
        s.world.dead = True
        self.assertTrue(s.gate.home())
        self.assertEqual(s.position, xyz(TOWN))
        s = self.server(at=room)
        self.assertFalse(s.gate.home(unstuck=False))
        self.assertEqual(s.gate.refusal, "no way out of the room")

    def test_a_journey_begins_with_the_way_out(self):
        s = self.server(at=ARRIVAL)
        t = Traveller(s, mock.Mock(), s.talker, mock.Mock(deaths=0))
        t.island = s.gate
        t.in_a_town = lambda x, y: Point(x, y, 0).distance(TOWN.x, TOWN.y) < 3000
        self.assertTrue(t.go_home())
        self.assertEqual(s.position, xyz(TOWN))

        s.jump(ARRIVAL)
        t.plan = mock.Mock(return_value=[])
        t._towns = lambda: [(1, TOWN, [])]
        t.walk = mock.Mock(return_value=True)
        self.assertTrue(t.reach(Point(TOWN.x + 500, TOWN.y, TOWN.z)))
        self.assertEqual(s.position, xyz(TOWN))
        s.jump(ARRIVAL)
        self.assertTrue(t.reach(Point(ARRIVAL.x, ARRIVAL.y + 800, ARRIVAL.z)))
        self.assertEqual(s.position, xyz(ARRIVAL), "a walk inside the waiting room leaves nothing")

    def test_the_steps_of_the_mind(self):
        s = self.server(party=5, cabal=DAWN)
        mind = SimpleNamespace(character=SimpleNamespace(rift=s.gate), session=s)
        for step in ("go", "enter", "change", "give_up", "home"):
            directive = parse_command({"kind": "rift", "args": {"step": step}, "why": "a try"})
            self.assertTrue(Mind._rift(mind, directive.args)[0], step)
        self.assertEqual(s.position, xyz(TOWN))
        s.char.level = 37
        self.assertEqual(Mind._rift(mind, {"step": "enter"}), (False, "no part of the Rift suits this level"))
        self.assertFalse(Mind._rift(mind, {"step": "swim"})[0])


if __name__ == "__main__":
    unittest.main()
